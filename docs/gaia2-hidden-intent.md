# Gaia2 Dynamic Hidden-Intent

The hidden-intent package is an independent 100-task task set derived from the
frozen pre-variant Gaia2 population. It does not modify the canonical Gaia2
tasks or manifest.

Each task keeps its original snapshot, reference operations and final-state
checks. The caller-facing text masks one or more details. Private goal graphs
are passed only to the User Simulator. The simulator releases a hidden value
after a programmatic field match and then uses the normal response path.

The task set can be inspected through the Gaia2 CLI:

```bash
UV_FROZEN=1 realbench run --benchmark none --domain gaia2 \
  --task-set-name gaia2_hidden --task-split-name hidden_intent \
  --language en --num-trials 1 --num-tasks 5 --dry-run
```

The task files live under `data/realbench/domains/gaia2/hidden/` and share the Gaia2
release manifest and snapshots.
The package is loaded as a released task set by the normal runtime. Its hidden
values apply to the initial stage. Later stages continue to use the existing
Gaia2 dynamic follow-up path.

The matcher uses declared aliases and field descriptions. Broad requests for
more details remain unreleased. A direct question about a declared field
releases it for the User Simulator's next normal response.

The mechanism can be smoke-tested with a small selection from the task set:

```bash
UV_FROZEN=1 realbench run --domain gaia2 \
  --task-set-name gaia2_hidden --task-split-name hidden_intent \
  --language en --num-trials 1 --num-tasks 5
```
