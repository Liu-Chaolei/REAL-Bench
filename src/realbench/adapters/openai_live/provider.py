"""WebSocket transport for GPT-Live-1 and its server-hosted Responses backend."""

import asyncio
import audioop
import base64
import json
import os
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import uuid4

import websockets
from loguru import logger
from websockets.exceptions import ConnectionClosed

from realbench.adapters.openai.events import (
    AudioDeltaEvent,
    BaseRealtimeEvent,
    FunctionCallArgumentsDoneEvent,
    parse_realtime_event,
)
from realbench.config import DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE
from realbench.data_model.live_config import LiveConfig
from realbench.environment.tool import Tool
from realbench.utils.env_config import load_provider_environment

WS_MAX_FRAME_BYTES = 56_000
BUFFER_FULL_RETRY_BYTES = 4_000
FILTER_ERRORS = {"content_filter", "delegation_content_filter"}


def _response_tool(tool: Tool) -> dict:
    """Encode a closed function schema with nullable optional parameters."""
    function = tool.openai_schema["function"]
    parameters = dict(function["parameters"])
    properties = dict(parameters.get("properties", {}))
    required = set(parameters.get("required", []))
    for name, schema in properties.items():
        if name not in required and not any(
            option.get("type") == "null" for option in schema.get("anyOf", [])
        ):
            properties[name] = {"anyOf": [schema, {"type": "null"}]}
    parameters.update(
        properties=properties, required=list(properties), additionalProperties=False
    )
    return {
        "type": "function",
        "name": function["name"],
        "description": function["description"],
        "parameters": parameters,
    }


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _clip_output(output: str, byte_limit: int) -> str:
    encoded = output.encode()
    if len(encoded) <= byte_limit:
        return output
    kept = encoded[: max(0, byte_limit - 96)].decode("utf-8", "ignore")
    dropped = len(encoded) - len(kept.encode())
    return f"{kept}...[truncated {dropped} bytes; re-query with a smaller limit/offset]"


class LiveDisconnected(ConnectionError):
    """The active Live session closed before the benchmark ended the call."""


class OpenAILiveProvider:
    """Translate Live WebSocket messages, keeping tool handoffs response-scoped."""

    def __init__(
        self,
        *,
        model: str,
        config: LiveConfig,
        reasoning_effort: str | None = None,
        api_key: str | None = None,
        trace_path: Path | None = None,
    ) -> None:
        self.model = model
        self.config = config
        self.reasoning_effort = (
            config.backend_reasoning_effort
            if reasoning_effort is None
            else reasoning_effort
        )
        self.api_key = api_key
        self.trace_path = trace_path
        self.session_id: str | None = None
        self.disconnect_reason: str | None = None
        self.delegation_count = 0
        self._ws = None
        self._trace = None
        self._early_events: deque[dict] = deque()
        self._seen_event_ids: set[str] = set()
        self._input_muted: bool | None = None
        self._unmute_at: float | None = None
        self._active_responses: dict[str, str] = {}
        self._seen_responses: set[str] = set()
        self._terminal_responses: set[str] = set()
        self._tool_items: dict[str, dict[str, dict]] = {}
        self._unbound_items: dict[str, dict[str, dict]] = {}
        self._pending: dict[str, set[str]] = {}
        self._call_responses: dict[str, str] = {}
        self._surfaced: set[str] = set()
        self._aborted: set[str] = set()
        self._returned: dict[str, str] = {}
        self._continued: set[str] = set()
        self._continuations: dict[str, str] = {}
        self._shortened: set[str] = set()

    @property
    def is_connected(self) -> bool:
        return self._ws is not None and self.disconnect_reason is None

    def _record(self, direction: str, event: dict) -> None:
        if self._trace is not None:
            self._trace.write(
                _json(
                    {"timestamp": time.time(), "direction": direction, "event": event}
                )
                + "\n"
            )

    @staticmethod
    def _trace_event(event: dict) -> dict:
        if event["type"] in {
            "session.input_audio.append",
            "session.output_audio.delta",
        }:
            audio = event.get("audio", event.get("delta", ""))
            return {
                "type": event["type"],
                "event_id": event.get("event_id"),
                "base64_length": len(audio),
            }
        return event

    async def _send(self, event: dict) -> None:
        if not self.is_connected:
            raise LiveDisconnected(self.disconnect_reason or "Live websocket is closed")
        try:
            await self._ws.send(_json(event))
        except (ConnectionClosed, OSError) as error:
            # The receiver can still have frames buffered after a send fails.
            raise LiveDisconnected(str(error)) from error
        self._record("sent", self._trace_event(event))

    async def _receive(self, timeout: float) -> dict | None:
        try:
            async with asyncio.timeout(timeout):
                while True:
                    message = await self._ws.recv()
                    try:
                        data = json.loads(message)
                    except (ValueError, UnicodeDecodeError):
                        continue  # The gateway also sends non-JSON keepalives.
                    if not isinstance(data, dict) or not isinstance(
                        data.get("type"), str
                    ):
                        continue
                    event_id = data.get("event_id")
                    if event_id:
                        if event_id in self._seen_event_ids:
                            continue
                        if len(self._seen_event_ids) >= 20_000:
                            self._seen_event_ids.clear()
                        self._seen_event_ids.add(event_id)
                    self._record("received", self._trace_event(data))
                    return data
        except TimeoutError:
            return None
        except (ConnectionClosed, OSError) as error:
            self.disconnect_reason = str(error)
            raise LiveDisconnected(self.disconnect_reason) from error

    def _build_session(self, system_prompt: str, tools: list[Tool]) -> dict:
        responses = {
            "model": self.config.backend_model,
            "instructions": self.config.render_backend_prompt(system_prompt),
            "tools": [_response_tool(tool) for tool in tools],
            "tool_choice": "auto",
            "parallel_tool_calls": True,
        }
        if self.reasoning_effort is not None:
            responses["reasoning"] = {"effort": self.reasoning_effort}
        if self.config.backend_max_output_tokens is not None:
            responses["max_output_tokens"] = self.config.backend_max_output_tokens
        if self.config.backend_verbosity is not None:
            responses["text"] = {"verbosity": self.config.backend_verbosity}
        voice = self.config.voice
        return {
            "model": self.model,
            "instructions": self.config.render_frontend_prompt(system_prompt),
            "audio": {
                "format": {
                    "type": "audio/pcm",
                    "rate": DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
                },
                "output": {
                    "voice": {"id": voice} if voice.startswith("voice_") else voice
                },
            },
            "delegation": {"type": "responses", "responses": responses},
        }

    async def connect(self, system_prompt: str, tools: list[Tool]) -> None:
        """Open the Live websocket and wait for session.start acknowledgement."""
        load_provider_environment()
        key = (
            self.api_key
            or os.environ.get("OPENAI_LIVE_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )
        if not key:
            raise ValueError(
                "Set OPENAI_LIVE_API_KEY or OPENAI_API_KEY for OpenAI Live"
            )
        transport = os.environ.get("OPENAI_LIVE_TRANSPORT", "ws")
        if transport != "ws":
            raise ValueError("OpenAI Live requires OPENAI_LIVE_TRANSPORT=ws")
        gateway = os.environ.get("OPENAI_LIVE_BASE_URL")
        base = urlsplit(gateway or "https://api.openai.com")
        scheme = {"https": "wss", "http": "ws"}.get(base.scheme, base.scheme)
        query = urlencode({"model": self.model}) if gateway else ""
        url = urlunsplit(
            (
                scheme,
                base.netloc,
                base.path.rstrip("/") + "/v1/live/sessions",
                query,
                "",
            )
        )
        try:
            if self.trace_path is not None:
                self.trace_path.parent.mkdir(parents=True, exist_ok=True)
                self._trace = self.trace_path.open("a", encoding="utf-8", buffering=1)
            self._ws = await websockets.connect(
                url,
                additional_headers={"Authorization": f"Bearer {key}"},
                open_timeout=20,
                close_timeout=1,
                # Some gateway proxies corrupt the stream on client ping frames.
                ping_interval=None,
            )
            await self._send(
                {
                    "type": "session.start",
                    "event_id": "event_start",
                    "session": self._build_session(system_prompt, tools),
                }
            )
            async with asyncio.timeout(20):
                while (event := await self._receive(20)) is not None:
                    if event["type"] == "session.started":
                        self.session_id = (event.get("session") or {}).get("id")
                        return
                    if event["type"] in {"error", "session.closed"}:
                        await self._normalize_event(event)
                    else:
                        self._early_events.append(event)
            raise TimeoutError("Live session.start was not acknowledged")
        except BaseException:
            await self.disconnect()
            raise

    async def signal_caller_speech(self, active: bool) -> None:
        """Mute at end of turn and optionally resume ambient input shortly after."""
        delay = self.config.turn_end_unmute_delay_seconds
        if delay < 0 or self._input_muted is (not active):
            return
        await self._set_input_muted(not active)
        self._unmute_at = time.monotonic() + delay if not active and delay > 0 else None

    async def _set_input_muted(self, muted: bool) -> None:
        await self._send(
            {
                "type": "session.input_audio.mute"
                if muted
                else "session.input_audio.unmute"
            }
        )
        self._input_muted = muted

    async def cancel_response(self) -> None:
        """Send the gateway an advisory frontend cancellation on barge-in."""
        await self._send(
            {"type": "response.cancel", "event_id": f"event_cancel_barge_{uuid4().hex}"}
        )

    async def send_audio(self, audio: bytes) -> None:
        if self._unmute_at is not None and time.monotonic() >= self._unmute_at:
            if self._input_muted:
                await self._set_input_muted(False)
            self._unmute_at = None
        await self._send(
            {
                "type": "session.input_audio.append",
                "audio": base64.b64encode(audio).decode("ascii"),
            }
        )

    async def receive_events_for_duration(
        self, duration: float
    ) -> list[BaseRealtimeEvent]:
        """Read one frame, returning every tool call from a completed batch together."""
        if self.disconnect_reason is not None:
            await asyncio.sleep(duration)
            return []
        try:
            data = (
                self._early_events.popleft()
                if self._early_events
                else await self._receive(duration)
            )
            return await self._normalize_event(data) if data else []
        except LiveDisconnected:
            return []

    async def _normalize_event(self, data: dict) -> list[BaseRealtimeEvent]:
        event_type = data["type"]
        if event_type == "session.output_audio.delta":
            pcm = base64.b64decode(data["delta"])
            if len(pcm) % 2:
                raise ValueError("Live output contains an incomplete PCM16 sample")
            # The gateway streams ambient silence continuously.
            if not pcm or audioop.rms(pcm, 2) < 32:
                return []
            return [
                AudioDeltaEvent(
                    type="response.output_audio.delta",
                    delta=data["delta"],
                    event_id=data.get("event_id"),
                    response_id=data.get("response_id"),
                    item_id=data.get("item_id"),
                )
            ]
        if event_type == "session.delegation.created":
            self.delegation_count += 1
        elif event_type == "session.closed":
            self.disconnect_reason = f"Live session closed: {self.session_id}"
            raise LiveDisconnected(self.disconnect_reason)
        elif event_type == "error":
            await self._handle_error(data.get("error") or {})
            return []
        elif event_type == "response.event":
            return await self._handle_backend_event(
                data["delegation_id"], data["event"]
            )
        return [parse_realtime_event(data)]

    async def _handle_backend_event(
        self, delegation_id: str, event: dict
    ) -> list[BaseRealtimeEvent]:
        kind = event["type"]
        response = event.get("response") or {}
        explicit_id = response.get("id") or event.get("response_id")
        response_id = explicit_id or self._active_responses.get(delegation_id)

        if kind in {"response.created", "response.in_progress"} and explicit_id:
            if (
                response_id not in self._seen_responses
                and response_id not in self._terminal_responses
            ):
                self._active_responses[delegation_id] = response_id
                self._seen_responses.add(response_id)
                unbound = self._unbound_items.pop(delegation_id, {})
                if unbound:
                    self._tool_items.setdefault(response_id, {}).update(unbound)
        elif (
            kind == "response.output_item.done"
            and event["item"]["type"] == "function_call"
        ):
            item = event["item"]
            if response_id is None:
                self._unbound_items.setdefault(delegation_id, {})[item["call_id"]] = (
                    item
                )
            elif response_id not in self._terminal_responses:
                self._tool_items.setdefault(response_id, {})[item["call_id"]] = item
        elif kind == "response.completed" and response_id:
            if response_id in self._terminal_responses:
                return []
            self._terminal_responses.add(response_id)
            items = self._tool_items.pop(response_id, {})
            if delegation_id not in self._active_responses:
                items.update(self._unbound_items.pop(delegation_id, {}))
            # The server compacts response.output. item.done defines the batch.
            new_items = [
                item
                for call_id, item in items.items()
                if call_id not in self._surfaced | self._aborted
            ]
            if new_items:
                required = {item["call_id"] for item in new_items}
                self._pending[response_id] = required
                self._call_responses.update(dict.fromkeys(required, response_id))
                self._surfaced.update(required)
                return [
                    FunctionCallArgumentsDoneEvent(
                        type="response.function_call_arguments.done",
                        call_id=item["call_id"],
                        name=item["name"],
                        arguments=item.get("arguments", "{}"),
                    )
                    for item in new_items
                ]
        elif kind in {"response.failed", "response.incomplete", "error"}:
            self._abort(response_id)
            if response_id is None:
                self._aborted.update(self._unbound_items.pop(delegation_id, {}))
            error = (
                event.get("error")
                or (response.get("status_details") or {}).get("error")
                or {}
            )
            if error.get("code") in FILTER_ERRORS:
                return []
            raise RuntimeError(f"Live backend failed: {event}")
        return []

    def _abort(self, response_id: str | None) -> None:
        if response_id is not None:
            self._terminal_responses.add(response_id)
            self._aborted.update(self._tool_items.pop(response_id, {}))
            self._aborted.update(self._pending.pop(response_id, set()))

    async def _handle_error(self, error: dict) -> None:
        code = error.get("code")
        event_id = error.get("client_event_id") or ""
        call_id = event_id.removeprefix("event_tool_output_")
        is_output = event_id.startswith("event_tool_output_")
        if code == "response_input_buffer_full":
            if (
                is_output
                and call_id in self._returned
                and call_id not in self._shortened
            ):
                output = _clip_output(self._returned[call_id], BUFFER_FULL_RETRY_BYTES)
                self._shortened.add(call_id)
                await self._send_output(call_id, output, event_id + "_shortened")
                response_id = self._call_responses.get(call_id)
                if response_id in self._continued:
                    await self._continue(
                        response_id, f"continue_{response_id}_{call_id}_shortened"
                    )
                return
        elif event_id.startswith("event_cancel_barge"):
            return
        elif "handoff incomplete" in str(error.get("message", "")).lower():
            # Delayed rejections only close the response named by the client event.
            self._abort(self._continuations.get(event_id))
            return
        elif code in FILTER_ERRORS or event_id.startswith("continue_") or is_output:
            logger.debug("Live ended a response round ({}, {})", code, event_id)
            return
        raise RuntimeError(f"Live API error (client_event_id={event_id}): {error}")

    async def _send_output(self, call_id: str, output: str, event_id: str) -> str:
        item = {"type": "function_call_output", "call_id": call_id, "output": output}
        event = {"type": "response.item.create", "event_id": event_id, "item": item}
        if len(_json(event).encode()) > WS_MAX_FRAME_BYTES:
            # Escaped control characters can expand a clipped string on the wire.
            limit = min(len(output.encode()), WS_MAX_FRAME_BYTES)
            while len(_json(event).encode()) > WS_MAX_FRAME_BYTES:
                limit //= 2
                if not limit:
                    raise ValueError(
                        "Live tool output envelope exceeds the frame limit"
                    )
                item["output"] = _clip_output(output, limit)
        await self._send(event)
        return item["output"]

    async def send_tool_result(
        self, call_id: str, result: str, request_response: bool = True
    ) -> None:
        """Deliver one output, continuing only when every call in its batch returned."""
        if call_id not in self._aborted and call_id not in self._returned:
            try:
                result = _json(json.loads(result))
            except ValueError:
                pass
            self._returned[call_id] = await self._send_output(
                call_id, result, f"event_tool_output_{call_id}"
            )
        if request_response:
            await self.continue_tool_batches()

    async def _continue(self, response_id: str, event_id: str) -> None:
        self._continuations[event_id] = response_id
        await self._send({"type": "response.create", "event_id": event_id})
        self._continued.add(response_id)

    async def continue_tool_batches(self) -> None:
        for response_id, required in list(self._pending.items()):
            if required <= self._returned.keys():
                await self._continue(response_id, f"continue_{response_id}")
                self._pending.pop(response_id, None)

    async def disconnect(self) -> None:
        """Close the Live session and release its transport and private trace."""
        try:
            if self._ws is not None:
                try:
                    if self.session_id and self.is_connected:
                        with suppress(LiveDisconnected, TimeoutError):
                            async with asyncio.timeout(1):
                                await self._send({"type": "session.close"})
                                while (event := await self._receive(1)) is not None:
                                    if event["type"] == "session.closed":
                                        break
                finally:
                    await self._ws.close()
                    self._ws = None
        finally:
            if self._trace is not None:
                self._trace.close()
                self._trace = None
