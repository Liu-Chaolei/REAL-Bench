# Gaia2 Evaluation

ARE is the primary Gaia2 metric. The pinned Meta Gaia2 verifier compares recorded
writes and delivered replies with the task's reference events. The task passes
when all scored turns pass. `realbench evaluate-trajs RESULTS --output-dir RESCORED`
applies the same verifier to a saved execution journal.

The active diagnostics are configured in `examples/real-metrics.unified.yaml`:

- `intent` measures requirement coverage and alignment.
- `execution` measures tool selection, parameters, ordering, and effects.
- `voice` measures timing, responsiveness, interruptions, and selectivity.
- `state_interaction` measures progress and grounding.
- `conciseness` measures required feedback and length efficiency.

Missing evidence is recorded as unavailable. It is not silently converted to a
perfect score or an ordinary model failure. Saved results retain the task,
runtime, binding, and diagnostic profile versions needed for later inspection.

Use the ordinary CLI for a fresh run:

```bash
UV_FROZEN=1 uv run realbench run --domain gaia2 \
  --agent-llm gpt-4.1 --user-llm gpt-4.1 --num-tasks 1
```

Use `realbench metrics run` to evaluate missing or failed diagnostic profiles on a
saved result. Gaia2 reference verification and seal checks are separate from
Agent scoring. The seal confirms the integrity of the benchmark inputs.
