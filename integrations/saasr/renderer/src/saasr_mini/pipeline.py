# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
from __future__ import annotations

import json
import math
import os
import warnings
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import yaml
from scipy.signal import butter, lfilter

from .audio import (
    convolve_same_start,
    interval_overlap_ratio,
    peak_dbfs,
    rms,
    stable_seed,
    write_audio,
)
from .scheduling import max_concurrency, schedule
from .schemas import (
    Config,
    Dialogue,
    Scene,
    SceneDialogue,
    SpeechConfig,
    Turn,
    Utterance,
)
from .speech import MossTTSBackend, Qwen3TTSBackend, SpeechBackend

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


def _fixture_duration(text: str) -> float:
    words = max(1, len(text.split()))
    punctuation = sum(text.count(mark) for mark in ",.;?!")
    return min(4.8, 0.28 + words * 0.255 + punctuation * 0.045)


def _fixture_speech(
    text: str, speaker_index: int, sample_rate: int, seed: int
) -> np.ndarray:
    """Create non-linguistic, speech-shaped test audio; this is deliberately not a TTS model."""
    duration = _fixture_duration(text)
    count = round(duration * sample_rate)
    time = np.arange(count, dtype=np.float64) / sample_rate
    rng = np.random.default_rng(stable_seed(f"fixture:{speaker_index}:{text}", seed))

    base_f0 = 92.0 + (speaker_index * 29 % 105)
    drift = 1.0 + 0.035 * np.sin(2 * np.pi * (1.7 + speaker_index * 0.03) * time)
    phase = 2 * np.pi * np.cumsum(base_f0 * drift) / sample_rate
    voiced = sum(
        (1.0 / harmonic) * np.sin(harmonic * phase) for harmonic in range(1, 9)
    )

    syllables = max(2, round(duration * (3.1 + speaker_index % 3 * 0.2)))
    envelope = np.zeros(count, dtype=np.float64)
    centers = np.linspace(0.12, max(0.13, duration - 0.12), syllables)
    centers += rng.uniform(-0.045, 0.045, size=syllables)
    for center in centers:
        width = rng.uniform(0.065, 0.13)
        envelope += np.exp(-0.5 * ((time - center) / width) ** 2)
    envelope = np.clip(envelope, 0.0, 1.0)

    noise = rng.normal(0.0, 1.0, count)
    b, a = butter(2, [250 / (sample_rate / 2), 3600 / (sample_rate / 2)], btype="band")
    breath = lfilter(b, a, noise)
    audio = envelope * (0.12 * voiced + 0.015 * breath)
    fade = min(round(0.02 * sample_rate), count // 2)
    audio[:fade] *= np.linspace(0.0, 1.0, fade)
    audio[-fade:] *= np.linspace(1.0, 0.0, fade)
    audio *= (10 ** (-24 / 20)) / max(rms(audio), 1e-8)
    return audio.astype(np.float32)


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


def _dataset_noise(
    samples: int,
    sample_rate: int,
    seed: int,
    noise_dir: Path | None,
    noise_file: Path | None = None,
    noise_rms: float | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Return a random continuous segment from a selected or random dataset file.

    When noise_rms is provided, the selected segment is first scaled so its RMS
    matches that target (making quiet dataset files audible), before the caller
    applies the final SNR-based scaling.
    """
    from scipy.signal import resample_poly

    rng = np.random.default_rng(seed)
    if noise_dir is None or not noise_dir.is_dir():
        raise ValueError(
            "noise=dataset requires a valid audio.noise_dir containing wav files"
        )

    if noise_file is not None:
        if not noise_file.is_file():
            raise ValueError(
                f"Configured audio.noise_file does not exist: {noise_file}"
            )
        choice = noise_file
    else:
        candidates = sorted(
            item
            for item in noise_dir.rglob("*")
            if item.is_file() and item.suffix.lower() in {".wav", ".flac", ".ogg"}
        )
        if not candidates:
            raise ValueError(f"No audio files found under noise_dir: {noise_dir}")
        choice = candidates[rng.integers(0, len(candidates))]
    waveform, source_rate = sf.read(choice, dtype="float32", always_2d=False)
    waveform = np.asarray(waveform, dtype=np.float32)
    if waveform.ndim == 2:
        waveform = waveform.mean(axis=1)

    if source_rate != sample_rate:
        divisor = math.gcd(int(source_rate), sample_rate)
        waveform = resample_poly(
            waveform, sample_rate // divisor, source_rate // divisor
        ).astype(np.float32)

    if noise_rms is not None:
        current_rms = rms(waveform)
        if current_rms > 1e-8:
            waveform = waveform * (noise_rms / current_rms)

    start_sample = 0
    if waveform.size > samples:
        start = int(rng.integers(0, waveform.size - samples + 1))
        waveform = waveform[start : start + samples].copy()
        start_sample = start
    elif waveform.size == samples:
        waveform = waveform.copy()

    # File is shorter than needed: pad on the right with zeros so it stays a clean,
    # deterministic-length continuous segment (avoids looping a very short sample).
    elif waveform.size < samples:
        padded = np.zeros(samples, dtype=np.float32)
        padded[: waveform.size] = waveform
        waveform = padded

    try:
        relative_choice = choice.relative_to(noise_dir).as_posix()
    except ValueError:
        relative_choice = choice.name
    info = {
        "file": relative_choice,
        "absolute_path": str(choice),
        "start_sample": start_sample,
        "duration_samples": waveform.size,
    }
    return waveform, info


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _load_main_target(path: Path, sample_rate: int) -> np.ndarray:
    """Load a previously synthesized mainspeaker TTS waveform as float32 mono."""
    import math as _math

    from scipy.signal import resample_poly

    audio, source_rate = sf.read(path, dtype="float32", always_2d=False)
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    if source_rate != sample_rate:
        divisor = _math.gcd(int(source_rate), sample_rate)
        audio = resample_poly(audio, sample_rate // divisor, source_rate // divisor)
    return np.asarray(audio, dtype=np.float32)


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


def _render_scene(
    config: Config,
    scene: Scene,
    output_dir: Path,
    speech_backend: SpeechBackend | None,
    main_target_tts: Path | None = None,
) -> dict[str, Any]:
    scene_dialogues = scene.dialogues + (
        [scene.main_dialogue] if scene.main_dialogue is not None else []
    )
    loaded_dialogues = [
        (dialogue_config, load_dialogue(dialogue_config.dialogue, scene.speakers))
        for dialogue_config in scene_dialogues
    ]
    if scene.main_dialogue is not None:
        main_dialogue = loaded_dialogues[-1][1]
        if len(main_dialogue.speakers) != 1:
            raise ValueError(
                f"{scene.scene_id}: maindialogue must contain exactly one speaker"
            )
        main_speaker_index = int(main_dialogue.speakers[0]["speaker_index"])
        if scene.speaker_positions_m[main_speaker_index] != scene.microphone_position_m:
            raise ValueError(
                f"{scene.scene_id}: maindialogue speaker position must match microphone position"
            )
    utterance_audio: list[np.ndarray] = []
    turns: list[Turn] = []
    dialogue_rows: list[dict[str, Any]] = []
    for dialogue_config, dialogue in loaded_dialogues:
        if dialogue.scene_id != scene.scene_id:
            raise ValueError(
                f"Scene ID mismatch: {scene.scene_id} != {dialogue.scene_id}"
            )
        dialogue_audio = []
        is_main = dialogue_config == scene.main_dialogue
        main_target_audio = None
        if is_main and main_target_tts is not None and main_target_tts.is_file():
            main_target_audio = _load_main_target(main_target_tts, config.sample_rate)
            print(
                f"[REUSE] loaded main target TTS from {main_target_tts} "
                f"duration={main_target_audio.size / config.sample_rate:.3f}s"
            )
        for item in dialogue.utterances:
            if is_main and main_target_audio is not None:
                audio = main_target_audio
            elif speech_backend is None:
                audio = _fixture_speech(
                    item.text, item.speaker_index, config.sample_rate, config.seed
                )
            else:
                speech_ref_index = item.speaker_index
                if scene.speaker_refs is not None:
                    speech_ref_index = scene.speaker_refs[item.speaker_index]
                audio = speech_backend.synthesize(
                    item.text,
                    speech_ref_index,
                    dialogue.language,
                    config.sample_rate,
                    stable_seed(
                        f"tts:{scene.scene_id}:{dialogue_config.dialogue_id}:{item.utterance_id}",
                        config.seed,
                    ),
                )
            dialogue_audio.append(audio)
            if dialogue_config.dialogue_id == "main" and (main_target_audio is None):
                debug_path = output_dir / "main_tts_debug.wav"
                write_audio(
                    debug_path,
                    audio,
                    config.sample_rate,
                    pcm16=False,
                )
                print(f"[DEBUG] saved raw main TTS to {debug_path}")
            print(
                f"[TTS] dialogue={dialogue_config.dialogue_id} "
                f"utt={item.utterance_id} "
                f"speaker={item.speaker_index} "
                f"duration={audio.size / config.sample_rate:.3f}s "
                f"samples={audio.size}"
            )
        local_turns, achieved_overlap = schedule(
            dialogue.utterances,
            [audio.size / config.sample_rate for audio in dialogue_audio],
            config.sample_rate,
            dialogue_config.overlap_ratio,
            dialogue_config.max_simultaneous_speakers,
        )
        dialogue_start_seconds = dialogue_config.start_time_seconds
        if is_main and scene.main_start_time_seconds is not None:
            dialogue_start_seconds = scene.main_start_time_seconds
        dialogue_start_sample = round(dialogue_start_seconds * config.sample_rate)
        local_start_sample = min(turn.start_sample for turn in local_turns)
        for turn in local_turns:
            start_sample = (
                dialogue_start_sample + turn.start_sample - local_start_sample
            )
            end_sample = start_sample + turn.end_sample - turn.start_sample
            print(
                f"[TURN] dialogue={dialogue_config.dialogue_id} "
                f"utt={turn.utterance_id} "
                f"speaker={turn.speaker_index} "
                f"start={start_sample / config.sample_rate:.3f}s "
                f"end={end_sample / config.sample_rate:.3f}s "
                f"duration={(end_sample - start_sample) / config.sample_rate:.3f}s"
            )
            turns.append(
                Turn(
                    dialogue_id=dialogue_config.dialogue_id,
                    utterance_id=turn.utterance_id,
                    speaker_index=turn.speaker_index,
                    text=turn.text,
                    start=start_sample / config.sample_rate,
                    end=end_sample / config.sample_rate,
                    start_sample=start_sample,
                    end_sample=end_sample,
                )
            )
        utterance_audio.extend(dialogue_audio)
        dialogue_rows.append(
            {
                "dialogue_id": dialogue_config.dialogue_id,
                "source": dialogue_config.dialogue.name,
                "start_time_seconds": dialogue_config.start_time_seconds,
                "target_overlap_ratio": dialogue_config.overlap_ratio,
                "overlap_ratio": round(achieved_overlap, 6),
                "max_simultaneous_speakers": dialogue_config.max_simultaneous_speakers,
                "topic": dialogue.topic,
                "language": dialogue.language,
                "is_main_dialogue": dialogue_config == scene.main_dialogue,
            }
        )
    if speech_backend is not None:
        utterance_audio, loudness_normalization = _normalize_speaker_loudness(
            turns, utterance_audio, config.sample_rate
        )
    else:
        loudness_normalization = {
            "enabled": False,
            "target_dbfs": SPEAKER_LOUDNESS_TARGET_DBFS,
            "reason": "non_linguistic_fixture",
            "speakers": [],
        }
    speech_backend_name = (
        "non_linguistic_fixture" if speech_backend is None else speech_backend.name
    )
    turns_and_audio = sorted(
        zip(turns, utterance_audio, strict=True), key=lambda item: item[0].start_sample
    )
    turns = [item[0] for item in turns_and_audio]
    utterance_audio = [item[1] for item in turns_and_audio]

    rirs = [
        _rir(scene, index, config.sample_rate, config.seed)
        for index in range(scene.speakers)
    ]
    last_sample = max(turn.end_sample for turn in turns) + max(
        item.size for item in rirs
    )
    if scene.recording_end_time_seconds is not None:
        last_sample = max(
            last_sample,
            round(scene.recording_end_time_seconds * config.sample_rate),
        )
    dry_stems = np.zeros((scene.speakers, last_sample), dtype=np.float32)
    for turn, audio in zip(turns, utterance_audio, strict=True):
        dry_stems[turn.speaker_index, turn.start_sample : turn.end_sample] += audio

    last_turn = max(turns, key=lambda turn: turn.end_sample)

    print(
        f"[LAST TURN] "
        f"dialogue={last_turn.dialogue_id} "
        f"utt={last_turn.utterance_id} "
        f"speaker={last_turn.speaker_index} "
        f"start={last_turn.start:.3f}s "
        f"end={last_turn.end:.3f}s"
    )

    print(
        f"[BUFFER] "
        f"last_sample={last_sample / config.sample_rate:.3f}s "
        f"rir_tail={max(len(rir) for rir in rirs) / config.sample_rate:.3f}s"
    )

    for index in range(scene.speakers):
        nz = np.flatnonzero(np.abs(dry_stems[index]) > 1e-6)
        if len(nz):
            print(
                f"[DRY] speaker={index} "
                f"start={nz[0] / config.sample_rate:.3f}s "
                f"end={nz[-1] / config.sample_rate:.3f}s "
                f"duration={dry_stems.shape[1] / config.sample_rate:.3f}s"
            )

    wet_stems = np.zeros_like(dry_stems)
    for index, rir in enumerate(rirs):
        wet = convolve_same_start(dry_stems[index], rir)[:last_sample]
        wet_stems[index, : wet.size] = wet
    if scene.recording_end_time_seconds is not None:
        requested_end_sample = round(
            scene.recording_end_time_seconds * config.sample_rate
        )
        # A malformed scene end time must never truncate synthesized speech.
        speech_end_sample = max(turn.end_sample for turn in turns)
        end_sample = max(1, requested_end_sample, speech_end_sample)
        wet_stems = wet_stems[:, :end_sample]
        dry_stems = dry_stems[:, :end_sample]
        last_sample = end_sample
        kept_turns = []
        for turn in turns:
            if turn.start_sample >= end_sample:
                continue
            clamped_end = min(turn.end_sample, end_sample)
            if clamped_end <= turn.start_sample:
                continue
            kept_turns.append(
                replace(
                    turn,
                    end=clamped_end / config.sample_rate,
                    end_sample=clamped_end,
                )
            )
        turns = kept_turns
        if not turns:
            raise ValueError(
                f"{scene.scene_id}: recording end removes every scheduled utterance"
            )
    clean = wet_stems.sum(axis=0)
    active = np.any(np.abs(dry_stems) > 1e-6, axis=0)
    noise = np.zeros(last_sample, dtype=np.float32)
    achieved_snr_db: float | None = None
    noise_source: dict[str, Any] | None = None
    if scene.snr_db is not None:
        noise_seed = stable_seed(f"noise:{scene.scene_id}", config.seed)
        if config.noise == "dataset":
            noise, noise_source = _dataset_noise(
                last_sample,
                config.sample_rate,
                noise_seed,
                config.noise_dir,
                config.noise_file,
                config.noise_rms,
            )
        else:
            noise = _background_noise(
                last_sample,
                config.sample_rate,
                noise_seed,
            )
        desired = rms(clean[active]) / (10 ** (scene.snr_db / 20))
        noise *= desired / max(rms(noise[active]), 1e-8)
        achieved_snr_db = 20 * math.log10(rms(clean[active]) / rms(noise[active]))

    mixture = clean + noise
    print(
        f"[MIXTURE] duration={mixture.size / config.sample_rate:.3f}s "
        f"samples={mixture.size}"
    )
    target_peak = 10 ** (config.peak_dbfs / 20)
    gain = min(1.0, target_peak / max(float(np.max(np.abs(mixture))), 1e-8))
    mixture *= gain
    wet_stems *= gain
    dry_stems *= gain
    noise *= gain

    scene_dir = output_dir / "sessions" / scene.scene_id
    mixture_path = scene_dir / "mixture.wav"
    write_audio(mixture_path, mixture, config.sample_rate)
    for index in range(scene.speakers):
        write_audio(
            scene_dir / "stems" / f"speaker_{index:02d}.wav",
            wet_stems[index],
            config.sample_rate,
        )
        write_audio(
            scene_dir / "dry_stems" / f"speaker_{index:02d}.wav",
            dry_stems[index],
            config.sample_rate,
        )
        write_audio(
            scene_dir / "rirs" / f"speaker_{index:02d}.wav",
            rirs[index],
            config.sample_rate,
            pcm16=False,
        )
    if scene.snr_db is not None:
        write_audio(scene_dir / "stems" / "noise.wav", noise, config.sample_rate)

    turn_rows = [
        {
            **asdict(turn),
            "speaker": f"spk{turn.speaker_index:02d}",
            "start": round(turn.start, 6),
            "end": round(turn.end, 6),
        }
        for turn in turns
    ]
    manifest = {
        "session_id": scene.scene_id,
        "audio_path": _relative(mixture_path, output_dir),
        "sample_rate": config.sample_rate,
        "duration_seconds": round(mixture.size / config.sample_rate, 6),
        "num_speakers": scene.speakers,
        "overlap_ratio": round(
            interval_overlap_ratio([(turn.start, turn.end) for turn in turns]), 6
        ),
        "max_concurrency": max_concurrency(turns),
        "target_snr_db": scene.snr_db,
        "achieved_snr_db": round(achieved_snr_db, 4)
        if achieved_snr_db is not None
        else None,
        "peak_dbfs": round(peak_dbfs(mixture), 4),
        "global_gain_db": round(20 * math.log10(max(gain, 1e-12)), 4),
        "speaker_loudness_normalization": loudness_normalization,
        "dialogues": dialogue_rows,
        "turns": turn_rows,
        "provenance": {
            "dialogues": [dialogue.dialogue.name for dialogue in scene_dialogues],
            "speech_backend": speech_backend_name,
            "noise_backend": (
                "demand_dataset"
                if scene.snr_db is not None and config.noise == "dataset"
                else "synthetic_fixture"
                if scene.snr_db is not None
                else None
            ),
            "noise_source": noise_source,
            "rir_backend": "deterministic_approximation",
            "seed": config.seed,
        },
    }
    if len(dialogue_rows) == 1:
        manifest["topic"] = dialogue_rows[0]["topic"]
        manifest["language"] = dialogue_rows[0]["language"]
    _write_json(scene_dir / "manifest.json", manifest)
    rttm = "".join(
        f"SPEAKER {scene.scene_id} 1 {turn.start:.6f} {turn.end - turn.start:.6f} "
        f"<NA> <NA> spk{turn.speaker_index:02d} <NA> <NA>\n"
        for turn in turns
    )
    (scene_dir / "segments.rttm").write_text(rttm, encoding="utf-8")
    return manifest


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


def simulate(
    config_path: Path,
    output_dir: Path,
    speech_backend: SpeechBackend | None = None,
) -> list[dict[str, Any]]:
    """Run every configured scene and return its manifest.

    A caller running multiple configs may provide an already-loaded speech backend
    so model weights are reused across the batch.
    """
    config_path = config_path.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    config = load_config(config_path)
    if speech_backend is None:
        if config.speech.backend == "moss_tts":
            used_speech_config = _speech_config_for_used_references(config)
            speech_backend = MossTTSBackend(used_speech_config, output_dir)
        elif config.speech.backend == "qwen3_tts_base":
            used_speech_config = _speech_config_for_used_references(config)
            speech_backend = Qwen3TTSBackend(used_speech_config, output_dir)
    main_target_tts = output_dir / "target_tts.wav"
    # A generated target belongs to one main utterance. Reusing it for every
    # scene in a multi-scene config would silently give those scenes wrong audio.
    if len(config.scenes) != 1 or not main_target_tts.is_file():
        main_target_tts = None
    manifests = [
        _render_scene(config, scene, output_dir, speech_backend, main_target_tts)
        for scene in config.scenes
    ]
    _write_json(output_dir / "manifests" / "sessions.json", manifests)
    export_path = output_dir / "exports" / "sa_asr.jsonl"
    export_path.parent.mkdir(parents=True, exist_ok=True)
    with export_path.open("w", encoding="utf-8") as handle:
        for manifest in manifests:
            row = {
                "id": manifest["session_id"],
                "audio": manifest["audio_path"],
                "sample_rate": manifest["sample_rate"],
                "turns": [
                    {
                        "speaker": turn["speaker"],
                        "start": turn["start"],
                        "end": turn["end"],
                        "text": turn["text"],
                    }
                    for turn in manifest["turns"]
                ],
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return manifests
