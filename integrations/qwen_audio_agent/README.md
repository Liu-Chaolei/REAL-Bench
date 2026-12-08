The Gaia2 integration uses `config/config.env`, `config/qw.env` and
`config/realbench.env` for model and API settings. Start from
`config.gaia2.unified.json` and `examples/real-metrics.unified.yaml`.
See the [API configuration guide](../../docs/api-configuration.md).


# Evaluate the complete Qwen Audio Agent with REAL-Bench Voice

`qwen_agent` connects the real Gateway, native task runtime and Qwen Code ACP
backend to REAL-Bench Voice. It is separate from `qwen`, which calls a DashScope model
directly. The Qwen checkout is archived at its clean git revision. Reviewed
Gateway error patches are applied with before/after hash checks at image build
time. The scenario-clock image includes Qwen's
optional frontend time-provider interface (source commit `02426d5`).

Supported runs are **English Gaia2**, with the normal Qwen routing and native
permissions. A dedicated container, workspace,
MCP environment and fresh sessions are created for every trial. Only public
policy and tool schemas cross into that container; task instructions, reference
actions, raw business databases and evaluation artifacts stay in REAL-Bench.

Use `--max-concurrency N` for parallel calls; the smoke helper defaults to `1`.
Each call has its own container, control token, loopback ports, MCP server,
workspace and application state. Five simultaneous containers and trial clocks
are covered by the migration's isolation checks.

For Gaia2, use `config.gaia2.unified.json` and `smoke --domain gaia2` after data
verification. Its image must declare `gaia2` support. See the
[Gaia2 guide](../../docs/gaia2.md) for import and scoring.

## Build

Requires Docker and Python 3.12. From the REAL-Bench checkout:

```bash
python3 integrations/qwen_audio_agent/build_image.py /path/to/qwen-audio-agent
```

The build uses Qwen's own dependency lock and Qwen Code `0.26.0`. The image's
source revision, source archive hash and immutable image ID are recorded with
each simulation. The default local image tag is `realbench-qwen-agent:local`.
The build script rejects a dirty Qwen checkout and never copies its `.env` files.

For frontend-only updates, `--base-image <existing-image>` reuses a previously
verified runtime after checking its Qwen source revision, source archive hash,
capabilities and both dependency locks. The resulting image must retain the
base's exact filesystem layers and passes the same complete image contracts.

The bridge and Gateway repairs are applied by the full `Dockerfile` and
`Dockerfile.frontend` build paths. Rebuild with `build_image.py` using a clean
Qwen checkout at the pinned source revision and a new output tag, then set the
Agent config's `image` explicitly to that verified image. Existing published
images do not gain container-side fixes when the host Python code is updated.
The committed defaults keep their existing image; local repair tags are not
assumed to be available in a registry. `Dockerfile.bridge`, `Dockerfile.gateway`
and `Dockerfile.audio-errors` also support overlays on verified images with the
bridge installed at `/opt/realbench-bridge`. Pass the intended `BASE_IMAGE` and
record its immutable `BASE_IMAGE_ID`.

The Gateway patch targets source revision
`02426d53050d3e7be59d45e5b4646e3c4e7c0dd9`. Its manifest checks every affected
file's before/after SHA-256 and rejects other source contents instead of guessing.
It accepts an already-patched matching source without applying the changes twice.

The Gateway emits safe `voice.provider_error` details for provider envelopes,
handshake failures and abnormal closes. Native classification distinguishes fatal
provider errors from temporary recovery. Explicit fatal errors preserve the code,
message and request ID and stop retries for the affected task, without aborting
the batch. Structured details remain compatible with message-only error events.

Bridge cleanup retains the first failure and attempts every owned resource in
its existing order. Socket errors, closure and signals share one shutdown promise,
with an 8-second per-step deadline and a 20-second async cleanup budget.

The cascaded audio gateway retries temporary ASR/TTS failures at most once by
default (`speech_to_speech.audio_max_retries`, 0–3 retries). Its SDK deadline
covers the full upstream retry budget. Exhausted or permanent errors are reported
to the bridge with bounded, redacted details, and SDK retries cannot start another
upstream budget. Cancellation remains cancellation; it does not replay emitted
speech or business tool calls. Caller MiMo TTS and playback observer retries have
their own existing, separate budgets.

Platform-injected home/shared-volume mounts are supported. Before any native
preflight or model startup, the external launcher creates a private filesystem
view in user, mount and PID namespaces. It keeps the actual UID/GID, exposes
image programs/system directories read-only, and makes only one generated
`/tmp/realbench-qwen-*` trial directory plus runtime devices writable. Other shared
storage and reference files do not appear in this view. Rules cover directory
roots; no per-reference-file blacklist is maintained.

Cross-directory rename, directory moves and hard links inside the private trial
root use normal kernel operations. This works on the current kernel without
Landlock's ABI 1 restriction. Startup tests actual inode-preserving rename and
hard links, hidden files, inherited access, namespace separation and dropped
privileges. Any failure aborts startup; there is no fallback to a weaker or
incompatible isolation method. Additional mounts under allowed program roots
are rejected; normal platform system-file mounts are accepted.

The Docker launch uses `seccomp=unconfined`, `apparmor=unconfined` and
`systempaths=unconfined` **for the trusted setup process** so it can create those
namespaces and a private proc filesystem. No `--privileged`, root override or
capability addition is used. Before any Agent code runs, the launcher drops all
capabilities, sets `no_new_privs`, closes external file descriptors, and installs
an inherited seccomp policy preventing namespace/mount/root changes. The private
PID namespace prevents proc-based access to the unrestricted supervisor's root.
Deployments that disallow the setup options fail clearly rather than disabling
the boundary. This confines local file access; network access is unchanged.

All workspace, prompts, Qwen config/runtime, temporary files and a fresh home
folder live below the trial root. The `HOME` environment variable retains its
original value; that path becomes an alias to the private home folder inside the
new view. No real shared-home files are mounted there. Moves between that home
alias and the workspace also preserve normal rename semantics. A small executable
wrapper restores Qwen Code's native `QWEN_HOME` and `QWEN_RUNTIME_DIR` after its
environment projection. Native permissions, routing and baseline tools remain
enabled; native `tools.executionSandbox` is not used. Qwen source and shared
`~/.qwen/settings.json` are not modified.

The supervisor removes only its generated directories and owned container.
Verbose runs preserve a private bridge trace and redacted container log before
container removal; native credential-bearing settings are not exported.

Run the evaluator in an independent **Python 3.12 venv on the same host** as
platform Docker. This keeps loopback publishing local and prevents shared user
site packages from entering the evaluation environment:

```bash
PYTHONNOUSERSITE=True UV_FROZEN=1 uv sync --python 3.12 --extra voice --extra dev
```

`run_hpc.sh` always invokes this checkout's `.venv/bin/realbench` with user-site
packages disabled and the lock frozen. Standard host setup requires PortAudio
headers/libraries for PyAudio. On this machine, compatible Ubuntu libraries were
extracted without root into the ignored `.venv/lib/realbench-native`; the launcher
includes that directory when present. No system packages or shared Python user
site were modified. Recreating the venv requires normal PortAudio provisioning.

## Scenario time

For environments exposing `System__get_current_time`, the bridge injects a
`getCurrentTimeSnapshot` callback into Gateway. The existing frontend
`get_current_time` tool then reads the evaluator's `ScenarioRuntime` through the
same broker and tool execution path as the backend. Each explicit query reads
the clock afresh; no additional clock, polling or per-tick comparisons are used.
The ready metadata records `frontend_time_source` and `frontend_time_tool`.
Other environments retain normal host-time queries.

Scenario runs require the Gateway's `supportsCurrentTimeSnapshotProvider`
interface; an incompatible source revision reports this once at startup. A
failed time query returns an ordinary tool failure and never falls back to the
host date. Build and use the scenario-clock image for the dynamic Gaia2 config.

This covers the designated time-query tools. Native `schedule_reminder`, its
scheduler and arbitrary shell/code date calls still use host time. It also does
not add pause/resume to `ScenarioRuntime`: stopping ticks is distinct from
stopping that clock. See [the implementation plan](../../docs/archive/scenario-clock-injection-plan.md).

## Configure

### Agent frontend and evaluator audio

The unified profile uses the native Qwen Audio frontend. Agent frontend and
backend connections come from `config/qw.env`, which references the supplier
connections in `config/config.env`. The evaluator gets the caller LLM,
TTS, playback ASR and judges from `config/realbench.env`. Playback ASR receives
the audio actually delivered to the caller.

An image with speech-to-speech support can select the alternate frontend through
`"speech_to_speech": {}`. Its model connections come from the `QWEN_S2S_*`
settings in `config/qw.env`. Previous experiments are recorded in
[SPEECH_TO_SPEECH_RESULTS.md](SPEECH_TO_SPEECH_RESULTS.md).

Use `--user-simulation-config examples/user-simulation.gaia2.json` to supply
caller behavior settings or
`--played-audio-asr-config examples/played-audio-asr.stage-hotwords.json` to
enable stage-specific hotwords. The ASR model is selected in
`config/realbench.env`.

The caller waits for Agent speech, released scenario requests or tool replies.

Scenario callers retain free-text generation. An ungrounded reply is corrected
privately using its reason and the original request, with at most two additional
attempts. Rejected replies are never spoken or committed to conversation history.
Known facts and released scenario inputs are authoritative; Agent statements do
not authorize changed prices, quantities or invented deadlines. Recovery attempts
and costs are retained in `candidate_recovery` diagnostics and task logs.

The Qwen observer can review already-heard audio on a grounding conflict involving
price, quantity, time or negation. `asr_recheck_enabled` defaults to true. Its bounded
playback buffer defaults to 60 seconds; review audio is at most 20 seconds, with
up to 2 seconds of context and a 15-second timeout. The snapshot's last heard
fragment caps the audio range. One fragment group is reviewed once, without
blocking media ticks or overwriting original transcription. Review text only
informs the caller's corrected reply; native captions and future audio are never
substituted for hearing. Name-specific recovery is outside this feature.

Each trial saves `artifacts/task_<id>/sim_<uuid>/trajectory.json` before grading.
Scoring errors retain the actual UUID, duration, ticks and execution journal;
`evaluation_status=failed` and `evaluation_error` distinguish them from conversation
termination. Such runs have no score and are excluded from agent accuracy. The
existing trajectory evaluator can rescore them into a separate output directory.

The smoke helper selects USER and REPLY_JUDGE from `config/realbench.env`.
User sub-roles inherit USER; diagnostics and review inherit JUDGE. Model choices
are configured in those shared files, including for independent saved-run scoring.
Its derived JSON contains only credential references and
nonsecret model settings. For MiniMax's initial user request, the final role
reminder becomes the required conversational input; its text and all task
instructions stay identical. Other model requests retain their existing roles.
Missing provider prices in LiteLLM mean printed cost totals are not billing
estimates for MiniMax or Qwen.

Official API reference:
[Qwen ASR HTTP](https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api).

The launcher uses the original ACP backend constructor's `builtinMcp` parameter
to append the business server to every native session, retaining the baseline
servers. This matters because explicit ACP session environments can supersede
global MCP settings. The integration therefore pins and tests the source
revision rather than modifying the Gateway's backend implementation. Native
user-scoped MCP connectivity is checked before the voice session starts;
business-operation permissions remain under the original Agent's control.

## Run and inspect

Run three real English Gaia2 control calls with the configured services:

```bash
integrations/qwen_audio_agent/run_hpc.sh smoke \
  --saasr-config /path/to/runtime.local.json \
  --num-tasks 3 --max-seconds 0
```

The shared voice runner starts SAASR using the worker and scene configuration passed through `--saasr-config`.

Use `--dry-run` for a preview, `--num-tasks 1` for one call, or `--task-ids 0 1 2`
for explicit tasks. Each call uses a fresh isolated Agent. The helper retains
recordings, played-audio transcripts, bridge traces, tool trajectories and scores
under `data/simulations/qwen-smoke-<timestamp>/`. It exits nonzero for
infrastructure errors, preserves every attempt and refuses to overwrite results.
The helper defaults to `--max-seconds 1200`, which is 6000 simulation ticks at
the 0.2-second tick size. This gives Gaia2 dynamic follow-ups enough simulated
time for backend retries and later stage delivery. Pass `--max-seconds 0`
explicitly for an unlimited smoke run. Agent/user stop signals and
infrastructure failures still end a trial. Ordinary `realbench run` defaults are
unchanged; its `--max-steps-seconds 0` explicitly disables the voice tick limit.
SAASR caller generation can run in realtime, or with
`--no-realtime-generation` using first-audio release: the scenario clock pauses
until the first playable sentence is ready, then later sentences continue in the
background.
For a shorter bounded smoke check, pass a smaller positive `--max-seconds N`;
that also sets a wallclock timeout of `N + 150` seconds.

To continue an interrupted batch, repeat its configuration, task selection, seed
and `--save-to` name with `--resume`. Completed task/trial pairs are read from
the checkpoint and skipped; unfinished pairs start fresh isolated calls. This
resumes the batch, not an interrupted voice conversation.

For ordinary CLI use, `run_hpc.sh run` accepts all realbench arguments. The JSON config
contains the Qwen choices; configure evaluator LLM credentials separately or use
the smoke helper to load the existing judge service privately. Repeat the same
selected tasks and seed when comparing speech conditions.

```bash
integrations/qwen_audio_agent/run_hpc.sh view --file data/simulations/<run-name>
```

Every business MCP request becomes a normal REAL-Bench `ToolCall`. Only REAL-Bench executes it;
its exact `ToolMessage` is returned to the backend. Calls and results remain in
the standard tick trajectory for strict database replay and scoring. Native
delegation, permissions and task progress are diagnostic Gateway events, not
business tool calls. Only the actual user simulator's replies can approve work.

Per-call retries and hallucination retries are disabled for this provider.
Infrastructure failures remain failed trials instead of being replaced by a
successful retry. The bridge control connection is never reconnected or replayed. Recoverable
notifications from the original Agent stay diagnostic so its own recovery can
continue; explicitly blocked voice connections and broken control transport
still fail the trial.

## Timing and transcript interpretation

Media runs on the wall clock in 20 ms frames with 200 ms evaluation ticks by
default. Backend execution and MCP waiting never suspend audio transport.
The example permits 1200 s of queued output (about 9.6 MB of telephony audio).
This is queue capacity, not a conversation-duration limit; fast provider
generation and long replies do not prematurely exhaust a small queue. Playback remains
paced. Playback receipts reflect the capped audio actually delivered to the simulator,
including cancellation of buffered audio when Qwen requests it.

The observer transcribes **only played Agent audio**, using its complete silence
clock to locate speech segments. Gateway captions and backend results cannot disclose future speech to
the user simulator. Finalized ASR fragments and their audio timestamps are stored
as `recorded_audio` evidence; the observation setup is recorded in
`agent_system_metadata`. ASR finalization can delay the simulated user's semantic
reaction. It does not change the measured physical Agent playback timeline;
comparisons must use the same observer setup and report its latency.

The Gateway does not expose a complete billable usage ledger for both models.
Agent cost is therefore recorded as unknown, rather than zero; observer ASR and
user-simulator service charges are separate evaluation costs.

These are custom full-system evaluations. Do not label them official voice-v2
scores without separately validating its released frame, configuration and
submission requirements. Model task failures are valid observations, not adapter
test failures.

## Verification

```bash
python3 integrations/qwen_audio_agent/verify_platform.py
npm ci --ignore-scripts --prefix integrations/qwen_audio_agent
node --test integrations/qwen_audio_agent/test/*.test.mjs
PYTHONNOUSERSITE=True UV_FROZEN=1 uv run pytest tests/test_voice/test_audio_native/test_qwen_agent.py
```

The key-free contracts cover media during tool waiting, one-time execution,
playback capping and interruption, hidden future captions, isolated configuration,
protocol failure cleanup and MCP discovery. They do not measure model accuracy.

The build script additionally runs all image contracts under the actual platform
UID and required setup options after Docker build. These exercise the archived
Qwen GCP SDK/parser, official MCP client, native Qwen Code connectivity and a
complete Gateway → ACP → Qwen Code → MCP → spoken response flow with local
deterministic model endpoints. No model credentials or paid services are used
for these contracts.

The normal provider suite can explicitly include the complete system:

```bash
QWEN_AGENT_TEST_ENABLED=1 REALBENCH_QWEN_AGENT_CONFIG=/absolute/path/to/config.json \
  PYTHONNOUSERSITE=True UV_FROZEN=1 uv run pytest tests/test_voice/test_audio_native/test_provider_suite.py -k qwen_agent
```

Live provider tests and the real five-task smoke run require the configured
services and incur their normal API costs. Diagnostics for changing requirements,
denying approval and cancelling pending work should be reviewed separately from
the frozen task scores.

Real-service results and preserved attempts: [SMOKE_RESULTS.md](SMOKE_RESULTS.md).
