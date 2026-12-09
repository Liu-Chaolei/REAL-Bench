# Gaia2 tasks in REAL-Bench

> Gaia2 整题评分使用 `ENV_ASSERTION`。必要信息覆盖由 conciseness 的 `required_coverage` 评价，后台回复随后台任务评分记录。当前指标见 [metrics-inventory.md](metrics-inventory.md)。

The `gaia2` domain runs 800 core Gaia2 scenarios and 200 request variants through
the ordinary REAL-Bench task loader, environment, user simulator, audio adapter,
orchestrator and evaluator. The complete local population contains 1,000 tasks;
fixed async variants have been removed. Async interaction is generated at runtime
through `active_metrics.persistent_task`, independently of dataset task count;
the original Parquet import contains 800.
An additional delta dataset exposes 100 AddTask, 50 Modify and 50 Cancel variants
through independent splits, bringing the loaded `all` split to 1,200 when present.
The canonical `tasks.json` retains 1,000 records. See the
[data layout and commands](../data/realbench/domains/gaia2/README.md).
It supports the existing Qwen Audio Agent integration in English, including
parallel calls with independent containers, tool state and scene clocks.
REAL-Bench orchestrates the conversation and runs the Meta Gaia2 verifier over
its execution journal. Qwen runs in its own isolated container.

## User role

Gaia2 text and voice users use `gaia2-neutral-user-v5-semantic-wait`. The
simulated user delegates the current task to an AI agent, following ARE's default
user-proxy role. The builders select domain-owned guidelines and a neutral voice reminder;
the service-customer persona and its escalation language are not injected.
Language, grammatical gender, verbosity, spelling guidance and the existing
task-information boundaries are retained. Voice identity and timing parameters
continue to come from the selected voice configuration.

This role adds no application-access knowledge or blanket permissions, and does
not instruct the user to guide the agent's tool use. Existing stage transitions,
dynamic follow-ups and scoring retain their own behavior. The prompt is selected
at construction without new runtime checks or model calls. The role version is
included in the saved user guidelines; historical runs retain their old prompts.
The active caller configuration is recorded with each run's binding metadata.

## Task structure

The local canonical data now combines each original question and its two request
continuations in `data/realbench/domains/gaia2/tasks.json`, retaining the 800 original
task IDs. The additional `mind_change` and `repetition` categories each contain
100 tasks. They rewrite one request while preserving the original final objective,
reference execution and scoring. `base` selects 800 core tasks. The `all` split
combines the 1,000 main tasks and 200 interaction variants.
Each private `scenario.stages` entry holds the request, event index,
evidence, outcome checks and criteria; operations remain in `scenario.events`.
Publish task and resource digests with verification reports.

**Continuous runtime:** multi-stage tasks use the ordinary REAL-Bench caller STOP signal
and the caller out-of-scope signal as the same stage-advance control. The first
two such signals release the next request through the existing TTS/audio path;
the signal on the final stage ends the call. One Qwen session, application state
and scene clock persist across the three requests. Agent STOP and infrastructure
failures retain their terminal handling.

The environment assertion grades the final business state after the call ends.
Results include the assertion verdict and stage delivery log. The conciseness diagnostic checks required
feedback coverage. See the [current metrics inventory](metrics-inventory.md).

Use `realbench gaia2 verify --reference --workers 16 --seal` for explicit release
verification. The command updates the published file digests and prints its report.

## Prepare data

Install Python 3.12 with the `gaia2`, `voice` and `dev` extras. Keep `UV_FROZEN=1`
for ordinary commands. Optional Gaia2 dependencies are imported lazily so core
domains remain usable without them.

```bash
UV_FROZEN=1 uv sync --extra gaia2 --extra voice --extra dev
```

Obtain the original Parquet configurations and the separate
[`gaia2_filesystem` resource dataset](https://huggingface.co/datasets/meta-agents-research-environments/gaia2_filesystem).
The resource root must contain `demo_filesystem/`. Download it completely before
starting evaluation; the importer never substitutes empty content for a missing
required resource.

The pinned resource provenance is recorded in
[`resources.source.json`](../data/realbench/domains/gaia2/resources.source.json).
Four attachments referenced by source snapshots are absent from that published
filesystem revision. This import supplements them from the public
`bytebiss/gaia-attachments` mirror, verifying every byte against the original
`gaia-benchmark/GAIA` Git/LFS identity. The exact revisions, download paths,
original identities and destination paths are in the `supplemental` section of the resource source file.
The filename containing ` (1)` is restored from the matching original JPEG.
When recreating resources, preserve those destination paths and verify the
recorded hashes before sealing. Assets are local inputs and are not committed.

```bash
realbench gaia2 import --source /path/to/gaia2 --assets /path/to/gaia2_filesystem --output /path/to/converted-gaia2
realbench gaia2 verify --data /path/to/converted-gaia2 --reference --workers 8 --seal
realbench check-data
```

Import converts the five configurations deterministically, preserves source IDs,
deduplicates application snapshots, validates typed arguments and dependencies,
and writes a standalone import to the specified output directory.
An original import's `base` contains all 800 tasks; `search`, `execution`,
`ambiguity`, `adaptability` and `time` contain 160 each. The published task set
contains 1,000 tasks and `mind_change` and `repetition` contain
100 each; the original category membership is preserved. `mini` and `demo` are
not added to the core population. The installed release contains the current English pack and benchmark selections.

Reference verification invokes the same application operations as live tools,
checks their resulting business state, and strictly replays every complete
journal. It makes no model calls. Sealing records the runtime, resource and task
hashes for that verification. Ordinary runs load the selected task and snapshot
directly and open resources as tools need them. Import changed task definitions
into a new output directory to preserve a sealed import; the
`--replace-incomplete` option only replaces an unsealed conversion.

## Run the complete Qwen Audio Agent

Build the integration image with the updated bridge. The source checkout must be
clean; the builder archives it without modifying Qwen's source or configuration.

```bash
python integrations/qwen_audio_agent/build_image.py /path/to/qwen-audio-agent \
  --tag realbench-qwen-agent:local
```

Use `integrations/qwen_audio_agent/config.gaia2.unified.json` as the configuration
template. The image declares the Gaia2 domain capability. Agent connections
come from `config/qw.env` and evaluator connections come from `config/realbench.env`.

The simulated caller independently hears the Agent through Qwen ASR with
automatically prepared per-task hotwords. Its source material is the initial
user request and personal application entities; scoring answers and reference
actions are excluded. See the
[listener ASR guide](../integrations/qwen_audio_agent/USER_ASR_HOTWORDS.md).

```bash
realbench run --benchmark none --domain gaia2 --language en \
  --audio-native --audio-native-provider qwen_agent \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config /path/to/saasr.json \
  --max-concurrency 5 --task-split-name base --num-tasks 5 \
  --max-steps-seconds 1200 \
  --save-to gaia2-search-example --verbose-logs --audio-taps
```

On this HPC host, the existing launcher supplies the native audio library path.
Its smoke helper additionally resolves the existing private user/judge profiles;
it launches the same `realbench run` command for Gaia2:

```bash
integrations/qwen_audio_agent/run_hpc.sh smoke --domain gaia2 \
  --config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config /path/to/saasr.json \
  --task-ids <source-id> --max-seconds 1200 --max-concurrency 5 \
  --seed 300 --save-to gaia2-smoke-example
```

The ordinary run's timeout settings remain authoritative. The smoke helper's
`--max-seconds 0` explicitly disables its conversation and wall-clock limits.
Neither path automatically retries a failed call. Results use the existing
`data/simulations/` layout and `realbench view`.

## Interaction, time and reward

SAASR renders the original initial request verbatim into the caller's configured scene. Later replies use the same REAL-Bench listening, generation,
interruption and playback logic. The caller receives only original/released user
facts, permitted self-information and actually heard agent speech. Free replies
are checked for invented facts and task changes before synthesis. A violation is
reported as a user-simulator error, separately from a valid agent task failure.
The caller may refer to agent-reported observations and ask for status, timing
or help with the same request; these do not create new personal preferences.
Infrastructure and user-simulator errors are counted separately and excluded
from agent accuracy and pass^k metrics; ordinary agent failures still count.
The scenario with two source user messages releases the second only after the
corresponding clarification is delivered. Its contents are not included early in
the user prompt.

Grounding checks only unsupported personal facts/preferences and material changes
to the requested business objective. Requests to review a draft, correct known
details, ask for status or give conditional approval are permitted. Procedural
consistency and task completion remain the responsibility of the ordinary
conversation and task evaluators.

A shared scenario clock starts with initial input delivery, excludes setup, and
advances at real speed during inference, TTS, audio playback and tool waits.
Source user events bind when their utterance starts arriving at the agent; the
completed or interrupted speech is recorded separately. Prepared TTS is not
treated as delivered input.
Known application events run from their declared dependencies and delays.
Generated entity references bind to actual operation returns. Notification waits
are bounded to 60 seconds per call; longer monitoring repeats this shared tool.
Configure the Qwen MCP timeout above that bound plus five seconds.
Notification waits
use the common asynchronous tool executor, so audio ticks continue. The system
records operation start/completion, external effects, actual speech evidence and
semantic speech-anchor decisions. Causal speech matching uses the configured REAL-Bench
communication judge asynchronously; replay uses its recorded decisions without
calling a model again.
Replay restores notification arrivals and reproduces exactly the batch consumed
by each wait, preserving updates that arrived after that wait returned.

## Environment assertion scoring

`realbench run` uses `ENV_ASSERTION` for Gaia2 text and voice. It replays the
execution journal and evaluates the final business state. For a read-only task,
this checks that the business state matches the reference outcome. The
conciseness diagnostic measures required information in the reply.

The result is saved under `reward_info.reward_breakdown.ENV_ASSERTION` with
details in `reward_info.env_assertions`. Both `avg_reward` and `pass^k` use the
assertion score. Open saved results to view their recorded scores, or run
`realbench evaluate-trajs RESULTS --output-dir RESCORED` to re-grade them.

Semantic comparisons of persisted text use the configured reply judge. Use
`--judge-from-user-llm` to select the configured user model connection for
judging. Provider failures are recorded as scoring errors.

## Validation

The Gaia2 manifest records the published file digests. The offline verification
command prints the reference replay report.

```bash
make test-gaia2
make test
make test-voice
make check-all
```

Live voice/provider tests retain their existing explicit gates. Dataset reference
verification and the default tests do not measure model accuracy. A live acceptance
sample must record its source IDs, seed, audio configuration and all attempted
outcomes; infrastructure or simulator errors must not be presented as model
task-completion failures.

The application methods are adapted from Meta ARE 1.2.0 under its MIT license;
the vendored directory includes the license and upstream file hashes. Task data
is attributed to the [Meta Gaia2 dataset](https://huggingface.co/datasets/meta-agents-research-environments/gaia2),
whose dataset card states CC BY 4.0 and describes the source data's provenance.
