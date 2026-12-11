"""The timed caller listens to playback and consumes hangup as a control."""

import audioop
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

from realbench.user import office_pilot_caller as office


def caller(monkeypatch):
    values = {
        "REALBENCH_TTS_MODEL": "test",
        "REALBENCH_TTS_BASE_URL": "https://example.invalid",
    }
    api = SimpleNamespace(value=values.get, directory=Path("."))
    api.text = lambda _: SimpleNamespace(model="mock", litellm_model="openai/mock")
    monkeypatch.setattr(office, "get_api_configuration", lambda: api)
    return office.OnlineCaller("test")


def test_caller_hears_actual_playback_and_discards_stale_stop(monkeypatch):
    c = caller(monkeypatch)
    pcm = (1000).to_bytes(2, "little") * 800
    packet = audioop.lin2ulaw(pcm, 2)

    def recognize(segments):
        assert len(segments) == 1 and segments[0][0] == 250
        assert bytes(segments[0][1]) == audioop.ulaw2lin(packet, 2)
        return [(250, "电话里听到", "答复")]

    monkeypatch.setattr(c, "_recognize", recognize)
    try:
        c.spoke(20, "问题")
        c.heard(250, packet)
        assert not c.caught_up
        c.heard(350, bytes([255]) * 160)
        deadline = time.monotonic() + 2
        while not c.caught_up:
            assert time.monotonic() < deadline
            c.advance(1500)
            time.sleep(0.001)
        assert c.history == [(20, "自己", "问题"), (250, "电话里听到", "答复")]
        future = Future()
        c.pending = (c.revision, future)
        c.heard(2000, packet)
        future.set_result(office.Decision(office.STOP))
        decision, stale = c.poll()
        assert decision.text == office.STOP and stale
    finally:
        c.close()


def test_control_never_reaches_tts(monkeypatch):
    c = caller(monkeypatch)

    def unexpected_tts(*args):
        raise AssertionError("spoke control")

    monkeypatch.setattr(office, "synthesize_qwen", unexpected_tts)
    try:
        for control in (office.STOP, office.WAIT):
            monkeypatch.setattr(
                office, "generate", lambda **_: SimpleNamespace(content=control)
            )
            assert c._say("role", "heard") == office.Decision(control)
    finally:
        c.close()
