"""Export normalization preserves duration, native-rate samples and channel order."""

import numpy as np
import pytest

from realbench.data_model.audio import AudioData, AudioEncoding, AudioFormat
from realbench.voice.synthesis.conversation_builder import (
    _merge_recording_channel,
    combine_recording_tracks,
)
from realbench.voice.utils.audio_preprocessing import merge_audio_datas


def pcm(values, rate):
    return AudioData(
        data=np.asarray(values, dtype="<i2").tobytes(),
        format=AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=rate),
    )


@pytest.mark.parametrize(
    "user_rate,agent_rate",
    [(16000, 24000), (8000, 24000), (24000, 16000), (16000, 16000)],
)
def test_track_normalization_preserves_onsets_and_native_samples(user_rate, agent_rate):
    user_values = np.zeros(user_rate, dtype="<i2")
    user_values[user_rate // 4 : user_rate // 2] = 4000
    agent_values = np.zeros(agent_rate, dtype="<i2")
    agent_values[agent_rate // 2 : 3 * agent_rate // 4] = -3000
    user, agent = pcm(user_values, user_rate), pcm(agent_values, agent_rate)
    original = user.data, agent.data
    result = combine_recording_tracks(user, agent)
    rate = max(user_rate, agent_rate)
    samples = np.frombuffer(result.data, dtype="<i2").reshape(-1, 2)
    assert result.format == AudioFormat(
        encoding=AudioEncoding.PCM_S16LE, sample_rate=rate, channels=2
    )
    assert samples.shape == (rate, 2)
    # Audible material stays in the same quarter-second windows after resampling.
    # A resampling filter may spread an edge by a few samples (< 0.2 ms).
    assert abs(np.argmax(np.abs(samples[:, 0]) > 1000) - rate // 4) <= 3
    assert abs(np.argmax(np.abs(samples[:, 1]) > 1000) - rate // 2) <= 3
    if user_rate == rate:
        assert samples[:, 0].tobytes() == original[0]
    if agent_rate == rate:
        assert samples[:, 1].tobytes() == original[1]
    assert (user.data, agent.data) == original


def test_padding_uses_time_after_resampling():
    result = combine_recording_tracks(
        pcm([100] * 16000, 16000), pcm([200] * 12000, 24000)
    )
    samples = np.frombuffer(result.data, dtype="<i2").reshape(-1, 2)
    assert result.duration == 1
    assert np.all(samples[:12000, 1] == 200)
    assert np.all(samples[12000:, 1] == 0)
    assert np.all(samples[100:-100, 0] > 90)


def test_one_track_changing_format_keeps_all_durations():
    silence = AudioData(
        data=b"\xff" * 1600,
        format=AudioFormat(encoding=AudioEncoding.ULAW, sample_rate=8000),
    )
    chunks = [silence, pcm([500] * 4800, 24000), pcm([-500] * 4800, 24000)]
    result = _merge_recording_channel(chunks, 24000)
    samples = np.frombuffer(result.data, dtype="<i2")
    assert result.duration == pytest.approx(0.6)
    assert np.all(samples[:4800] == 0)
    assert np.all(samples[4800:9600] == 500)
    assert np.all(samples[9600:] == -500)


def test_join_keeps_chunks_and_existing_gap_behavior():
    chunks = [pcm([1, 2], 16000), pcm([3, 4], 16000), pcm([5], 16000)]
    assert merge_audio_datas(chunks, silence_duration_ms=None).data == b"".join(
        x.data for x in chunks
    )
    result = merge_audio_datas(chunks, silence_duration_ms=1)
    assert (
        result.data
        == chunks[0].data
        + b"\x00\x00" * 16
        + chunks[1].data
        + b"\x00\x00" * 16
        + chunks[2].data
    )
