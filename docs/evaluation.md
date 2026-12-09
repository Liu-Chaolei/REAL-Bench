# Gaia2 Evaluation

`ENV_ASSERTION` is the primary Gaia2 metric. REAL-Bench replays the execution
journal and checks the final business state against the reference execution.
The task passes when all applicable environment assertions pass. Use
`realbench evaluate-trajs RESULTS --output-dir RESCORED` to score a saved
execution journal with the same assertions.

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
