# REAL-Bench distribution: continuous conversation integration; see NOTICE.md.
"""JSONL subprocess worker: one model per process, no playback state.

Run with ``python -m saasr_mini.worker``. Stdout is reserved for protocol replies;
model logs and diagnostics go to stderr. Paths are local shared filesystem paths.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.metadata
import json
import sys
from dataclasses import replace
from pathlib import Path


def identity():
    """Identify rendering source and installed model dependencies without loading CUDA."""
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    packages = {}
    for name in ("torch", "qwen-tts", "numpy", "scipy", "soundfile", "transformers"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return {"protocol": 1, "source_sha256": digest.hexdigest(), "packages": packages}


class Worker:
    """Keep weights and clone prompts resident across scene and foreground requests."""

    def __init__(self):
        self.backend = None
        self.model_key = None

    def handle(self, request):
        """Execute one ordered synthesis request; never retry provider work implicitly."""
        if request["op"] == "hello":
            return identity()
        from .continuous import load_scene, prepare_scene, synthesize_foreground
        from .speech import Qwen3TTSBackend

        config = load_scene(
            Path(request["scene_yaml"]),
            model_dir=request["model_dir"],
            device=request["device"],
            main_speaker_only=request.get("main_speaker_only", False),
        )
        config = replace(config, seed=request["scene_seed"])
        if config.speech.backend != "qwen3_tts_base":
            raise ValueError("Continuous worker supports qwen3_tts_base scenes")
        if request["op"] == "prepare" and not config.scenes[0].dialogues:
            return prepare_scene(
                config, None, Path(request["output_dir"]), seed=config.seed
            )
        key = (
            str(config.speech.model_dir),
            config.speech.dtype,
            config.speech.attn_implementation,
            config.speech.tts_device,
        )
        if self.model_key is not None and self.model_key != key:
            raise ValueError(
                "A worker must use a single model, dtype and attention implementation"
            )
        if self.backend is None:
            self.backend = Qwen3TTSBackend(
                config.speech, Path(request["worker_directory"])
            )
            self.model_key = key
        else:
            self.backend.configure_references(config.speech.speaker_references)
        if request["op"] == "prepare":
            return prepare_scene(
                config, self.backend, Path(request["output_dir"]), seed=config.seed
            )
        if request["op"] == "foreground":
            return synthesize_foreground(
                request["text"],
                config,
                self.backend,
                Path(request["output_dir"]),
                language=request["language"],
                seed=request["seed"],
            )
        raise ValueError("Unknown worker operation")


def main():
    """Serve requests until EOF; keep every reply correlated with its request ID."""
    worker = Worker()
    output = sys.stdout
    for line in sys.stdin:
        request = {}
        try:
            request = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                result = worker.handle(request)
            reply = {"id": request["id"], "result": result}
        except Exception as error:  # noqa: BLE001 -- report request failure across the process boundary
            import traceback

            traceback.print_exc(file=sys.stderr)
            reply = {
                "id": request.get("id"),
                "error": {
                    "type": type(error).__name__,
                    "message": str(error),
                },
            }
        output.write(json.dumps(reply, allow_nan=False) + "\n")
        output.flush()


if __name__ == "__main__":
    main()
