# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve

EPSILON = 1e-12


def stable_seed(value: str, base_seed: int) -> int:
    digest = hashlib.sha256(f"{base_seed}:{value}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64)) + EPSILON))


def peak_dbfs(audio: np.ndarray) -> float:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    return 20.0 * math.log10(max(peak, EPSILON))


def write_audio(
    path: Path, audio: np.ndarray, sample_rate: int, *, pcm16: bool = True
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".partial{path.suffix}")
    sf.write(
        temporary,
        np.asarray(audio, dtype=np.float32),
        sample_rate,
        subtype="PCM_16" if pcm16 else "FLOAT",
    )
    temporary.replace(path)


def convolve_same_start(audio: np.ndarray, impulse_response: np.ndarray) -> np.ndarray:
    return fftconvolve(audio, impulse_response, mode="full").astype(np.float32)


def interval_overlap_ratio(intervals: list[tuple[float, float]]) -> float:
    events: list[tuple[float, int]] = []
    for start, end in intervals:
        if end > start:
            events.extend(((start, 1), (end, -1)))
    events.sort(key=lambda item: (item[0], item[1]))
    active = 0
    previous: float | None = None
    union = overlap = 0.0
    for time, delta in events:
        if previous is not None and time > previous:
            width = time - previous
            union += width if active >= 1 else 0.0
            overlap += width if active >= 2 else 0.0
        active += delta
        previous = time
    return overlap / union if union else 0.0
