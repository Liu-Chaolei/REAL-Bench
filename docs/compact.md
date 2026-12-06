# Compact benchmark

`compact` is a 100-task frame selected from the V2-repair and three-run
intersection. It keeps one task per source family:

- 70 base tasks;
- 8 `mind_change` tasks and 7 `repetition` tasks;
- 8 `addtask`, 4 `modify` and 3 `cancel` tasks.

The Gaia2 release manifest at `data/tau2/domains/gaia2/manifest.json` records
the ordered Compact selection under `presets.compact`. The SAASR scene
bundle uses the same task IDs.

Run the compact frame with:

```bash
tau2 run --benchmark compact --agent-llm gpt-4.1 --user-llm gpt-4.1
```

Use `tau2 benchmarks list` to inspect the installed Gaia2 and Compact selections.

For Qwen voice runs, the continuous SAASR worker, all 100 scene YAML mappings,
dialogue JSON and used speaker/noise recordings are published under
[`integrations/saasr/`](../integrations/saasr/README.md). Follow that guide to
install the independent worker environment and generate `runtime.local.json`.
Text runs do not need SAASR. Qwen3-TTS model weights are downloaded separately.

## Three-stage experiment

The required single-stage input is included as
[`data/releases/compact-100-stage1.tar.gz`](../data/releases/compact-100-stage1.tar.gz).
Follow the [input installation guide](../data/releases/README.md) to verify and
extract it, install the shared attachments, and build the three-stage dataset.
