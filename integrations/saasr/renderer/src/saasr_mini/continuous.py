# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
"""Reusable SAASR scene preparation for a continuously running conversation.

No user text is taken from the scene's main dialogue. A caller supplies that
text for every foreground request. Playback and cancellation belong to the
consumer, not the synthesizer.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from .audio import convolve_same_start, rms, stable_seed, write_audio
from .scene import (
    _background_noise,
    _normalize_speaker_loudness,
    _rir,
    _speech_config_for_used_references,
    load_config,
    load_dialogue,
)
from .scheduling import schedule

VERSION = "saasr-continuous-v1"


def load_scene(path: Path, *, model_dir=None, device=None, main_speaker_only=False):
    """Load one scene with optional caller-only speech."""
    config = load_config(Path(path))
    if len(config.scenes) != 1 or not config.scenes[0].mainspeaker:
        raise ValueError("Continuous synthesis requires exactly one mainspeaker scene")
    scene = config.scenes[0]
    main = load_dialogue(scene.main_dialogue.dialogue, scene.speakers)
    if len(main.utterances) != 1 or main.utterances[0].speaker_index != 0:
        raise ValueError("Continuous scenes require one main utterance at speaker 0")
    if scene.speaker_positions_m[0] != scene.microphone_position_m:
        raise ValueError("Main speaker must be located at the microphone")
    if config.sample_rate != 16000:
        raise ValueError("Continuous scenes currently require 16000 Hz")
    if not math.isfinite(scene.rt60_seconds) or scene.rt60_seconds <= 0:
        raise ValueError("rt60_seconds must be positive and finite")
    if not math.isfinite(config.peak_dbfs) or config.peak_dbfs > 0:
        raise ValueError("peak_dbfs must be finite and at most zero")
    if main_speaker_only:
        scene = replace(
            scene,
            dialogues=[],
            speakers=1,
            speaker_refs=(scene.speaker_refs[0],) if scene.speaker_refs else None,
            speaker_positions_m=scene.speaker_positions_m[:1],
        )
        config = replace(config, scenes=[scene])
    speech = _speech_config_for_used_references(config)
    speech = replace(
        speech,
        model_dir=Path(model_dir).resolve() if model_dir else speech.model_dir,
        tts_device=device or speech.tts_device,
    )
    return replace(config, speech=speech)


def _valid_audio(audio):
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim != 1 or not audio.size or not np.isfinite(audio).all():
        raise ValueError("TTS must return a nonempty finite mono waveform")
    return audio


def prepare_scene(config, backend, output_dir: Path, *, seed: int) -> dict:
    """Render background voices once; return file references and timing evidence."""
    output_dir.mkdir(parents=True, exist_ok=True)
    scene = config.scenes[0]
    rate = config.sample_rate
    turns, waves, dialogues = [], [], []
    for group in scene.dialogues:
        dialogue = load_dialogue(group.dialogue, scene.speakers)
        if dialogue.scene_id != scene.scene_id:
            raise ValueError(f"Scene ID mismatch: {dialogue.scene_id}")
        audio = []
        for line in dialogue.utterances:
            if line.speaker_index == 0:
                raise ValueError("Background dialogue cannot contain the main speaker")
            index = (
                scene.speaker_refs[line.speaker_index]
                if scene.speaker_refs
                else line.speaker_index
            )
            audio.append(
                _valid_audio(
                    backend.synthesize(
                        line.text,
                        index,
                        dialogue.language,
                        rate,
                        stable_seed(
                            f"background:{group.dialogue_id}:{line.utterance_id}", seed
                        ),
                    )
                )
            )
        local, overlap = schedule(
            dialogue.utterances,
            [len(a) / rate for a in audio],
            rate,
            group.overlap_ratio,
            group.max_simultaneous_speakers,
        )
        offset = round(group.start_time_seconds * rate) - min(
            t.start_sample for t in local
        )
        turns.extend(
            replace(
                t,
                dialogue_id=group.dialogue_id,
                start_sample=t.start_sample + offset,
                end_sample=t.end_sample + offset,
                start=(t.start_sample + offset) / rate,
                end=(t.end_sample + offset) / rate,
            )
            for t in local
        )
        waves.extend(audio)
        dialogues.append({"id": group.dialogue_id, "overlap_ratio": overlap})
    rirs = [_rir(scene, index, rate, seed) for index in range(scene.speakers)]
    length = max(
        round((scene.recording_end_time_seconds or 0) * rate),
        max((t.end_sample for t in turns), default=rate) + max(map(len, rirs)),
        rate,
    )
    if turns:
        waves, loudness = _normalize_speaker_loudness(turns, waves, rate)
    else:
        loudness = {"speakers": []}
    mask = np.zeros(length, dtype=bool)
    wet = np.zeros(length, dtype=np.float32)
    for index in range(1, scene.speakers):
        dry = np.zeros(length, dtype=np.float32)
        for turn, audio in zip(turns, waves):
            if turn.speaker_index == index:
                dry[turn.start_sample : turn.end_sample] += audio
                mask[turn.start_sample : turn.end_sample] |= np.abs(audio) > 1e-6
        stem = convolve_same_start(dry, rirs[index])[:length]
        wet += stem
        write_audio(output_dir / f"background_{index:02d}.wav", stem, rate, pcm16=False)
    noise_info = None
    if scene.snr_db is None:
        noise = np.zeros(rate, dtype=np.float32)
    elif config.noise == "dataset":
        noise_path = config.noise_file
        if noise_path is None:
            candidates = sorted(config.noise_dir.rglob("*.wav"))
            if not candidates:
                raise ValueError("No noise files available")
            noise_path = candidates[
                np.random.default_rng(seed).integers(len(candidates))
            ]
        noise, source_rate = sf.read(noise_path, dtype="float32")
        if noise.ndim == 2:
            noise = noise.mean(axis=1)
        if source_rate != rate:
            divisor = math.gcd(source_rate, rate)
            noise = resample_poly(noise, rate // divisor, source_rate // divisor)
        noise = _valid_audio(noise)
        if rms(noise) <= 1e-7:
            raise ValueError("Selected noise file is silent")
        if config.noise_rms is not None:
            noise *= config.noise_rms / rms(noise)
        # A random phase varies scenes without padding short source files with silence.
        offset = int(np.random.default_rng(seed).integers(len(noise)))
        noise = np.roll(noise, -offset)
        noise_info = {"file": str(noise_path), "offset_samples": offset}
    else:
        noise = _background_noise(length, rate, seed)
    for name, array in {
        "background": wet,
        "active": mask,
        "noise": noise,
        "main_rir": rirs[0],
    }.items():
        np.save(output_dir / f"{name}.npy", array, allow_pickle=False)
    manifest = {
        "version": VERSION,
        "scene_id": scene.scene_id,
        "seed": seed,
        "sample_rate": rate,
        "period_samples": length,
        "initial_offset_samples": round(
            (
                scene.main_start_time_seconds
                if scene.main_start_time_seconds is not None
                else scene.main_dialogue.start_time_seconds
            )
            * rate
        ),
        "snr_db": scene.snr_db,
        "peak_dbfs": config.peak_dbfs,
        "speaker_refs": list(scene.speaker_refs or range(scene.speakers)),
        "loudness": loudness,
        "noise_source": noise_info,
        "dialogues": dialogues,
        "turns": [vars(t) for t in turns],
        "directory": str(output_dir.resolve()),
    }
    (output_dir / "scene.json").write_text(json.dumps(manifest, indent=2) + "\n")
    write_audio(output_dir / "background.wav", wet, rate, pcm16=False)
    return manifest


def synthesize_foreground(
    text: str, config, backend, output_dir: Path, *, language: str, seed: int
) -> dict:
    """Synthesize only new caller text; return dry speech duration separately from reverb."""
    if not text.strip():
        raise ValueError("Foreground text must not be empty")
    output_dir.mkdir(parents=True, exist_ok=True)
    scene = config.scenes[0]
    reference = scene.speaker_refs[0] if scene.speaker_refs else 0
    audio = _valid_audio(
        backend.synthesize(text, reference, language, config.sample_rate, seed)
    )
    from .schemas import Turn

    turn = Turn(
        "main", "main", 0, text, 0, len(audio) / config.sample_rate, 0, len(audio)
    )
    normalized, loudness = _normalize_speaker_loudness(
        [turn], [audio], config.sample_rate
    )
    dry = normalized[0]
    # Use the same scene seed as background preparation for the fixed caller RIR.
    rir = _rir(scene, 0, config.sample_rate, config.seed)
    wet = convolve_same_start(dry, rir)
    np.save(output_dir / "foreground.npy", wet, allow_pickle=False)
    write_audio(output_dir / "foreground.wav", wet, config.sample_rate, pcm16=False)
    manifest = {
        "version": VERSION,
        "sample_rate": config.sample_rate,
        "speech_samples": len(dry),
        "total_samples": len(wet),
        "path": str((output_dir / "foreground.npy").resolve()),
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "seed": seed,
        "reference": reference,
        "loudness": loudness,
    }
    (output_dir / "foreground.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output_dir / "text.txt").write_text(text)
    return manifest
