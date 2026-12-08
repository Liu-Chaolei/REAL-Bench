# SAASR caller audio for compact

SAASR renders the simulated caller, background conversations, room response and
environmental noise. It is separate from the Agent being evaluated and from ASR
transcription. REAL-Bench's Qwen voice runner uses this scene renderer; text runs
do not need it.

This directory includes the continuous worker source in [renderer](renderer),
all 100 compact task mappings in [scenes/compact/index.json](scenes/compact/index.json),
the original scene YAML and dialogue JSON, and every used speaker/noise recording.
Derived tasks reuse their `source_task_id` scene, preserving the original acoustic
conditions. The file hashes are in [manifest.json](scenes/compact/manifest.json).
No separate `saasr-pro` checkout or private Docker image is required.

From the REAL-Bench repository root, prepare an independent Python 3.12 worker
environment (GPU libraries are installed here, separately from the benchmark):

```bash
python3.12 -m venv integrations/saasr/renderer/.venv
integrations/saasr/renderer/.venv/bin/python -m pip install \
  -r integrations/saasr/renderer/requirements-runtime.txt
integrations/saasr/renderer/.venv/bin/python -m pip install \
  ./integrations/saasr/renderer
```

Obtain the complete [Qwen3-TTS-12Hz-1.7B-Base model](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)
separately. Model weights are not included in Git. The runtime configuration
overrides the YAML model path and GPU; no scene edits are needed.

```bash
python3 integrations/saasr/prepare_config.py \
  --worker-python integrations/saasr/renderer/.venv/bin/python \
  --model-dir /absolute/path/to/Qwen3-TTS-12Hz-1.7B-Base \
  --device cuda:0 \
  --output integrations/saasr/runtime.local.json
```

Render the compact scenes once with the benchmark Python environment.

```bash
.venv/bin/python integrations/saasr/prepare_scenes.py \
  --saasr-config integrations/saasr/runtime.local.json
```

The command reads the Compact selection from the Gaia2 release manifest and
skips scenes it has already prepared. Use `--task-ids` to select particular tasks
or `--benchmark` to select an installed benchmark.

Prepared audio lives in `data/saasr/prepared/<domain>/<task-id>/` by default.
Each render includes the background WAV, the playback arrays, and the scene
metadata. The renderer uses a fixed per-task seed derived from the first trial
of the default benchmark seed, so changing a trial's seed still reuses its
prepared background. Match the runtime configuration's worker and scene inputs
to the ones used for preparation. After installing an updated renderer,
rerun the preparation command to populate its cache directories.

Pass the same configuration to the Qwen voice runner.

```bash
UV_FROZEN=1 uv run realbench run --audio-native --benchmark compact \
  --audio-native-provider qwen_agent \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --metrics-config examples/real-metrics.unified.yaml \
  --saasr-config integrations/saasr/runtime.local.json \
  --num-tasks 1 --max-concurrency 1
```

Remove `--num-tasks 1` to select all 100. The scene index covers compact only;
using another task set requires its own explicit scene mappings. The original
798-scene local collection is not the published compact bundle.

When using `run_hpc.sh smoke`, select explicit `--task-ids` from compact and pass
the same `--saasr-config`; the smoke helper does not accept `--benchmark`.

The generated Compact runtime config sets `main_speaker_only` to `true`.
SAASR renders the caller, room response and environmental noise in this mode.
Use `--no-main-speaker-only` with `prepare_config.py` to include scripted
background conversations. Prepare scenes for the selected mode because it is
part of the cache identity.

The worker uses Qwen3-TTS for scene voices. With `prepared_scene_dir` set,
evaluation reads the saved background and noise arrays. Live caller speech
uses the configured foreground TTS callback or the SAASR worker.

The published audio is approximately 239 MB. It contains source references and
noise, not generated benchmark runs or TTS model weights. Third-party source and
audio notices are included alongside them. For timing, mixing, evidence and
optional Docker deployment, see [the detailed guide](../../docs/saasr-user-audio.md).

Offline validation without model weights, CUDA or API calls:

```bash
integrations/saasr/renderer/.venv/bin/python -m pip install pytest
integrations/saasr/renderer/.venv/bin/python -m pytest \
  integrations/saasr/renderer/tests -q
```
