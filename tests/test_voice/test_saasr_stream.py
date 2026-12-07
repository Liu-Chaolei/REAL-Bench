"""Mechanism tests for sentence-sized SAASR first-audio release."""

import time
from threading import Event

import numpy as np
import pytest

from tau2.data_model.audio import AudioEncoding, AudioFormat, audio_bytes_to_string
from tau2.data_model.dynamic_followup import (
    DynamicFollowupCandidate,
    DynamicFollowupConfig,
    DynamicFollowupContext,
    DynamicFollowupVerification,
)
from tau2.data_model.message import AssistantMessage, UserMessage
from tau2.data_model.voice import SynthesisConfig, VoiceSettings
from tau2.user.user_simulator_streaming import VoiceStreamingUserSimulator
from tau2.voice.saasr import SAASR_AUDIO_FORMAT, SaasrSession, SaasrStream
from tau2.voice.saasr_worker import SaasrWorkerError


class FakeSaasrSession:
    def __init__(self):
        self.calls = []
        self.block_after_first = Event()
        self.cancelled = Event()

    def synthesize(self, text):
        self.calls.append(text)
        if len(self.calls) > 1:
            self.block_after_first.wait(1)
        time.sleep(0.02)
        return b"\x01\x00" * 160, {
            "utterance": len(self.calls) - 1,
            "speech_samples": 160,
            "transport_gain": 1.0,
        }

    synthesize_stream = SaasrSession.synthesize_stream

    def commit(self, message):
        return 0

    def close(self):
        self.block_after_first.set()


def test_sentence_gold_ids_preserve_repetition_within_one_caller_turn(stage_caller):
    from tau2.utils.transcript.audio_text import (
        extract_delivered_text,
        extract_message_uuid,
        merge_audio_script_gold,
    )

    user, _, session = stage_caller
    user.saasr_session = session
    chunks = []
    identities = []
    for segment in range(2):
        message = UserMessage(
            role="user",
            content="Confirm it.",
            is_audio=True,
            audio_content=audio_bytes_to_string(b"\x01\x00" * user.chunk_size),
            audio_format=SAASR_AUDIO_FORMAT.model_copy(),
            audio_script_gold="Confirm it.",
            raw_data={
                "saasr_utterance_id": "one-turn",
                "saasr_foreground": {
                    "utterance": segment,
                    "speech_samples": user.chunk_size,
                    "transport_gain": 1.0,
                },
            },
        )
        sentence = user._create_chunk_messages(message)
        identities.append(extract_message_uuid(sentence[0].audio_script_gold))
        chunks.extend(sentence)
    assert identities[0] != identities[1]
    assert all(chunk.utterance_ids == ["one-turn"] for chunk in chunks)
    assert extract_delivered_text(
        merge_audio_script_gold([chunk.audio_script_gold for chunk in chunks])
    ) == ("Confirm it. Confirm it.", False)


@pytest.fixture
def stage_caller(monkeypatch):
    monkeypatch.setattr(
        "tau2.voice.synthesis.audio_effects.speech_generator.OutOfTurnSpeechGenerator.generate_all",
        lambda *a, **kw: None,
    )
    user = VoiceStreamingUserSimulator(
        tools=None,
        instructions="Find the contact, then arrange the meeting.",
        llm="unused",
        voice_settings=VoiceSettings(
            transcription_config=None, synthesis_config=SynthesisConfig()
        ),
        realtime_generation=False,
        use_llm_backchannel=False,
    )
    user.scenario_stage_ids = {"series_s2_user"}
    session = FakeSaasrSession()

    def synthesize(message, state, **kwargs):
        return message.model_copy(
            update={
                "is_audio": True,
                "audio_content": audio_bytes_to_string(b"\x01\x00" * 160),
                "audio_format": AudioFormat(
                    encoding=AudioEncoding.PCM_S16LE, sample_rate=16000
                ),
            }
        )

    monkeypatch.setattr(user, "synthesize_voice", synthesize)
    monkeypatch.setattr(
        "tau2.user.user_simulator_streaming.generate",
        lambda **kw: pytest.fail("Scripted requests must not call the user LLM"),
    )
    state = user.get_init_state()
    try:
        yield user, state, session
    finally:
        session.close()
        user.stop(state=state)


@pytest.mark.parametrize("renderer", ["standard", "saasr"])
@pytest.mark.parametrize("wording", ["fixed", "dynamic", "fallback"])
def test_stage_context_contains_whole_request_after_audio_is_ready(
    stage_caller, monkeypatch, renderer, wording
):
    user, state, session = stage_caller
    source = "Create the meeting. Use Friday at 15:00 and the contact address."
    rewritten = (
        "Thanks for the contact. Create the meeting on Friday at 15:00 at that address."
    )
    expected = rewritten if wording == "dynamic" else source
    if renderer == "saasr":
        user.saasr_session = session
    if wording != "fixed":
        user.dynamic_followup_config = DynamicFollowupConfig(enabled=True)
        user.scenario_dynamic_stage_ids = {"series_s2_user": 2}
        reply = AssistantMessage(
            role="assistant", content="unused", cost=0, generation_time_seconds=0
        )
        monkeypatch.setattr(
            "tau2.user.user_simulator_streaming.classify_status_affect",
            lambda **kw: (
                DynamicFollowupContext(status="completed", affect="neutral"),
                reply,
            ),
        )

        def followup(**kwargs):
            if wording == "fallback":
                raise ValueError("Use the existing source-request fallback")
            return (
                DynamicFollowupCandidate(utterance=rewritten),
                reply,
                DynamicFollowupVerification(valid=True),
                reply,
            )

        monkeypatch.setattr(
            "tau2.user.user_simulator_streaming.generate_dynamic_followup", followup
        )
    user.queue_scenario_input("series_s2_user", source)
    before = len(state.system_messages)

    message, _ = user._generate_full_duplex_voice_message(None, state)

    assert message.has_audio_content()
    assert user._released_scenario_facts == [expected]
    reminders = state.system_messages[before:]
    assert len(reminders) == 1
    assert f"Your CURRENT request is: {expected}" in reminders[0].content
    if renderer == "saasr":
        assert message.content == expected.split(". ")[0] + "."
        assert not user._saasr_stream.completed.is_set()
        user._saasr_stream.session.block_after_first.set()
        assert user._saasr_stream.completed.wait(timeout=2)
        assert user._poll_saasr_segment(state) == (True, False)
        assert user._released_scenario_facts == [expected]
        assert len(state.system_messages) == before + 1


@pytest.mark.parametrize("outcome", ["cancelled", "failed"])
def test_missing_first_audio_does_not_release_stage_context(
    stage_caller, monkeypatch, outcome
):
    user, state, session = stage_caller
    user.saasr_session = session
    user.queue_scenario_input(
        "series_s2_user", "Create the meeting. Use the contact address."
    )
    before = list(state.system_messages)
    if outcome == "cancelled":
        monkeypatch.setattr(user, "_wait_for_saasr_first_audio", lambda stream: None)
        message, _ = user._generate_full_duplex_voice_message(None, state)
        assert not message.has_audio_content()
    else:

        def fail(text):
            raise RuntimeError("TTS unavailable")

        monkeypatch.setattr(session, "synthesize", fail)
        with pytest.raises(SaasrWorkerError):
            user._generate_full_duplex_voice_message(None, state)
    assert user._released_scenario_facts == []
    assert state.system_messages == before


@pytest.mark.parametrize("renderer", ["standard", "saasr"])
def test_normal_reply_does_not_change_stage_context(
    stage_caller, monkeypatch, renderer
):
    user, state, session = stage_caller
    if renderer == "saasr":
        user.saasr_session = session
    monkeypatch.setattr(
        "tau2.user.user_simulator_streaming.generate",
        lambda **kw: AssistantMessage(role="assistant", content="Yes, please.", cost=0),
    )
    before = list(state.system_messages)
    message, _ = user._generate_full_duplex_voice_message(None, state)
    assert message.has_audio_content()
    assert user._released_scenario_facts == []
    assert state.system_messages == before


@pytest.mark.parametrize("renderer", ["standard", "saasr"])
@pytest.mark.parametrize("grounded", [False, True])
def test_empty_voice_candidate_is_recovered_before_synthesis(
    stage_caller, monkeypatch, renderer, grounded
):
    user, state, session = stage_caller
    if renderer == "saasr":
        user.saasr_session = session
    if grounded:
        user.scenario_constraints = "Preserve the current request."
    monkeypatch.setattr(
        "tau2.user.grounding.validate_user_candidate",
        lambda **kwargs: AssistantMessage(
            role="assistant", content='{"valid":true}', cost=0.1
        ),
    )
    replies = iter([None, "The same request, please."])
    model_calls, syntheses = [], []

    def generate(**kwargs):
        model_calls.append(list(kwargs["messages"]))
        return AssistantMessage(role="assistant", content=next(replies), cost=0.2)

    original = user.synthesize_voice

    def synthesize(message, state, **kwargs):
        syntheses.append(message.content)
        return original(message, state, **kwargs)

    monkeypatch.setattr("tau2.user.user_simulator_streaming.generate", generate)
    monkeypatch.setattr(user, "synthesize_voice", synthesize)
    message, state = user._generate_full_duplex_voice_message(None, state)
    assert message.has_audio_content()
    assert len(model_calls) == 2
    assert syntheses == ([message.content] if renderer == "standard" else [])
    if renderer == "saasr":
        assert session.calls == [message.content]
    assert message.cost == pytest.approx(0.5 if grounded else 0.4)
    assert [e["valid"] for e in user._candidate_recovery_events] == [False, True]


def test_tool_only_voice_reply_bypasses_text_judge_and_tts(stage_caller, monkeypatch):
    from tau2.data_model.message import ToolCall

    user, state, _ = stage_caller
    user.scenario_constraints = "Check the requested contact."
    call = ToolCall(id="contacts", name="Contacts__get_contacts", arguments={})
    monkeypatch.setattr(
        "tau2.user.user_simulator_streaming.generate",
        lambda **kwargs: AssistantMessage(
            role="assistant", content=None, tool_calls=[call]
        ),
    )
    monkeypatch.setattr(
        "tau2.user.grounding.validate_user_candidate",
        lambda **_: pytest.fail("Do not judge a tool-only reply"),
    )
    monkeypatch.setattr(
        user,
        "synthesize_voice",
        lambda *args, **kwargs: pytest.fail("Do not speak a tool-only reply"),
    )
    message, _ = user._generate_full_duplex_voice_message(None, state)
    message.validate()
    assert message.tool_calls[0].requestor == "user"
    assert not message.has_audio_content()
    assert len(user._candidate_recovery_events) == 1


def test_saasr_stream_releases_first_segment_before_completion():
    session = FakeSaasrSession()
    stream = SaasrStream(session, ["first", "second"])
    stream.start()

    first = stream.wait_first(timeout=1)

    assert first["text"] == "first"
    assert first["final"] is False
    assert stream.completed.is_set() is False
    session.block_after_first.set()
    while not stream.completed.is_set():
        time.sleep(0.01)
    second, done = stream.poll()
    assert second["text"] == "second"
    assert done is False
    assert stream.poll() == (None, True)
    stream.close()


def test_saasr_stream_cancels_queued_segments():
    session = FakeSaasrSession()
    stream = SaasrStream(session, ["first", "second", "third"])
    stream.start()
    assert stream.wait_first(timeout=1)["text"] == "first"
    stream.cancel()
    stream.close()
    assert stream.cancelled.is_set()


def test_saasr_stream_cancel_wakes_first_audio_waiter():
    """Cancelling before the first segment cannot leave a blocking waiter."""

    class Session:
        def synthesize(self, text):
            time.sleep(1)
            return b"\0\0", {"speech_samples": 1, "transport_gain": 1.0}

    stream = SaasrStream(Session(), ["first"])
    stream.start()
    stream.cancel()
    assert stream.wait_first(timeout=0.1) is None
    stream.close()


def test_saasr_foreground_can_use_standard_qwen_tts_callback(tmp_path):
    session = object.__new__(SaasrSession)
    session.counter = iter(range(10))
    session.foreground_synthesizer = lambda text: (
        b"\x10\x00" * 160,
        {"provider": "qwen", "sample_rate": 16000},
    )
    session.events = []
    session.directory = tmp_path
    session.cancelled = __import__("threading").Event()
    session.request = lambda *args, **kwargs: None

    audio, metadata = session.synthesize("hello")

    assert len(audio) == 320
    assert metadata["provider"] == "qwen"
    assert metadata["speech_samples"] == 160
    assert metadata["transport_gain"] == 1.0


def test_saasr_mixes_ambience_only_during_caller_speech():
    session = object.__new__(SaasrSession)
    session.started = True
    session.position = 0
    session.background = np.arange(16) / 32
    session.noise = np.arange(16) / 64
    session.fade = 0
    session.noise_gain = 0.5
    session.target_peak = 1.0
    session.tick_counter = iter(range(5))
    session.pending_ticks = {}

    silent, tick = session.mix_tick(None, count=4)
    assert silent == bytes(8)
    assert session.pending_ticks[tick]["sample"] == 0

    rate = SAASR_AUDIO_FORMAT.sample_rate
    speech = UserMessage(
        role="user",
        is_audio=True,
        audio_content=audio_bytes_to_string(
            np.array([0, 100, 200, 10], "<i2").tobytes()
        ),
        audio_format=SAASR_AUDIO_FORMAT,
        contains_speech=True,
        raw_data={"speech_range_seconds": [1 / rate, 3 / rate]},
    )
    mixed, tick = session.mix_tick(speech, count=4)
    tracks = session.pending_ticks[tick]["tracks"]
    np.testing.assert_array_equal(tracks["background"], [0, 5 / 32, 6 / 32, 0])
    np.testing.assert_array_equal(tracks["noise"], [0, 5 / 128, 6 / 128, 0])
    expected = np.array([0, 100, 200, 10]) + 32767 * (
        tracks["background"] + tracks["noise"]
    )
    np.testing.assert_array_equal(np.frombuffer(mixed, "<i2"), np.rint(expected))

    silent, tick = session.mix_tick(None, count=4)
    assert silent == bytes(8)
    assert session.pending_ticks[tick]["sample"] == 8

    speech.audio_content = audio_bytes_to_string(bytes(8))
    silent, tick = session.mix_tick(speech, count=4)
    assert silent == bytes(8)
    np.testing.assert_array_equal(session.pending_ticks[tick]["tracks"]["noise"], 0)

    insert = np.full(4, 0.125)
    mixed, tick = session.mix_tick(None, count=4, interaction_insert=insert)
    np.testing.assert_array_equal(
        session.pending_ticks[tick]["tracks"]["mixed"], insert
    )
    np.testing.assert_array_equal(np.frombuffer(mixed, "<i2"), np.full(4, 4096))
    assert session.position == 20


def test_no_realtime_saasr_consumes_following_segments(monkeypatch):
    """Synchronous first audio must not bypass the remaining sentence queue."""
    from types import SimpleNamespace

    from tau2.data_model.message import TurnTakingAction, UserMessage
    from tau2.data_model.voice import SynthesisConfig, VoiceSettings
    from tau2.user.user_simulator_streaming import VoiceStreamingUserSimulator

    user = VoiceStreamingUserSimulator(
        tools=None,
        instructions="Ask for help.",
        llm="unused",
        voice_settings=VoiceSettings(
            transcription_config=None, synthesis_config=SynthesisConfig()
        ),
        realtime_generation=False,
        saasr_session=SimpleNamespace(),
        use_llm_backchannel=False,
    )
    state = user.get_init_state()
    queued = UserMessage(role="user", content="next sentence")
    items = iter([(None, False), ({"text": "next sentence"}, False)])
    user._saasr_stream = SimpleNamespace(poll=lambda: next(items), base_raw_data={})
    monkeypatch.setattr(user, "_create_chunk_messages", lambda _: [queued])
    monkeypatch.setattr(
        user,
        "_compute_turn_taking_action",
        lambda s: TurnTakingAction(action="keep_talking" if s.is_talking else "wait"),
    )
    assert user._next_turn_taking_action(state).info == "SAASR audio pending"
    # A completed segment is queued through the existing message constructor.
    items = iter(
        [
            (
                {
                    "text": "next sentence",
                    "audio": b"\0\0",
                    "metadata": {},
                    "final": True,
                },
                False,
            )
        ]
    )
    user._saasr_stream.poll = lambda: next(items)
    assert user._next_turn_taking_action(state).action == "keep_talking"
    assert state.output_streaming_queue == [queued]


def test_first_audio_gate_pauses_only_while_waiting():
    """Scenario time is resumed before the caller handles later chunks."""
    from tau2.user.user_simulator_streaming import VoiceStreamingUserSimulator

    class Runtime:
        def __init__(self):
            self.events = []

        def pause(self):
            self.events.append("pause")

        def resume(self):
            self.events.append("resume")

    class Stream:
        def wait_first(self):
            runtime.events.append("wait")
            return {"text": "first"}

    runtime = Runtime()
    user = object.__new__(VoiceStreamingUserSimulator)
    user._saasr_scenario_runtime = runtime

    result = user._wait_for_saasr_first_audio(Stream())

    assert result["text"] == "first"
    assert runtime.events == ["pause", "wait", "resume"]
