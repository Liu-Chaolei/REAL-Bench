# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from scipy.signal import resample_poly

from .schemas import SpeechConfig


class SpeechBackend(Protocol):
    name: str

    def synthesize(
        self,
        text: str,
        speaker_index: int,
        language: str,
        sample_rate: int,
        seed: int,
        *,
        deterministic: bool = False,
    ) -> np.ndarray: ...


def _load_streaming_module(repo: Path) -> Any:
    module_path = repo / "moss_tts_local_v1.5" / "streaming.py"
    if not module_path.is_file():
        raise FileNotFoundError(f"MOSS-TTS streaming module not found: {module_path}")
    module_name = "_saasr_moss_tts_streaming"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import MOSS-TTS streaming module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


class Qwen3TTSBackend:
    """Qwen3-TTS Base speech backend with reusable per-speaker clone prompts."""

    name = "qwen3_tts_base"

    def __init__(self, config: SpeechConfig, output_dir: Path) -> None:
        import torch
        from qwen_tts import Qwen3TTSModel

        if config.model_dir is None:
            raise ValueError("model_dir is required for qwen3_tts_base")
        self.config = config
        self.output_dir = output_dir / "qwen3_tts_runs"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.model = Qwen3TTSModel.from_pretrained(
            str(config.model_dir),
            device_map=config.tts_device,
            dtype=torch.bfloat16 if config.dtype == "bf16" else torch.float16,
            attn_implementation=config.attn_implementation,
        )
        self._prompt_cache = {}
        self.configure_references(config.speaker_references)

    def configure_references(self, references) -> None:
        """Select a scene's voices without reloading model weights."""
        import hashlib

        prompts, normalized, transcripts = [], [], []
        for index, reference in enumerate(references):
            transcript = self._find_transcript(reference)
            key = (
                (hashlib.sha256(reference.read_bytes()).hexdigest(), transcript)
                if reference
                else None
            )
            if key is not None and key not in self._prompt_cache:
                ref = self._normalize_reference(reference, index)
                self._prompt_cache[key] = self._build_clone_prompt(ref, transcript)
            normalized.append(reference)
            transcripts.append(transcript)
            prompts.append(self._prompt_cache.get(key))
        self.references = tuple(normalized)
        self.transcripts = tuple(transcripts)
        self.prompts = tuple(prompts)

    def _find_transcript(self, reference: Path | None) -> str | None:
        """Look for a ``.txt`` transcript matching the reference audio.

        Two layouts are supported:
          * same directory, same stem (``ref001.mp3`` -> ``ref001.txt``);
          * VCTK layout (``<root>/wav48/<speaker>/<name>.wav`` ->
            ``<root>/txt/<speaker>/<name>.txt``).

        The matched transcript enables ICL voice cloning; otherwise we fall back
        to x-vector-only cloning.
        """
        if reference is None:
            return None

        candidates = [reference.with_suffix(".txt")]

        # VCTK-style: .../wav48/<speaker>/<name>.wav -> .../txt/<speaker>/<name>.txt
        parent = reference.parent
        if (
            parent is not None
            and parent.parent is not None
            and parent.parent.parent is not None
        ):
            txt_root = parent.parent.parent / "txt"
            candidates.append(txt_root / parent.name / (reference.stem + ".txt"))

        for candidate in candidates:
            try:
                if candidate.is_file():
                    text = candidate.read_text(encoding="utf-8").strip()
                    if text:
                        return text
            except OSError:
                continue
        return None

    def _build_clone_prompt(self, ref: Path | None, transcript: str | None):
        if ref is None:
            return None
        kwargs = {}
        if transcript:
            kwargs.update(ref_text=transcript, x_vector_only_mode=False)
        else:
            kwargs.update(x_vector_only_mode=True)
        return self.model.create_voice_clone_prompt(ref_audio=str(ref), **kwargs)

    def _normalize_reference(
        self, reference: Path | None, speaker_index: int
    ) -> Path | None:
        if reference is None:
            return None
        if not reference.is_file():
            raise FileNotFoundError(
                f"Speaker {speaker_index} reference not found: {reference}"
            )
        import hashlib

        cache_dir = self.output_dir / "references"
        cache_dir.mkdir(parents=True, exist_ok=True)
        normalized = (
            cache_dir / f"{hashlib.sha256(reference.read_bytes()).hexdigest()}.wav"
        )
        if (
            normalized.is_file()
            and normalized.stat().st_mtime >= reference.stat().st_mtime
        ):
            return normalized
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-err_detect",
                "ignore_err",
                "-fflags",
                "+discardcorrupt",
                "-y",
                "-i",
                str(reference),
                "-ar",
                "24000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(normalized),
            ],
            check=True,
        )
        return normalized

    def synthesize(
        self,
        text: str,
        speaker_index: int,
        language: str,
        sample_rate: int,
        seed: int,
        *,
        deterministic: bool = False,
    ) -> np.ndarray:
        import torch

        prompt = (
            self.prompts[speaker_index] if speaker_index < len(self.prompts) else None
        )
        if prompt is None:
            # Fallback to no-reference synthesis is not supported by Base; use first available prompt.
            prompt = next((p for p in self.prompts if p is not None), None)
        if prompt is None:
            raise RuntimeError(
                "Qwen3-TTS Base requires at least one speaker reference audio"
            )

        kwargs = {}
        if not deterministic:
            kwargs.update(
                do_sample=True,
                temperature=1.0,
            )
        devices = (
            [torch.device(self.config.tts_device)]
            if self.config.tts_device.startswith("cuda")
            else []
        )
        # Workers serialize inference. fork_rng prevents one trial from consuming
        # another trial's random state, including when a candidate is discarded.
        with torch.random.fork_rng(devices=devices):
            torch.manual_seed(seed % (2**63))
            wavs, fs = self.model.generate_voice_clone(
                text=text,
                language=language,
                voice_clone_prompt=prompt,
                do_sample=not deterministic,
                **{k: v for k, v in kwargs.items() if k != "do_sample"},
            )
        waveform = np.asarray(wavs[0], dtype=np.float32)
        if waveform.ndim > 1:
            waveform = waveform.mean(axis=0)
        if fs != sample_rate:
            divisor = np.gcd(fs, sample_rate)
            waveform = resample_poly(waveform, sample_rate // divisor, fs // divisor)
        return waveform.astype(np.float32)


class MossTTSBackend:
    name = "moss_tts_local_v1.5"

    def __init__(self, config: SpeechConfig, output_dir: Path) -> None:
        if (
            config.moss_repo is None
            or config.model_dir is None
            or config.codec_dir is None
        ):
            raise ValueError(
                "moss_repo, model_dir, and codec_dir are required for moss_tts"
            )
        self.config = config
        self.module = _load_streaming_module(config.moss_repo)
        self.output_dir = output_dir / "moss_tts_runs"
        self.references = tuple(
            self._normalize_reference(reference, index)
            for index, reference in enumerate(config.speaker_references)
        )
        self.runtime = self.module.load_runtime(
            model_dir=config.model_dir,
            codec_dir=config.codec_dir,
            tts_device=config.tts_device,
            codec_device=config.codec_device,
            dtype=config.dtype,
            attn_implementation=config.attn_implementation,
            codec_weight_dtype=config.codec_weight_dtype,
            codec_compute_dtype=config.codec_compute_dtype,
        )

    def _normalize_reference(
        self, reference: Path | None, speaker_index: int
    ) -> Path | None:
        if reference is None:
            return None
        if not reference.is_file():
            raise FileNotFoundError(
                f"Speaker {speaker_index} reference not found: {reference}"
            )
        cache_dir = reference.parent / "moss_tts_references"
        cache_dir.mkdir(parents=True, exist_ok=True)
        normalized = cache_dir / f"speaker_{speaker_index:02d}.wav"
        if (
            normalized.is_file()
            and normalized.stat().st_mtime >= reference.stat().st_mtime
        ):
            return normalized
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-err_detect",
                "ignore_err",
                "-fflags",
                "+discardcorrupt",
                "-y",
                "-i",
                str(reference),
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(normalized),
            ],
            check=True,
        )
        return normalized

    def synthesize(
        self,
        text: str,
        speaker_index: int,
        language: str,
        sample_rate: int,
        seed: int,
        *,
        deterministic: bool = False,
    ) -> np.ndarray:
        reference = (
            self.references[speaker_index]
            if speaker_index < len(self.references)
            else None
        )
        estimated = int(self.module.estimate_tokens(text, language)) + 16
        max_frames = self.config.max_new_frames or max(24, estimated)
        request = self.module.StreamingRequest(
            text=text,
            mode="voice_clone",
            prompt_audio_path=str(reference) if reference is not None else None,
            language=language,
            max_new_frames=max_frames,
            seed=seed,
            do_sample=not deterministic,
            temperature=1.0 if deterministic else 1.2,
            top_k=1 if deterministic else 25,
        )
        result = None
        for event in self.module.synthesize_stream(
            self.runtime,
            request,
            output_dir=self.output_dir,
        ):
            if event.type == "result":
                result = event.data
        if result is None:
            raise RuntimeError("MOSS-TTS completed without returning audio")

        waveform = result["waveform"].detach().cpu().float().numpy()
        mono = waveform.mean(axis=0) if waveform.ndim == 2 else waveform.reshape(-1)
        source_rate = int(result["sample_rate"])
        if source_rate != sample_rate:
            divisor = np.gcd(source_rate, sample_rate)
            mono = resample_poly(mono, sample_rate // divisor, source_rate // divisor)
        return np.asarray(mono, dtype=np.float32)
