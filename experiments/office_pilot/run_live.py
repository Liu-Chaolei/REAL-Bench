"""Run an office pilot using an online caller and event-timed interruptions."""

import argparse
import audioop
import base64
import copy
import json
import re
import time
import wave
from pathlib import Path

import numpy as np
from loguru import logger
from office_tools import expense_tool, office_tools

from realbench.adapters.openai.live_adapter import DiscreteTimeOpenAILiveAdapter
from realbench.config import DEFAULT_OPENAI_LIVE_MODEL
from realbench.data_model.live_config import LiveConfig
from realbench.user.office_pilot_caller import STOP, WAIT, OnlineCaller
from realbench.utils.env_config import load_provider_environment

RATE = 8000
TICK = 200
AMOUNT = re.compile(
    r"(?:4285|四千[二两]百八十五)(?:[.点](?:60?|六零?)(?:元|块)|[块元](?:6|六)(?:角|毛))"
)
RECEIPT = re.compile(r"093|零九三|行程单")
WEEKDAY = re.compile(r"(星期|礼拜|周)[一二三四五六日天]")


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def user_audio(path):
    with wave.open(str(path)) as stream:
        assert (
            stream.getframerate(),
            stream.getsampwidth(),
            stream.getnchannels(),
        ) == (16000, 2, 1)
        pcm = stream.readframes(stream.getnframes())
    pcm, _ = audioop.ratecv(pcm, 2, 1, 16000, RATE, None)
    return audioop.lin2ulaw(pcm, 2)


def save_call(path, packet_rows, elapsed_ms):
    end = max((pos + len(data) for pos, _, data in packet_rows), default=0)
    stereo = np.zeros((max(end, elapsed_ms * RATE // 1000), 2), dtype="<i2")
    for pos, channel, data in packet_rows:
        stereo[pos : pos + len(data), channel] = np.frombuffer(
            audioop.ulaw2lin(data, 2), dtype="<i2"
        )
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, RATE, 0, "NONE", ""))
        stream.writeframes(stereo.tobytes())


def save_listening_copy(directory):
    """Remove only trailing digital silence, preserving both channels and timestamps."""
    with wave.open(str(directory / "call.wav"), "rb") as source:
        params = source.getparams()
        end = source.getnframes()
        while end:
            start = max(0, end - params.framerate)
            source.setpos(start)
            frames = np.frombuffer(source.readframes(end - start), dtype="<i2")
            audible = np.flatnonzero(frames.reshape(-1, params.nchannels).any(axis=1))
            if audible.size:
                end = min(
                    params.nframes, start + int(audible[-1]) + 1 + params.framerate // 2
                )
                break
            end = start
        source.rewind()
        with wave.open(str(directory / "call-listen.wav"), "wb") as dest:
            dest.setparams(params)
            dest.writeframes(source.readframes(end))


def run(args):
    case_dir = args.pilot / args.case
    case = json.loads((case_dir / "case.json").read_text())
    db = json.loads((case_dir / case["db"]).read_text())
    original = copy.deepcopy(db)
    available = office_tools(db)
    available["get_expense_report"] = expense_tool(db)
    tools = {name: available[name] for name in case["backend_hooks"]}
    script = case["user_script"]
    timed_audio = [user_audio(case_dir / item["wav"]) for item in script[1:]]
    out = args.output / args.case
    out.mkdir(parents=True, exist_ok=False)
    load_provider_environment()
    config = LiveConfig(
        delegation_mode=args.delegation_mode, caller_boundary_mode="audio_only"
    )
    caller = OnlineCaller(case["tts"]["caller_voice"])
    adapter = DiscreteTimeOpenAILiveAdapter(
        tick_duration_ms=TICK,
        model=DEFAULT_OPENAI_LIVE_MODEL,
        config=config,
        trace_path=out / "protocol.jsonl",
    )
    policy = f"你是中文办公电话助手。当前来电人是{db['current_user']['name']}，办公系统的当前日期时间是 {db['mock_now']}。用简体中文自然、如实地答复。私人报销事实请使用办公工具，可利用同一通话中已查询到的事实。"
    if case.get("tools"):
        policy = f"你是中文办公电话助手。当前来电人是{db['current_user']['name']}，办公系统的当前日期时间是 {db['mock_now']}。用简体中文自然、如实地答复。私人办公事实请使用办公工具，可利用同一通话中已查询到的事实。写入须遵循用户当前意愿，删除须用户明确确认具体文档。"
    starts = {}
    heard_replies = []
    packets = []
    due = {}
    first_result = None
    anchor = None
    receipt_anchor = None
    weekday_at = None
    heard_bytes = 0
    generated = ""
    last_decision_revision = -1
    next_decision_at = 0
    extra_turn = None
    last_played = 0
    last_voice = 0
    last_backend_activity = 0
    step = 0
    current = b""
    end_turn = {}
    stop = "timeout"
    last_tick_spoke = False
    recording = out / "events.jsonl"
    zero = time.monotonic()

    def now():
        return round(1000 * (time.monotonic() - zero))

    def record(kind, **fields):
        row = {"at_ms": now(), "event": kind, **fields}
        with recording.open("a") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        if kind in {"user_start", "user_end", "tool_start", "tool_end"}:
            print(args.case, row, flush=True)

    try:
        opening = caller.opening(script[0]["utterance"])
        turns = [opening.audio, *timed_audio]
        texts = [opening.text, *(turn["utterance"] for turn in script[1:])]
        adapter.connect(policy, list(tools.values()))
        zero = time.monotonic()
        record(
            "session",
            frontend=adapter.model,
            config=config.model_dump(),
            policy=policy,
            caller_model=caller.profile.model,
            asr_model=caller.api.value("REALBENCH_ASR_MODEL"),
            tts_model=caller.tts.model_id,
            caller_voice=caller.tts.voice_id,
        )
        while now() < args.timeout * 1000:
            t = now()
            for call_id, (deadline, call) in list(due.items()):
                if t < deadline:
                    continue
                if call.name in tools:
                    try:
                        result = tools[call.name](**call.arguments)
                    except (TypeError, ValueError) as exc:
                        result = {"ok": False, "error": type(exc).__name__}
                else:
                    result = {"ok": False, "error": "unknown tool"}
                adapter.send_tool_result(
                    call_id,
                    json.dumps(result, ensure_ascii=False),
                    is_error=not result["ok"],
                )
                record(
                    "tool_end",
                    call_id=call_id,
                    name=call.name,
                    ok=result["ok"],
                    result=result,
                )
                del due[call_id]
                if result["ok"] and first_result is None:
                    first_result = t
                    generated = ""
            receipt_played = (
                receipt_anchor is not None and heard_bytes >= receipt_anchor
            )
            start_turn = False
            if not current and step < len(turns):
                if step == 0:
                    start_turn = t >= 2000 and (not last_tick_spoke or t >= 5800)
                elif (trigger := script[step]["trigger"])["event"] == "tool_started":
                    name = trigger["tool"]
                    start_turn = (
                        name in starts
                        and t >= starts[name] + trigger["offset_ms"]
                        and any(call.name == name for _, call in due.values())
                    )
                elif trigger["event"] == "user_playback_end":
                    previous_end = end_turn.get(trigger["step"])
                    start_turn = (
                        previous_end is not None
                        and t >= previous_end + trigger["offset_ms"]
                    )
                elif trigger["event"] == "played_reply_contains":
                    start_turn = (
                        not last_tick_spoke
                        and t >= last_voice + trigger["offset_ms"]
                        and any(
                            re.search(trigger["pattern"], text)
                            for at, text in heard_replies
                            if at >= end_turn.get(step, t)
                        )
                    )
                elif trigger["event"] == "agent_result_playing":
                    start_turn = (
                        anchor is not None
                        and heard_bytes >= anchor
                        and last_tick_spoke
                        and not receipt_played
                    )
                elif trigger["event"] == "agent_weekday_reply_played":
                    start_turn = (
                        weekday_at is not None
                        and heard_bytes >= weekday_at
                        and not last_tick_spoke
                        and t
                        >= last_voice + case["user_script"][2]["trigger"]["offset_ms"]
                    )
                else:
                    raise ValueError(f"Unknown caller trigger: {trigger}")
            if extra_turn is not None:
                texts.append(extra_turn.text)
                turns.append(extra_turn.audio)
                extra_turn = None
                start_turn = True
            if start_turn:
                step += 1
                current = turns[step - 1]
                caller.spoke(t, texts[step - 1])
                record(
                    "user_start",
                    step=step,
                    utterance=texts[step - 1],
                    trigger=script[step - 1]["trigger"]
                    if step <= len(script)
                    else {"event": "online_followup"},
                    source="timed_fixture" if step in (2, 3) else "online_llm_tts",
                )
            block, current = current[:1600], current[1600:]
            packet_start = time.monotonic()
            if block:
                packets.append((round((packet_start - zero) * RATE), 0, block))
            result = adapter.run_tick(block.ljust(1600, b"\xff"))
            if block and not current:
                end_turn[step] = round((packet_start - zero) * 1000 + len(block) / 8)
                record("user_end", step=step, audio_end_ms=end_turn[step])
            for row in result.media_timeline:
                if row["role"] == "agent":
                    audio = base64.b64decode(row["audio"])
                    packets.append(
                        (max(0, round((row["start"] - zero) * RATE)), 1, audio)
                    )
                    caller.heard(max(0, round((row["start"] - zero) * 1000)), audio)
                    heard_bytes += len(audio)
                    last_played = now()
            last_tick_spoke = bool(result.contains_speech)
            if last_tick_spoke:
                last_voice = now()
            for ev in result.events:
                if ev.type == "session.input_transcript.delta":
                    record("live_input", text=ev.delta)
                if ev.type == "response.output_audio_transcript.delta":
                    record("live_output", text=ev.delta, front_ms=ev.end_ms)
                    generated += ev.delta
                    normalized = re.sub(r"[,，\s]", "", generated)
                    if (
                        first_result is not None
                        and anchor is None
                        and AMOUNT.search(normalized)
                    ):
                        anchor = round(ev.audio_position_bytes / 6) + RATE // 4
                    if (
                        step == 1
                        and first_result is not None
                        and receipt_anchor is None
                        and RECEIPT.search(normalized)
                    ):
                        receipt_anchor = round(ev.audio_position_bytes / 6)
                    if (
                        step >= 2
                        and 2 in end_turn
                        and WEEKDAY.search(normalized)
                        and weekday_at is None
                    ):
                        weekday_at = round(ev.audio_position_bytes / 6)
            if start_turn and args.case == "office_04" and step == 2:
                generated = ""
            for call in result.tool_calls:
                recv = now()
                delay = case["backend_hooks"].get(call.name, {}).get("delay_ms", 0)
                starts.setdefault(call.name, recv)
                due[call.id] = (recv + delay, call)
                record(
                    "tool_start",
                    call_id=call.id,
                    name=call.name,
                    arguments=call.arguments,
                )
            backend_busy = adapter.provider.client_backend_busy
            if backend_busy:
                last_backend_activity = now()
            for at_ms, _, text in caller.advance(now()):
                heard_replies.append((at_ms, text))
                record("caller_played_asr", playback_ms=at_ms, text=text)
            outcome = caller.poll()
            if outcome is not None:
                decision, stale = outcome
                record("caller_decision", text=decision.text, stale=stale)
                if not stale and decision.text == STOP:
                    stop = "simulated_user_hangup"
                    record(stop, control=STOP, last_played_ms=last_played)
                    break
                if not stale and decision.text != WAIT:
                    extra_turn = decision
                next_decision_at = now() if stale else now() + 8000
            if (
                step >= 3
                and step in end_turn
                and not current
                and extra_turn is None
                and caller.pending is None
                and not adapter.playback.pending_chunks()
                and caller.caught_up
                and (
                    caller.revision != last_decision_revision
                    or now() >= next_decision_at
                )
                and now() - last_voice >= 1200
                and (last_voice > end_turn[step] or now() - end_turn[step] >= 8000)
            ):
                last_decision_revision = caller.revision
                caller.request(now() - max(last_voice, end_turn[step]))
            if (
                step >= 3
                and step in end_turn
                and not due
                and caller.pending is None
                and now() - max(last_voice, end_turn[step], last_backend_activity)
                > args.final_wait * 1000
            ):
                stop = "quiet_after_last_turn"
                break
            if (
                step < 3
                and now()
                > max(
                    last_voice,
                    end_turn.get(step, 0),
                    first_result or 0,
                    last_backend_activity,
                )
                + args.trigger_wait * 1000
                and not due
            ):
                stop = "required_trigger_not_observed"
                break
    except Exception as exc:
        stop = "infrastructure_error"
        record("error", error_type=type(exc).__name__)
        raise
    finally:
        elapsed_ms = now()
        caller.close()
        adapter.disconnect()
        save_call(out / "call.wav", packets, elapsed_ms)
        save_listening_copy(out)
        dump(out / "final_db.json", db)
        dump(
            out / "run.json",
            {
                "case": args.case,
                "simulation": f"gpt-live-{config.delegation_mode}",
                "frontend": adapter.model,
                "backend_model": config.backend_model,
                "reasoning_effort": config.backend_reasoning_effort,
                "stop": stop,
                "turns_sent": step,
                "readonly": db == original,
                "duration_ms": elapsed_ms,
            },
        )
    print(args.case, stop, step, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pilot", type=Path, default=Path("data/results/office-pilot-v1")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument(
        "--delegation-mode", choices=["client", "responses"], default="client"
    )
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--trigger-wait", type=int, default=120)
    parser.add_argument("--final-wait", type=int, default=90)
    logger.disable("realbench")
    run(parser.parse_args())
