# Glossary

Terms used across the REAL-Bench docs, in alphabetical order.

## Benchmark manifest

The Gaia2 release manifest defines the Gaia2 and Compact selections and pins
the input files they use. Both selections support text and voice.
`realbench benchmarks list` displays the selections and their task counts.

## Binding revision

A SHA-256 fingerprint of everything a Gaia2 binding feeds into a call: the task
content, caller prompt, runtime rules, assets, and call mode. A run refuses to
start if the current checkout no longer produces the binding revision recorded
by the manifest.

## Cell

A selected Gaia2 task and its language/runtime binding. New results are stored
under `data/results/<run-name>/`.

## Frame

The fixed Gaia2 task population and trial indices used for a benchmark score. A
run records its selected canonical task IDs and benchmark metadata in its result
root. Infrastructure failures remain explicit error trials.

## Generation quality

A retired measure (serialized as `experience` in historical releases). It combined
Naturalness and Speech Fidelity judgments. Current evaluation no longer computes
it; historical paper and release results retain their original definitions.

## Interaction

Current `benchmark-quality-v3` packages retain the independent **selectivity**
flag: more than 3 errors summed over backchannels, vocal tics and non-directed
speech. It is computed from saved ticks and is unknown without an opportunity.
There is no combined call-level verdict or tool-misuse flag. The three detailed
selectivity metrics and the TICK/media voice panels keep their existing rules.

## Measure

One named evaluation quantity. Current measures and aggregation rules are listed
in [the metrics inventory](metrics-inventory.md). The independent Judge suite has
been removed; task evaluators and current diagnostics remain separate.

## Binding

Gaia2 resolves an English caller binding from `src/realbench/domains/gaia2/language_runtime.py`. The binding records the prompt, caller settings, task selection, and content fingerprints used by a run.

## Pin

A value recorded in a manifest so that later runs can be checked against it: the subset digest of each task subset and the binding revision of
each cell. `realbench benchmarks pin <name>` recomputes pins from the checkout and
refuses to change them unless you also pass a new `--revision`.

## Trial

One run of one task. `--num-trials N` runs each task N times with different
seeds. The released benchmarks are scored at one trial (pass@1);
`pass^k` is the share of tasks passed in all k trials.

## Historical benchmark names

multilingual evaluation and entity elicitation/elicitation are historical benchmark names. They remain readable in old serialized records but are not active run targets.
