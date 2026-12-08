"""Real file locks coordinate synthesis across threads and worker processes."""

import multiprocessing
import os
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from tenacity import stop_after_attempt, wait_none

from realbench.data_model.audio import AudioData, AudioEncoding, AudioFormat
from realbench.data_model.user_simulation import UserSimulationConfig
from realbench.data_model.voice import ElevenLabsTTSConfig, MiMoTTSConfig, QwenTTSConfig
from realbench.utils.errors import ProviderRequestError
from realbench.voice.synthesis.concurrency import (
    _pool_directory,
    _try_acquire,
    tts_request_slot,
)
from realbench.voice.synthesis.synthesize import synthesize_voice


def config(directory, maximum=2):
    return MiMoTTSConfig(concurrency_dir=str(directory), max_concurrency=maximum)


def audio():
    return AudioData(
        data=b"\0\0" * 160,
        format=AudioFormat(
            encoding=AudioEncoding.PCM_S16LE,
            sample_rate=16000,
        ),
    )


def _worker_synthesis(directory, active, peak, lock, barrier, maximum):
    def fake_synthesize(text, settings):
        with lock:
            active.value += 1
            peak.value = max(peak.value, active.value)
        try:
            time.sleep(0.2)
            return audio()
        finally:
            with lock:
                active.value -= 1

    barrier.wait(timeout=30)
    with patch("realbench.voice.mimo.synthesize_mimo", side_effect=fake_synthesize):
        synthesize_voice("The exact caller text.", "mimo", config(directory, maximum))


def _crashing_worker(directory, acquired):
    with tts_request_slot("mimo", config(directory, 1)):
        acquired.set()
        os._exit(17)


@pytest.mark.parametrize("maximum", [2, 3])
def test_four_independent_workers_share_actual_synthesis_slots(tmp_path, maximum):
    context = multiprocessing.get_context("spawn")
    active, peak = context.Value("i", 0), context.Value("i", 0)
    lock, barrier = context.Lock(), context.Barrier(4)
    workers = [
        context.Process(
            target=_worker_synthesis,
            args=(str(tmp_path), active, peak, lock, barrier, maximum),
        )
        for _ in range(4)
    ]
    for worker in workers:
        worker.start()
    try:
        for worker in workers:
            worker.join(timeout=40)
        assert [worker.exitcode for worker in workers] == [0] * 4
        assert peak.value == maximum and active.value == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
            worker.join(timeout=5)


def test_abrupt_worker_exit_releases_its_slot_without_cleanup(tmp_path):
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    worker = context.Process(target=_crashing_worker, args=(str(tmp_path), acquired))
    worker.start()
    try:
        assert acquired.wait(timeout=30)
        worker.join(timeout=10)
        assert worker.exitcode == 17
        directory = _pool_directory("mimo", config(tmp_path, 1))
        handle = _try_acquire(directory, 1)
        assert handle is not None
        handle.close()
    finally:
        if worker.is_alive():
            worker.terminate()
        worker.join(timeout=5)


def test_threads_share_slots_and_exception_releases_them(tmp_path):
    active = peak = 0
    import threading

    lock = threading.Lock()
    barrier = threading.Barrier(5)

    def request(index):
        nonlocal active, peak
        barrier.wait(timeout=5)
        with tts_request_slot("mimo", config(tmp_path, 2)):
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.08)
                if index == 1:
                    raise ValueError("Synthetic failure")
            finally:
                with lock:
                    active -= 1

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(request, i) for i in range(5)]
        failures = []
        for future in futures:
            try:
                future.result(timeout=5)
            except ValueError:
                failures.append(True)
    assert peak == 2 and active == 0 and len(failures) == 1
    with tts_request_slot("mimo", config(tmp_path, 1)):
        pass


def test_retry_backoff_holds_no_slot_and_keeps_text_unchanged(tmp_path, monkeypatch):
    settings = config(tmp_path, 1)
    calls, backoffs = [], []

    def fake(text, cfg):
        calls.append(text)
        if len(calls) == 1:
            raise ProviderRequestError(
                "Temporary timeout",
                provider="MiMo",
                operation="tts_synthesis",
                category="timeout",
            )
        return audio()

    def before_sleep(state):
        handle = _try_acquire(_pool_directory("mimo", settings), 1)
        assert handle is not None, "Retry backoff must release the shared slot"
        handle.close()
        backoffs.append(state.attempt_number)

    monkeypatch.setattr("realbench.voice.mimo.synthesize_mimo", fake)
    synthesize = synthesize_voice.retry_with(
        stop=stop_after_attempt(2), wait=wait_none(), before_sleep=before_sleep
    )
    result = synthesize("Keep this text exactly.", "mimo", settings)
    assert result.format.is_pcm16
    assert calls == ["Keep this text exactly."] * 2 and backoffs == [1]


def test_zero_disables_file_operations(tmp_path):
    directory = tmp_path / "not-created"
    with tts_request_slot("mimo", config(directory, 0)):
        assert not directory.exists()
    assert not directory.exists()


def test_pool_identity_is_shared_across_keys_voices_and_trailing_slashes(tmp_path):
    first = QwenTTSConfig(
        concurrency_dir=str(tmp_path),
        base_url="https://example.invalid/api/",
        api_key_env="FIRST_KEY",
        voice_id="one",
    )
    second = QwenTTSConfig(
        concurrency_dir=str(tmp_path),
        base_url="https://example.invalid/api",
        api_key_env="SECOND_KEY",
        voice_id="two",
    )
    assert _pool_directory("qwen", first) == _pool_directory("qwen", second)
    for changed in [
        second.model_copy(update={"base_url": "https://other.invalid/api"}),
        second.model_copy(update={"model_id": "other-model"}),
    ]:
        assert _pool_directory("qwen", first) != _pool_directory("qwen", changed)
    assert _pool_directory("qwen", first) != _pool_directory("mimo", first)


def test_different_pool_can_run_while_another_is_full(tmp_path):
    settings = config(tmp_path, 1)
    with tts_request_slot("mimo", settings):
        other = _pool_directory("qwen", settings)
        other.mkdir(parents=True)
        handle = _try_acquire(other, 1)
        assert handle is not None
        handle.close()


def test_resize_waits_until_existing_calls_release_without_unlinking_files(tmp_path):
    directory = _pool_directory("mimo", config(tmp_path))
    directory.mkdir(parents=True)
    first, second = _try_acquire(directory, 2), _try_acquire(directory, 2)
    assert first is not None and second is not None
    inode = (directory / "slot-0.lock").stat().st_ino
    try:
        assert _try_acquire(directory, 3) is None
        assert _try_acquire(directory, 1) is None
        first.close()
        assert _try_acquire(directory, 1) is None
    finally:
        first.close()
        second.close()
    handle = _try_acquire(directory, 1)
    assert handle is not None
    assert _try_acquire(directory, 1) is None
    assert (directory / "slot-0.lock").stat().st_ino == inode
    handle.close()


def test_invalid_synthesis_provider_is_rejected_before_admission(tmp_path):
    with pytest.raises(ValueError, match="Unsupported synthesis provider"):
        synthesize_voice("Text.", "unknown", None)


@pytest.mark.parametrize("provider", ["qwen", "mimo"])
@pytest.mark.parametrize("value,expected", [(None, 3), ("0", 0), ("1", 1), ("4", 4)])
def test_shared_api_config_pins_limit_for_worker_serialization(
    tmp_path, provider, value, expected
):
    (tmp_path / "config.env").write_text("OFFLINE_KEY=placeholder\n")
    (tmp_path / "realbench.env").write_text(
        "REALBENCH_USER_MODEL=unused\nREALBENCH_USER_BASE_URL=https://unused.invalid\nREALBENCH_USER_API_KEY=${OFFLINE_KEY}\nREALBENCH_USER_API=chat\n"
        f"REALBENCH_TTS_PROVIDER={provider}\nREALBENCH_TTS_MODEL={provider}-test\nREALBENCH_TTS_BASE_URL=https://tts.invalid\nREALBENCH_TTS_API_KEY=${{OFFLINE_KEY}}\nREALBENCH_TTS_VOICE=test-voice\n"
        + (f"REALBENCH_TTS_MAX_CONCURRENCY={value}\n" if value is not None else "")
        + f"REALBENCH_TTS_CONCURRENCY_DIR={tmp_path / 'locks'}\n"
    )
    caller = UserSimulationConfig(api_config_dir=str(tmp_path))
    assert caller.tts.max_concurrency == expected
    assert caller.tts.concurrency_dir == str(tmp_path / "locks")
    assert (
        UserSimulationConfig.model_validate_json(
            caller.model_dump_json()
        ).tts.max_concurrency
        == expected
    )


@pytest.mark.parametrize("cls", [QwenTTSConfig, MiMoTTSConfig, ElevenLabsTTSConfig])
@pytest.mark.parametrize("value", [-1, True, "two", 1025])
def test_invalid_limits_are_rejected(cls, value):
    with pytest.raises(ValidationError):
        cls(max_concurrency=value)
