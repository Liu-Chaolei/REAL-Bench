"""Exercise the fixed Mandarin voice recipe without a container or API."""

import base64
import json
import wave
from types import SimpleNamespace
from unittest.mock import Mock

from office_pilot import run_live
from office_pilot.fixtures import DATA_DIR


def test_office_qwen_uses_audio_and_real_tool_events(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(
        run_live,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0]),
    )
    caller = Mock(pending=None, caught_up=True, revision=0)
    caller.opening.return_value = SimpleNamespace(text="查九月报销", audio=bytes(1600))
    caller.advance.return_value = []
    caller.poll.side_effect = lambda: (
        (SimpleNamespace(text=run_live.STOP), False) if clock[0] >= 15 else None
    )
    caller.profile.model = caller.tts.model_id = caller.tts.voice_id = "test"
    caller.api.value.return_value = "test-asr"
    monkeypatch.setattr(run_live, "OnlineCaller", lambda _: caller)
    adapter = Mock()
    adapter.get_diagnostic_evidence.return_value = {
        "status": "complete",
        "reason": None,
        "backend_inputs": [],
    }
    adapter.provider.runtime.redact.side_effect = lambda content: content
    adapter.audio_format.sample_rate = 16000
    adapter.playback_audio_format.sample_rate = 24000
    adapter.playback.pending_chunks.return_value = 0
    adapter.provider.metadata = dict(
        frontend_model="front", backend_model="back", locale="zh-CN"
    )
    factory = Mock(return_value=adapter)
    monkeypatch.setattr(run_live, "DiscreteTimeQwenAgentAdapter", factory)
    monkeypatch.setattr(run_live, "load_provider_environment", lambda: None)
    call = SimpleNamespace(
        name="get_expense_report", id="query", arguments={"month": "2026-09"}
    )

    def tick(pcm):
        assert len(pcm) == 6400
        before = clock[0]
        clock[0] = round(before + 0.2, 2)
        playback = []
        if before == 13:
            audio = base64.b64encode(b"\x00\x20" * 4800).decode()
            playback.append(dict(role="agent", start=before, audio=audio))
        return SimpleNamespace(
            media_timeline=playback,
            contains_speech=bool(playback),
            events=[{"type": "gateway_event"}],
            tool_calls=[call] if before == 3 else [],
        )

    adapter.run_tick.side_effect = tick
    path = tmp_path / "qwen.json"
    path.write_text("{}")
    out = tmp_path / "calls"
    args = SimpleNamespace(
        pilot=DATA_DIR / "travel-duo",
        case="seed_0001",
        output=out,
        qwen_agent_config=path,
        timeout=30,
        trigger_wait=20,
        final_wait=20,
    )
    run_live.run(args)
    assert factory.call_args.kwargs["language"] == "zh-CN"
    assert factory.call_args.kwargs["config"].domain == "office_pilot"
    assert adapter.send_tool_result.call_args.args[0] == "query"
    assert json.loads(adapter.send_tool_result.call_args.args[1])["ok"]
    rows = [
        json.loads(line)
        for line in (out / args.case / "events.jsonl").read_text().splitlines()
    ]
    second = next(r for r in rows if r["event"] == "user_start" and r["step"] == 2)
    assert (
        next(r for r in rows if r["event"] == "tool_start")["at_ms"] + 2000
        == second["at_ms"]
    )
    assert second["at_ms"] < next(r for r in rows if r["event"] == "tool_end")["at_ms"]
    with wave.open(str(out / args.case / "call.wav")) as stream:
        assert stream.getnchannels() == 2
        stream.setpos(13 * 8000)
        assert any(stream.readframes(1600)[2::4])
    result = json.loads((out / args.case / "run.json").read_text())
    assert (
        result["frontend"],
        result["backend_model"],
        result["turns_sent"],
        result["stop"],
    ) == ("front", "back", 3, "simulated_user_hangup")
