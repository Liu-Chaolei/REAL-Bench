# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
from __future__ import annotations

import json
import math
import os
import warnings
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from scipy.signal import butter, lfilter

from .audio import stable_seed
from .schemas import (
    Config,
    Dialogue,
    Scene,
    SceneDialogue,
    SpeechConfig,
    Turn,
    Utterance,
)

SPEAKER_LOUDNESS_TARGET_DBFS = -24.0
LOUDNESS_WARNING_GAIN_DB = 15.0
LOUDNESS_ERROR_GAIN_DB = 30.0


def _triplet(value: Any, label: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} must contain three numbers")
    return tuple(float(item) for item in value)  # type: ignore[return-value]


def load_config(path: Path) -> Config:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError("Config must be a mapping")
    audio = raw.get("audio", {})
    speech_raw = raw.get("speech", {})
    speech_backend = str(speech_raw.get("backend", "fixture"))
    if speech_backend not in {"fixture", "moss_tts", "qwen3_tts_base"}:
        raise ValueError(f"Unsupported speech backend: {speech_backend}")

    def optional_path(key: str) -> Path | None:
        value = speech_raw.get(key)
        return (path.parent / str(value)).resolve() if value else None

    references = tuple(
        (path.parent / str(value)).resolve() if value else None
        for value in speech_raw.get("speaker_references", [])
    )
    noise = str(audio.get("noise", "synthetic")).strip().lower()
    if noise not in {"synthetic", "dataset"}:
        raise ValueError(f"audio.noise must be 'synthetic' or 'dataset', got {noise!r}")
    noise_dir_value = audio.get("noise_dir")
    noise_dir = (
        (path.parent / str(noise_dir_value)).resolve() if noise_dir_value else None
    )
    noise_file_value = audio.get("noise_file")
    noise_file = (
        (path.parent / str(noise_file_value)).resolve() if noise_file_value else None
    )
    noise_rms_raw = audio.get("noise_rms")
    noise_rms = float(noise_rms_raw) if noise_rms_raw is not None else None
    tts_device = str(speech_raw.get("tts_device", "cuda:0"))
    if (
        speech_backend == "qwen3_tts_base"
        and os.environ.get("SAASR_SINGLE_GPU_WORKER") == "1"
    ):
        tts_device = "cuda:0"
    speech = SpeechConfig(
        backend=speech_backend,
        moss_repo=optional_path("moss_repo"),
        model_dir=optional_path("model_dir"),
        codec_dir=optional_path("codec_dir"),
        tts_device=tts_device,
        codec_device=str(speech_raw.get("codec_device", "cuda:1")),
        dtype=str(speech_raw.get("dtype", "float16")),
        attn_implementation=str(speech_raw.get("attn_implementation", "sdpa")),
        codec_weight_dtype=str(speech_raw.get("codec_weight_dtype", "bf16")),
        codec_compute_dtype=str(speech_raw.get("codec_compute_dtype", "bf16")),
        max_new_frames=int(speech_raw.get("max_new_frames", 0)),
        speaker_references=references,
    )
    scenes: list[Scene] = []
    for item in raw.get("scenes", []):
        room = item["room"]
        positions = [
            _triplet(point, "speaker position") for point in room["speaker_positions_m"]
        ]
        mainspeaker = item.get("mainspeaker", False)
        if not isinstance(mainspeaker, bool):
            raise TypeError(f"{item['id']}: mainspeaker must be true or false")
        main_dialogue_item = item.get("maindialogue")
        if mainspeaker and not isinstance(main_dialogue_item, dict):
            raise ValueError(
                f"{item['id']}: maindialogue is required in mainspeaker mode"
            )
        if not mainspeaker and main_dialogue_item is not None:
            raise ValueError(f"{item['id']}: maindialogue requires mainspeaker: true")
        if "dialogues" in item and "dialogue" in item:
            raise ValueError(
                f"{item['id']}: use either dialogue or dialogues, not both"
            )
        dialogue_items = item.get("dialogues")
        if dialogue_items is None and "dialogue" in item:
            dialogue_items = [
                {
                    "id": str(item["id"]),
                    "dialogue": item["dialogue"],
                    "start_time_seconds": 0.0,
                    "overlap_ratio": item["overlap_ratio"],
                    "max_simultaneous_speakers": item.get(
                        "max_simultaneous_speakers", 2
                    ),
                }
            ]
        elif dialogue_items is None:
            dialogue_items = []
        if not isinstance(dialogue_items, list):
            raise TypeError(f"{item['id']}: dialogues must be a list")
        if not dialogue_items and not mainspeaker:
            raise ValueError(f"{item['id']}: at least one dialogue is required")
        dialogues = [
            SceneDialogue(
                dialogue_id=str(dialogue_item.get("id", f"dialogue_{index:02d}")),
                dialogue=(path.parent / dialogue_item["dialogue"]).resolve(),
                start_time_seconds=float(dialogue_item.get("start_time_seconds", 0.0)),
                overlap_ratio=float(dialogue_item["overlap_ratio"]),
                max_simultaneous_speakers=int(
                    dialogue_item.get("max_simultaneous_speakers", 2)
                ),
            )
            for index, dialogue_item in enumerate(dialogue_items)
        ]
        main_dialogue = (
            SceneDialogue(
                dialogue_id=str(main_dialogue_item.get("id", "main")),
                dialogue=(path.parent / main_dialogue_item["dialogue"]).resolve(),
                start_time_seconds=float(
                    main_dialogue_item.get("start_time_seconds", 0.0)
                ),
                overlap_ratio=float(main_dialogue_item.get("overlap_ratio", 0.0)),
                max_simultaneous_speakers=int(
                    main_dialogue_item.get("max_simultaneous_speakers", 1)
                ),
            )
            if mainspeaker
            else None
        )
        raw_refs = item.get("speaker_refs")
        speaker_refs = (
            tuple(int(value) for value in raw_refs)
            if isinstance(raw_refs, list)
            else None
        )
        scene = Scene(
            scene_id=str(item["id"]),
            dialogues=dialogues,
            mainspeaker=mainspeaker,
            main_dialogue=main_dialogue,
            speakers=int(item["speakers"]),
            room_dimensions_m=_triplet(room["dimensions_m"], "room dimensions"),
            microphone_position_m=_triplet(
                room["microphone_position_m"], "microphone position"
            ),
            speaker_positions_m=positions,
            rt60_seconds=float(room["rt60_seconds"]),
            snr_db=float(item["snr_db"]) if item.get("snr_db") is not None else None,
            main_start_time_seconds=(
                float(item["main_start_time_seconds"])
                if item.get("main_start_time_seconds") is not None
                else None
            ),
            recording_end_time_seconds=(
                float(item["recording_end_time_seconds"])
                if item.get("recording_end_time_seconds") is not None
                else None
            ),
            speaker_refs=speaker_refs,
        )
        if not 1 <= scene.speakers <= 12:
            raise ValueError(f"{scene.scene_id}: speakers must be between 1 and 12")
        if len(positions) != scene.speakers:
            raise ValueError(
                f"{scene.scene_id}: one room position is required per speaker"
            )
        if scene.speaker_refs is not None and len(scene.speaker_refs) != scene.speakers:
            raise ValueError(
                f"{scene.scene_id}: speaker_refs length must equal speakers "
                f"({len(scene.speaker_refs)} != {scene.speakers})"
            )
        configured_dialogues = dialogues + (
            [main_dialogue] if main_dialogue is not None else []
        )
        if len({dialogue.dialogue_id for dialogue in configured_dialogues}) != len(
            configured_dialogues
        ):
            raise ValueError(f"{scene.scene_id}: dialogue IDs must be unique")
        for dialogue in configured_dialogues:
            if dialogue.start_time_seconds < 0:
                raise ValueError(
                    f"{scene.scene_id}/{dialogue.dialogue_id}: invalid start time"
                )
            if not 0 <= dialogue.overlap_ratio < 0.8:
                raise ValueError(
                    f"{scene.scene_id}/{dialogue.dialogue_id}: invalid overlap ratio"
                )
            if dialogue.max_simultaneous_speakers < 1:
                raise ValueError(
                    f"{scene.scene_id}/{dialogue.dialogue_id}: invalid concurrency limit"
                )
        if main_dialogue is not None:
            if main_dialogue.overlap_ratio != 0:
                raise ValueError(
                    f"{scene.scene_id}: maindialogue overlap ratio must be zero"
                )
            if main_dialogue.max_simultaneous_speakers != 1:
                raise ValueError(
                    f"{scene.scene_id}: maindialogue concurrency limit must be one"
                )
            if (
                scene.main_start_time_seconds is not None
                and scene.main_start_time_seconds < 0
            ):
                raise ValueError(
                    f"{scene.scene_id}: main start time must be nonnegative"
                )
        elif scene.main_start_time_seconds is not None:
            raise ValueError(
                f"{scene.scene_id}: main_start_time_seconds requires maindialogue"
            )
        if (
            scene.recording_end_time_seconds is not None
            and scene.recording_end_time_seconds <= 0
        ):
            raise ValueError(f"{scene.scene_id}: recording end time must be positive")
        if (
            scene.main_start_time_seconds is not None
            and scene.recording_end_time_seconds is not None
            and scene.recording_end_time_seconds <= scene.main_start_time_seconds
        ):
            raise ValueError(
                f"{scene.scene_id}: recording end time must be after main start time"
            )
        scenes.append(scene)
    if not scenes:
        raise ValueError("Config must define at least one scene")
    return Config(
        seed=int(raw.get("seed", 0)),
        sample_rate=int(audio.get("sample_rate", 16_000)),
        peak_dbfs=float(audio.get("peak_dbfs", -1.0)),
        speech=speech,
        scenes=scenes,
        noise=noise,
        noise_dir=noise_dir,
        noise_file=noise_file,
        noise_rms=noise_rms,
    )


def load_dialogue(path: Path, expected_speakers: int) -> Dialogue:
    raw = json.loads(path.read_text(encoding="utf-8"))
    speakers = raw["speakers"]
    utterances = [
        Utterance(
            utterance_id=str(item["utterance_id"]),
            speaker_index=int(item["speaker_index"]),
            text=str(item["text"]),
            overlap_hint=str(item.get("overlap_hint", "none")),
        )
        for item in raw["utterances"]
    ]
    indices = {int(item["speaker_index"]) for item in speakers}
    if not indices or not indices.issubset(set(range(expected_speakers))):
        raise ValueError(
            f"{path.name}: speaker indices must be within 0..{expected_speakers - 1}"
        )
    if {item.speaker_index for item in utterances} != indices:
        raise ValueError(f"{path.name}: every speaker must have at least one utterance")
    if any(
        item.overlap_hint not in {"none", "backchannel", "interrupt", "no_overlap"}
        for item in utterances
    ):
        raise ValueError(f"{path.name}: unknown overlap hint")
    return Dialogue(
        scene_id=str(raw["scene_id"]),
        topic=str(raw["topic"]),
        language=str(raw["language"]),
        speakers=speakers,
        utterances=utterances,
    )


def _rir(scene: Scene, speaker_index: int, sample_rate: int, seed: int) -> np.ndarray:
    """Generate a deterministic position-dependent approximate room response."""
    source = np.asarray(scene.speaker_positions_m[speaker_index], dtype=np.float64)
    microphone = np.asarray(scene.microphone_position_m, dtype=np.float64)
    distance = float(np.linalg.norm(source - microphone))
    ref_distance = 0.65
    length = max(1, round(min(1.2, scene.rt60_seconds * 1.15) * sample_rate))
    result = np.zeros(length, dtype=np.float64)
    result[0] = ref_distance / max(ref_distance, distance)

    dimensions = np.asarray(scene.room_dimensions_m, dtype=np.float64)
    reflection_distances: list[float] = []
    for axis in range(3):
        low_image = source.copy()
        low_image[axis] *= -1
        high_image = source.copy()
        high_image[axis] = 2 * dimensions[axis] - high_image[axis]
        reflection_distances.extend(
            [
                float(np.linalg.norm(low_image - microphone)),
                float(np.linalg.norm(high_image - microphone)),
            ]
        )
    for order, reflection_distance in enumerate(sorted(reflection_distances)):
        delay = round(max(0.0, reflection_distance - distance) / 343.0 * sample_rate)
        if 0 < delay < length:
            result[delay] += (
                (0.58 ** (1 + order // 3))
                * ref_distance
                / max(ref_distance, reflection_distance)
            )

    rng = np.random.default_rng(
        stable_seed(f"rir:{scene.scene_id}:{speaker_index}", seed)
    )
    start = min(length, round(0.025 * sample_rate))
    tail_time = np.arange(length - start, dtype=np.float64) / sample_rate
    decay = 10 ** (-3.0 * tail_time / scene.rt60_seconds)
    result[start:] += rng.normal(0.0, 0.014, length - start) * decay
    # result /= max(float(np.sqrt(np.sum(result**2))), 1e-8)
    return result.astype(np.float32)


def _background_noise(samples: int, sample_rate: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.normal(0.0, 1.0, samples)
    b, a = butter(2, 900 / (sample_rate / 2), btype="low")
    ventilation = lfilter(b, a, white)
    time = np.arange(samples) / sample_rate
    hum = np.sin(2 * np.pi * 60 * time) + 0.35 * np.sin(2 * np.pi * 120 * time)
    return (ventilation + 0.12 * hum).astype(np.float32)


def _active_speech_rms_dbfs(
    audio: np.ndarray,
    sample_rate: int,
    *,
    frame_seconds: float = 0.025,
    hop_seconds: float = 0.010,
    gate_below_peak_db: float = 40.0,
) -> float:
    """Measure RMS over samples covered by active energy-gated frames."""
    waveform = np.asarray(audio, dtype=np.float64).reshape(-1)
    if waveform.size == 0:
        raise ValueError("cannot measure loudness of an empty TTS waveform")
    frame_size = max(1, round(frame_seconds * sample_rate))
    hop_size = max(1, round(hop_seconds * sample_rate))
    starts = list(range(0, max(1, waveform.size - frame_size + 1), hop_size))
    final_start = max(0, waveform.size - frame_size)
    if not starts or starts[-1] != final_start:
        starts.append(final_start)

    frame_rms = np.asarray(
        [
            float(
                np.sqrt(
                    np.mean(
                        np.square(
                            waveform[start : min(waveform.size, start + frame_size)],
                            dtype=np.float64,
                        )
                    )
                )
            )
            for start in starts
        ]
    )
    peak_frame_rms = float(np.max(frame_rms))
    if peak_frame_rms <= 1e-7:
        raise ValueError("TTS waveform has no measurable active speech")
    threshold = peak_frame_rms * 10 ** (-gate_below_peak_db / 20)
    active_samples = np.zeros(waveform.size, dtype=bool)
    for start, frame_level in zip(starts, frame_rms, strict=True):
        if frame_level >= threshold:
            active_samples[start : min(waveform.size, start + frame_size)] = True
    if not np.any(active_samples):
        raise ValueError("TTS waveform has no active speech frames")
    active_rms = float(
        np.sqrt(np.mean(np.square(waveform[active_samples], dtype=np.float64)))
    )
    return 20.0 * math.log10(max(active_rms, 1e-12))


def _normalize_speaker_loudness(
    turns: list[Turn],
    utterance_audio: list[np.ndarray],
    sample_rate: int,
    target_dbfs: float = SPEAKER_LOUDNESS_TARGET_DBFS,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Apply one median-derived gain to every utterance from the same speaker."""
    measurements: dict[int, list[tuple[int, float]]] = {}
    for index, (turn, audio) in enumerate(zip(turns, utterance_audio, strict=True)):
        level_dbfs = _active_speech_rms_dbfs(audio, sample_rate)
        measurements.setdefault(turn.speaker_index, []).append((index, level_dbfs))

    normalized = list(utterance_audio)
    speaker_rows: list[dict[str, Any]] = []
    for speaker_index in sorted(measurements):
        utterance_levels = measurements[speaker_index]
        median_dbfs = float(np.median([level for _, level in utterance_levels]))
        gain_db = target_dbfs - median_dbfs
        if abs(gain_db) >= LOUDNESS_ERROR_GAIN_DB:
            raise ValueError(
                f"speaker {speaker_index} requires abnormal loudness gain "
                f"{gain_db:.3f} dB"
            )
        if abs(gain_db) >= LOUDNESS_WARNING_GAIN_DB:
            warnings.warn(
                f"speaker {speaker_index} requires large loudness gain {gain_db:.3f} dB",
                RuntimeWarning,
                stacklevel=2,
            )
        gain = 10 ** (gain_db / 20)
        for utterance_index, _ in utterance_levels:
            normalized[utterance_index] = (
                np.asarray(utterance_audio[utterance_index], dtype=np.float32) * gain
            ).astype(np.float32)
        speaker_rows.append(
            {
                "speaker_index": speaker_index,
                "utterance_active_rms_dbfs": [
                    round(level, 4) for _, level in utterance_levels
                ],
                "median_dbfs": round(median_dbfs, 4),
                "gain_db": round(gain_db, 4),
            }
        )
        print(
            f"[LOUDNESS] speaker={speaker_index} median={median_dbfs:.3f} dBFS "
            f"gain={gain_db:+.3f} dB target={target_dbfs:.3f} dBFS"
        )
    return normalized, {
        "enabled": True,
        "target_dbfs": target_dbfs,
        "frame_seconds": 0.025,
        "hop_seconds": 0.010,
        "gate_below_peak_db": 40.0,
        "speakers": speaker_rows,
    }


def _speech_config_for_used_references(config: Config) -> SpeechConfig:
    """Keep global reference indices stable while omitting unused source files."""
    required: set[int] = set()
    for scene in config.scenes:
        if scene.speaker_refs is not None:
            required.update(scene.speaker_refs)
        else:
            required.update(range(scene.speakers))

    references = config.speech.speaker_references
    for index in sorted(required):
        if index >= len(references) or references[index] is None:
            raise ValueError(f"required speaker reference {index} is not configured")
    filtered = tuple(
        reference if index in required else None
        for index, reference in enumerate(references)
    )
    return replace(config.speech, speaker_references=filtered)
