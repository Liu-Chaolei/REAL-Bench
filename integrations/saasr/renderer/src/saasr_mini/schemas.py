# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Utterance:
    utterance_id: str
    speaker_index: int
    text: str
    overlap_hint: str = "none"


@dataclass(frozen=True)
class Dialogue:
    scene_id: str
    topic: str
    language: str
    speakers: list[dict[str, Any]]
    utterances: list[Utterance]


@dataclass(frozen=True)
class Turn:
    dialogue_id: str
    utterance_id: str
    speaker_index: int
    text: str
    start: float
    end: float
    start_sample: int
    end_sample: int


@dataclass(frozen=True)
class SceneDialogue:
    dialogue_id: str
    dialogue: Path
    start_time_seconds: float
    overlap_ratio: float
    max_simultaneous_speakers: int


@dataclass(frozen=True)
class Scene:
    scene_id: str
    dialogues: list[SceneDialogue]
    mainspeaker: bool
    main_dialogue: SceneDialogue | None
    speakers: int
    room_dimensions_m: tuple[float, float, float]
    microphone_position_m: tuple[float, float, float]
    speaker_positions_m: list[tuple[float, float, float]]
    rt60_seconds: float
    snr_db: float | None
    main_start_time_seconds: float | None = None
    recording_end_time_seconds: float | None = None
    speaker_refs: tuple[int, ...] | None = None


@dataclass(frozen=True)
class SpeechConfig:
    backend: str = "fixture"
    moss_repo: Path | None = None
    model_dir: Path | None = None
    codec_dir: Path | None = None
    tts_device: str = "cuda:0"
    codec_device: str = "cuda:1"
    dtype: str = "float16"
    attn_implementation: str = "sdpa"
    codec_weight_dtype: str = "bf16"
    codec_compute_dtype: str = "bf16"
    max_new_frames: int = 0
    speaker_references: tuple[Path | None, ...] = ()


@dataclass(frozen=True)
class Config:
    seed: int
    sample_rate: int
    peak_dbfs: float
    speech: SpeechConfig
    scenes: list[Scene]
    noise: str = "synthetic"
    noise_dir: Path | None = None
    noise_file: Path | None = None
    noise_rms: float | None = None
