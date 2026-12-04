# WorkBench evaluation

The standalone runner uses the WorkBench May 2026 release and its original
sandbox tools and final-state scorer. The 100-task set covers all 69 source
templates. It samples one task per template first, keeps the Carlos email
example, and fills each split to approximately its original share of the dataset.

| Split | Tasks |
| --- | ---: |
| Email | 13 |
| Calendar | 16 |
| Project management | 12 |
| CRM | 12 |
| Analytics | 17 |
| Multi-domain | 30 |

## Voice

From the repository root, use the same Python environment, SAASR worker and
model configuration as an existing voice run.

```bash
.venv/bin/python -m integrations.workbench prepare
.venv/bin/python -m integrations.workbench voice-config \
  --from-config integrations/saasr/runtime.local.json \
  --output .cache/workbench/voice.local.json
QWEN_CONFIG=integrations/qwen_audio_agent/config.gaia2.unified.json
docker build --build-arg BASE_IMAGE="$(jq -r .image "$QWEN_CONFIG")" \
  -f integrations/workbench/Dockerfile.voice -t workbench-qwen-agent:local \
  integrations/workbench
jq '.image = "workbench-qwen-agent:local"' "$QWEN_CONFIG" \
  > .cache/workbench/qwen.voice.local.json
.venv/bin/tau2 run --domain workbench --benchmark none --audio-native \
  --audio-native-provider qwen_agent \
  --qwen-agent-config .cache/workbench/qwen.voice.local.json \
  --saasr-config .cache/workbench/voice.local.json \
  --task-ids workbench-2026-05-19-multi_domain-077
```

Remove `--task-ids` to run the 100 tasks, or select a subset with
`--task-split-name`. The caller speaks the source instruction. The agent's
tool calls are saved with the voice trajectory and replayed against the
WorkBench sandbox for grading. Regrade a saved run with
`tau2 evaluate-trajs PATH` using the same prepared WorkBench bundle.

The generated voice configuration shares one SAASR scene across the set.
It uses the source configuration's scene or the first scene in its index.
Use `--scene PATH` to select a different scene. Set `TAU2_WORKBENCH_BUNDLE`
to the prepared directory if you used a custom cache or launch from elsewhere.

## Text

From the repository root, use a Python 3.12 environment with the dependencies in
`integrations/workbench/requirements.txt`.

```bash
python -m integrations.workbench prepare
python -m integrations.workbench run --model MODEL \
  --task-id workbench-2026-05-19-multi_domain-077
python -m integrations.workbench run --model MODEL --split all --workers 4
```

Set `OPENAI_API_KEY` and, for a compatible gateway, `OPENAI_BASE_URL`.
The model receives the original request and the full tool set. Each trial starts
from a fresh copy of the sandbox. The runner allows up to 20 model turns.

`prepare` downloads the pinned data and tool code into `.cache/workbench` and
writes `tasks.jsonl` and `references.jsonl`. To choose another cache, place
`--cache PATH` before the subcommand.

Each run writes `results.jsonl` with per-task messages and rewards, and
`summary.json` with the overall and per-split pass rates, under
`data/results/workbench`. Provider failures are recorded and excluded from the
scored denominator. Check the scored and error counts when comparing runs.

[Upstream WorkBench and license](https://github.com/olly-styles/WorkBench/tree/49c7dfd00c03d384ec59ea57374f50b766aa5613)
