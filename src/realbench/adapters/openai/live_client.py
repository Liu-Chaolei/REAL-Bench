"""Client-owned GPT-Live delegations using the configured Responses backend."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field

import httpx

from realbench.utils.errors import safe_error_text


def _commentary_parts(text: str) -> Iterator[str]:
    """Stay within Live's 500-token append limit without a tokenizer download."""
    # One UTF-8 byte per token is a conservative bound. Prefer word boundaries.
    while len(text.encode()) > 500:
        prefix = text.encode()[:500].decode("utf-8", errors="ignore")
        cut = prefix.rfind(" ") + 1 or len(prefix)
        yield text[:cut]
        text = text[cut:]
    if text:
        yield text


# Allow the last input-transcript deltas to arrive after caller playback ends.
TRANSCRIPT_TAIL_SECONDS = 0.6


@dataclass
class _CallerTurn:
    end: asyncio.Future[int] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )
    first_user_ms: int | None = None
    last_user_ms: int = -1


class LiveClientDelegation:
    """One serial backend conversation per Live session, independent of audio ticks."""

    def __init__(
        self,
        url: str,
        key: str,
        settings: dict,
        events: asyncio.Queue,
        send: Callable[[dict], Awaitable[None]],
        record: Callable[[str, dict], None],
    ) -> None:
        self.url = url
        self.key = key
        self.settings = settings
        self.http = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {key}"}, timeout=120
        )
        self.events = events
        self.send = send
        self.record = record
        self.transcript: list[tuple[int, str, str]] = []
        self.updated = asyncio.Event()
        self.last_cutoff = -1
        self.history: list[dict] = []
        self.seen: set[str] = set()
        self.requests: asyncio.Queue[tuple[str, int, _CallerTurn | None]] = (
            asyncio.Queue()
        )
        self.caller_turn: _CallerTurn | None = None
        self.tail_timer: asyncio.TimerHandle | None = None
        self.worker: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future[str]] = {}
        self.seen_calls: set[str] = set()
        self.tool_output_bytes = 0
        self.tool_output_items = 0

    def _finish_caller_turn(self) -> None:
        if self.tail_timer is not None:
            self.tail_timer.cancel()
            self.tail_timer = None
        if self.caller_turn is not None and not self.caller_turn.end.done():
            self.caller_turn.end.set_result(self.caller_turn.last_user_ms)

    def caller_speech(self, active: bool) -> None:
        """Bind delegations to the currently playing caller turn on the provider loop."""
        if active:
            self._finish_caller_turn()
            self.caller_turn = _CallerTurn()
        elif self.caller_turn is not None and not self.caller_turn.end.done():
            if self.tail_timer is None:
                self.tail_timer = asyncio.get_running_loop().call_later(
                    TRANSCRIPT_TAIL_SECONDS, self._finish_caller_turn
                )

    def transcript_delta(self, role: str, data: dict) -> None:
        if data["delta"]:
            turn = self.caller_turn
            if role == "user" and turn is not None and not turn.end.done():
                if turn.first_user_ms is None:
                    turn.first_user_ms = data["start_ms"]
                turn.last_user_ms = max(turn.last_user_ms, data["start_ms"])
            self.transcript.append((data["start_ms"], role, data["delta"]))
            self.updated.set()

    def delegate(self, data: dict) -> None:
        delegation = data["delegation"]
        if delegation["target"] != "client":
            raise RuntimeError("Live session did not select client delegation")
        identifier = delegation["id"]
        if identifier not in self.seen:
            self.seen.add(identifier)
            cutoff = data["offset_ms"]
            turn = self.caller_turn
            if (
                turn is not None
                and turn.first_user_ms is not None
                and cutoff < turn.first_user_ms
            ):
                turn = None
            self.requests.put_nowait((identifier, cutoff, turn))
            if self.worker is None:
                self.worker = asyncio.create_task(self._run())

    async def _take_transcript(self, cutoff: int) -> list[dict]:
        # ASR deltas and delegation metadata travel independently. Give a late
        # user transcript a chance to arrive without consuming the NEXT request.
        def has_user() -> bool:
            return any(
                self.last_cutoff < t <= cutoff and role == "user"
                for t, role, _ in self.transcript
            )

        if not has_user():
            try:
                async with asyncio.timeout(2):
                    while not has_user():
                        self.updated.clear()
                        await self.updated.wait()
            except TimeoutError:
                self.last_cutoff = max(self.last_cutoff, cutoff)
                return []
        messages = []
        for t, role, delta in sorted(self.transcript, key=lambda item: item[0]):
            if t > cutoff:
                break
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += delta
            else:
                messages.append({"role": role, "content": delta})
        self.last_cutoff = max(self.last_cutoff, cutoff)
        self.transcript = [item for item in self.transcript if item[0] > cutoff]
        return messages

    async def _run(self) -> None:
        while True:
            identifier, cutoff, turn = await self.requests.get()
            try:
                # The server offset can land halfway through a spoken request.
                # Use Live transcript timestamps (not the local PCM clock) to
                # include the rest of this turn without taking the following one.
                through = max(cutoff, await turn.end) if turn is not None else cutoff
                if turn is not None and through <= self.last_cutoff:
                    self.record(
                        "client_delegation_covered",
                        {"delegation_id": identifier, "offset_ms": cutoff},
                    )
                    continue
                messages = await self._take_transcript(through)
                self.record(
                    "client_delegation",
                    {
                        "delegation_id": identifier,
                        "offset_ms": cutoff,
                        "transcript_through_ms": through,
                        "input": messages,
                    },
                )
                if messages:
                    self.history.extend(messages)
                    reply = await self._reply(identifier)
                else:
                    # Reusing the last command could repeat an environment mutation.
                    reply = "Please ask the caller to repeat their request."
                for index, part in enumerate(_commentary_parts(reply)):
                    await self.send(
                        {
                            "type": "session.commentary.append",
                            "event_id": f"result_{identifier}_{index}",
                            "delegation_id": identifier,
                            "content": part,
                        }
                    )
            except Exception as exc:
                self.events.put_nowait(
                    {
                        "type": "error",
                        "error": {
                            "code": "live_client_backend_failed",
                            "message": f"{identifier}: {safe_error_text(str(exc), secrets=(self.key,))}",
                        },
                    }
                )
                return

    async def _reply(self, identifier: str) -> str:
        while True:
            response = await self.http.post(
                self.url,
                json={
                    **self.settings,
                    "input": self.history,
                    "store": False,
                    "include": ["reasoning.encrypted_content"],
                },
            )
            if not response.is_success:
                raise RuntimeError(
                    f"Responses HTTP {response.status_code}: {safe_error_text(response.text, secrets=(self.key,))}"
                )
            body = response.json()
            if body.get("status") != "completed":
                raise RuntimeError(
                    f"Responses {body.get('status')}: {body.get('error') or body.get('incomplete_details')}"
                )
            items = body["output"]
            calls = [item for item in items if item["type"] == "function_call"]
            self.record(
                "client_backend",
                {
                    "delegation_id": identifier,
                    "response_id": body.get("id"),
                    "call_ids": [item["call_id"] for item in calls],
                },
            )
            # Stateless Responses needs the reasoning items as well as calls and outputs.
            self.history.extend(items)
            if not calls:
                reply = "\n".join(
                    part.get("text") or part.get("refusal", "")
                    for item in items
                    if item["type"] == "message" and item.get("phase") != "commentary"
                    for part in item.get("content", [])
                    if part["type"] in {"output_text", "refusal"}
                ).strip()
                if not reply:
                    raise RuntimeError(
                        "Responses completed without a final message or tool calls"
                    )
                return reply
            call_ids = [call["call_id"] for call in calls]
            if len(set(call_ids)) != len(calls) or self.seen_calls.intersection(
                call_ids
            ):
                raise RuntimeError("Responses repeated a tool call ID")
            self.seen_calls.update(call_ids)
            for call in calls:
                self.pending[call["call_id"]] = (
                    asyncio.get_running_loop().create_future()
                )
                self.events.put_nowait(
                    {
                        "type": "response.function_call_arguments.done",
                        "call_id": call["call_id"],
                        "name": call["name"],
                        "arguments": call["arguments"],
                    }
                )
            results = await asyncio.gather(*(self.pending[key] for key in call_ids))
            for key, result in zip(call_ids, results, strict=True):
                del self.pending[key]
                self.history.append(
                    {"type": "function_call_output", "call_id": key, "output": result}
                )

    def tool_result(self, call_id: str, result: str) -> None:
        pending = self.pending.get(call_id)
        if pending is None and call_id not in self.seen_calls:
            raise RuntimeError(f"Unknown client tool call {call_id}")
        if pending is not None and not pending.done():
            self.tool_output_items += 1
            self.tool_output_bytes += len(result.encode())
            pending.set_result(result)

    async def close(self) -> None:
        self._finish_caller_turn()
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        self.pending.clear()
        await self.http.aclose()
