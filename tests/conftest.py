import sys
from pathlib import Path

import pytest

# Add test directories to path for fixture imports
tests_dir = Path(__file__).parent
sys.path.insert(0, str(tests_dir / "test_streaming"))


def pytest_addoption(parser):
    parser.addoption(
        "--run-live-api",
        action="store_true",
        default=False,
        help="Run live_api tests; requires provider credentials and may incur costs",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-live-api"):
        return
    skip = pytest.mark.skip(reason="Live model calls require --run-live-api")
    for item in items:
        if item.get_closest_marker("live_api") is not None:
            item.add_marker(skip)


@pytest.fixture
def saasr_session():
    """Exercise the real caller with deterministic local PCM and scene mixing."""
    from threading import Event

    from realbench.voice.saasr import SaasrSession

    class TestSession:
        def __init__(self):
            self.cancelled = Event()

        def synthesize(self, text):
            return b"\x01\x00" * 3200, {
                "utterance": 0,
                "speech_samples": 3200,
                "transport_gain": 1.0,
            }

        synthesize_stream = SaasrSession.synthesize_stream

        def commit(self, message):
            return 0

        def mix_tick(self, chunk, count, *, interaction_insert=None):
            audio = chunk.get_audio_bytes() if chunk is not None else b""
            return audio[: count * 2].ljust(count * 2, b"\0"), 0

        def close(self):
            self.cancelled.set()

    return TestSession()
