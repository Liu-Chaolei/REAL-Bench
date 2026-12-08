"""Process-shared TTS admission on the benchmark's shared filesystem.

Every active call owns a kernel file lock. No PID bookkeeping or stale lease
guessing is necessary: close/crash releases ownership. Lock files must not be
unlinked while workers are running. Workers on different hosts need the same
filesystem with working cross-host flock semantics.
"""

import errno
import hashlib
import json
import random
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from loguru import logger

from realbench.data_model.voice import TTSConcurrencyConfig
from realbench.utils.utils import DATA_DIR

_random = random.SystemRandom()


def _pool_directory(provider, config):
    base = getattr(config, "base_url", "https://api.elevenlabs.io")
    parsed = urlsplit(base)
    # Endpoint credentials and query strings never enter lock metadata/paths.
    endpoint = urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.rsplit("@", 1)[-1].lower(),
            parsed.path.rstrip("/"),
            "",
            "",
        )
    )
    identity = json.dumps([provider, endpoint, config.model_id], separators=(",", ":"))
    key = hashlib.sha256(identity.encode()).hexdigest()
    root = (
        Path(config.concurrency_dir)
        if config.concurrency_dir
        else DATA_DIR / ".tts-concurrency"
    )
    return root.expanduser() / key


def _try_lock(path):
    import fcntl

    handle = path.open("a+b")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if error.errno in {errno.EAGAIN, errno.EACCES}:
            return None
        raise
    return handle


def _try_acquire(directory, maximum):
    """Admit once, changing the pool's configured size only when it is idle."""
    guard = _try_lock(directory / "pool.lock")
    if guard is None:
        return None
    with guard:
        guard.seek(0)
        content = guard.read()
        current = int(content) if content else maximum
        if not 1 <= current <= 1024:
            raise ValueError("Invalid TTS concurrency pool metadata")
        if current != maximum:
            # Another run may have a different setting. Do not open extra slots
            # while its calls are active, nor delete locked files on a resize.
            probes = []
            try:
                for index in range(current):
                    handle = _try_lock(directory / f"slot-{index}.lock")
                    if handle is None:
                        return None
                    probes.append(handle)
            finally:
                for handle in probes:
                    handle.close()
        if not content or current != maximum:
            guard.seek(0)
            guard.truncate()
            guard.write(str(maximum).encode())
            guard.flush()
        for index in range(maximum):
            handle = _try_lock(directory / f"slot-{index}.lock")
            if handle is not None:
                return handle
    return None


@contextmanager
def tts_request_slot(provider: str, config: TTSConcurrencyConfig):
    """Limit one synthesis attempt, releasing before retry backoff or errors.

    Grouping intentionally includes all keys/voices at one provider endpoint
    and model, avoiding an assumption that different API keys have independent
    account quotas. This caps active calls, not requests per second.
    """
    if config.max_concurrency == 0:
        yield
        return
    directory = _pool_directory(provider, config)
    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    while (handle := _try_acquire(directory, config.max_concurrency)) is None:
        time.sleep(_random.uniform(0.04, 0.08))
    with handle:
        waited = time.monotonic() - started
        if waited >= 0.5:
            logger.info(
                "TTS admission waited {:.3f}s (provider={}, limit={})",
                waited,
                provider,
                config.max_concurrency,
            )
        yield
