# REAL-Bench changelog

## Unreleased

- Migrated the Python package, CLI, data directory, and Qwen bridge to the REAL-Bench name.
- Reissued the Gaia2 data seals for the renamed runtime and task metadata.
- Retained readers for archived runs and diagnostics written before the rename.

- Bounded caller model retries and shared the TTS concurrency limit across workers.
- Added structured provider failure evidence, bounded audio retries, and reliable Qwen bridge cleanup.
- Strengthened execution argument matching, same-trial journal ordering, and operation evidence.
- Kept delivered scenario requests attached to their stage and preserved per-sentence recording evidence.
- Added bounded format and citation repair to conciseness scoring.

The previous release history is available in Git.
