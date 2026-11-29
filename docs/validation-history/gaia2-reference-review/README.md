# Gaia2 DeepSeek reference review results

This directory publishes the saved DeepSeek reviews of Gaia2 task requirements
and reference answers from the local `data/archives/gaia2/reference-review-v2/`
archive. The review model was `openai/responses/deepseek-flash`, as recorded in
all 2,000 local request-cache profiles. See the [review configuration](../../gaia2-reference-review.deepseek.yaml)
and [review script](../../../scripts/review_gaia2_references.py).

The [results archive](reference-review-v2-results.tar.gz) contains 2,005 original
files, approximately 67.2 MB before compression and 14.5 MB compressed:

- `responses/reference/`: 1,200 reviews of reference answers, covering 800 base
  tasks, 100 repetition tasks, 100 mind-change tasks, 100 AddTask variants,
  50 Modify variants, and 50 Cancel variants.
- `responses/understanding/`: 800 reviews of base-task requirements.
- `inventory.json`: reviewed task identities and the recorded source-task hash.
- `reference-summary.json` and `reference-summary.md`: the saved aggregate
  findings. A [readable copy of the summary](reference-summary.md) is also here.
- `sample-20-review.md`: the saved sample report.
- `progress.json`: the last invocation's progress, covering only 50 tasks.

The full local directory is approximately 1.53 GB. Its `inputs/` and `requests/`
directories are excluded from this smaller results export. These retain the
input snapshots and provider request caches locally. The published responses
retain their task IDs, source-task IDs, rounds, input keys, requirements,
findings, evidence, recommendations, and missing-evidence lists.

## Interpretation

All 2,000 saved records have outer `status: complete`, meaning the model calls
were saved successfully. All 2,000 model outputs have `output.status: incomplete`:
the model still identified missing evidence. The 16,875 reference-review findings
are triage signals and require evidence review before changing tasks or scoring.
They do not establish that all reference answers are correct, or that every
reported concern is a real defect.

This is a historical review of the source identified by `inventory.json` and
each response's `input_key`. It does not certify the current active benchmark
or the repaired candidates described in the [finalization report](../../gaia2-reference-finalization-report.md).

## Extract and verify

From the repository root, extract the results into their original layout:

```bash
mkdir -p data/archives/gaia2
tar -xzf docs/validation-history/gaia2-reference-review/reference-review-v2-results.tar.gz \
  -C data/archives/gaia2
```

[manifest.json](manifest.json) records the archive's SHA-256, its exact size,
the size and SHA-256 of every archived file, and the record counts. Every
archived file preserves the original bytes. The response identities, task-kind
counts, and all reference findings were checked against the saved inventory and
summary before publication. No model calls or benchmark data changes were made
for this export.
