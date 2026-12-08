"""Stage controls preserve the audio timeline without hiding lost speech."""

import wave

import pytest

from realbench.data_model.audio import AudioEncoding, AudioFormat, audio_bytes_to_string
from realbench.data_model.message import AssistantMessage, Tick, UserMessage
from realbench.voice.synthesis.conversation_builder import get_audio_datas_from_ticks


def make_ticks(control, user_format, agent_format=None):
    agent_format = agent_format or AudioFormat(
        encoding=AudioEncoding.PCM_S16LE, sample_rate=24000
    )
    agent_pcm = b"\x00" * (
        round(0.2 * agent_format.sample_rate) * agent_format.bytes_per_sample
    )
    user_pcm = b"\x01" * (
        round(0.2 * user_format.sample_rate) * user_format.bytes_per_sample
    )
    ticks = []
    for index in range(3):
        user = (
            control
            if index == 1
            else UserMessage(
                role="user",
                contains_speech=True,
                is_audio=True,
                audio_content=audio_bytes_to_string(user_pcm),
                audio_format=user_format,
            )
        )
        ticks.append(
            Tick(
                tick_id=index,
                timestamp="now",
                tick_duration_seconds=0.2,
                user_chunk=user,
                agent_chunk=AssistantMessage(
                    role="assistant",
                    is_audio=True,
                    contains_speech=False,
                    audio_content=audio_bytes_to_string(agent_pcm),
                    audio_format=agent_format,
                ),
            )
        )
    return ticks


@pytest.mark.parametrize("tagged", [False, True])
@pytest.mark.parametrize(
    "encoding,rate,channels,silent_byte",
    [
        (AudioEncoding.PCM_S16LE, 16000, 1, b"\x00"),
        (AudioEncoding.PCM_S16LE, 16000, 2, b"\x00"),
        (AudioEncoding.ULAW, 8000, 1, b"\x7f"),
        (AudioEncoding.ALAW, 8000, 1, b"\xd5"),
    ],
)
def test_intermediate_control_adds_one_tick_in_caller_format(
    tagged,
    encoding,
    rate,
    channels,
    silent_byte,
):
    control = UserMessage(
        role="user",
        content=None,
        contains_speech=False,
        raw_data={"user_event_kind": "control"} if tagged else None,
    )
    caller_format = AudioFormat(encoding=encoding, sample_rate=rate, channels=channels)
    ticks = make_ticks(control, caller_format)
    audio = get_audio_datas_from_ticks(ticks)
    assert len(audio["user"]) == len(audio["assistant"]) == 3
    silence = audio["user"][1]
    assert silence.format == caller_format
    assert len(silence.data) == round(0.2 * rate) * caller_format.bytes_per_sample
    assert silence.data == silent_byte * len(silence.data)
    assert ticks[1].user_chunk is control and control.audio_content is None


@pytest.mark.parametrize("claimed_audio", [False, True])
def test_missing_middle_speech_remains_an_error(claimed_audio):
    missing = UserMessage(
        role="user",
        content="Real speech is missing",
        contains_speech=True,
        is_audio=claimed_audio,
    )
    caller_format = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)
    with pytest.raises(ValueError, match="Tick 1 has no user audio content"):
        get_audio_datas_from_ticks(make_ticks(missing, caller_format))


def test_control_tick_does_not_shorten_exported_recording(tmp_path):
    from realbench.data_model.simulation import (
        CommunicationMode,
        SimulationRun,
        TerminationReason,
    )
    from realbench.voice.synthesis.conversation_builder import generate_simulation_audio

    caller_format = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)
    ticks = make_ticks(UserMessage(role="user", contains_speech=False), caller_format)
    simulation = SimulationRun(
        id="control-audio",
        task_id="0032_fwfr1ffsqyuq7vxq3jrwyh94ijhbh8wt",
        start_time="2026-12-06T00:00:00",
        end_time="2026-12-06T00:00:01",
        duration=0.6,
        mode=CommunicationMode.FULL_DUPLEX,
        ticks=ticks,
        termination_reason=TerminationReason.USER_STOP,
    )
    generate_simulation_audio(simulation, tmp_path)
    files = list(tmp_path.glob("*.wav"))
    assert (tmp_path / "both.wav") in files
    for path in files:
        with wave.open(str(path)) as reader:
            assert reader.getframerate() == 24000
            assert reader.getnchannels() == 2
            assert reader.getnframes() / reader.getframerate() == pytest.approx(0.6)
