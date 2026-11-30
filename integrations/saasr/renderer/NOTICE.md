# SAASR renderer source

Derived from SAASR Pro / SA-ASR Sim contributors, Apache License 2.0:
https://github.com/AsukaArcueid/saasr-pro, base commit `b432559`.
The full license is in [LICENSE](LICENSE).

This distribution contains the scene rendering modules and the local continuous
conversation integration used by REAL-Bench. `speech.py` includes reusable model
and voice prompt caching; `continuous.py` and `worker.py` add continuous scene
preparation, new foreground synthesis and the JSONL subprocess protocol. Formatting
is normalized to REAL-Bench's style. Original source hashes are recorded in
`../scenes/compact/manifest.json`.

The upstream scene authoring CLI and LLM generation code are not needed by this
worker. GPU dependencies remain in a separate environment. Model weights are
obtained separately from Qwen; scene audio has the notices in
`../scenes/compact/THIRD_PARTY_NOTICES.md`.
