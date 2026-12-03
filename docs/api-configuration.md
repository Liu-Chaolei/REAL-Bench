# 当前链路的 API 配置

当前 Gaia2 + Qwen Audio Agent 与独立评分支持三文件配置。默认读取仓库 `config/` 目录下的三个文件，路径不受启动工作目录影响。

| 文件 | 用途 |
| --- | --- |
| `config.env` | 供应商的 Key、Base URL、原始模型名 |
| `qw.env` | 被测 Agent 前后台的连接选择 |
| `realbench.env` | 用户、用户侧 ASR/TTS 与评分的连接选择 |

`config/config.env` 保存供应商连接；`config/qw.env` 选择 Agent 前后台；`config/realbench.env` 选择 Caller、裁判和诊断角色。角色文件中的 Key 使用变量引用。

## 启动

```bash
integrations/qwen_audio_agent/run_hpc.sh smoke \
  --domain gaia2 \
  --config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config /path/to/saasr.json \
  --metrics-config examples/real-metrics.unified.yaml \
  --num-tasks 1
```

Gaia2 smoke 默认使用统一的 Agent 配置。运行样例保存镜像、并发、时序、热词和评分开关，模型连接由三个 env 文件提供。

指定另一目录时，向当前 run/smoke、metrics run 或 evaluate-trajs 的具体子命令传入 `--api-config-dir /path/to/config-directory`。JSON/YAML 也支持 `api_config_dir`。目录覆盖在文件解析前生效。

直接使用 `tau2 run` 时，`--api-config-dir` 配置评测侧的模拟用户、裁判和已播放音频转写。模拟用户 JSON 可以指定自己的目录。Qwen Adapter 的前后台连接由同一目录下的 `qw.env` 提供。

所有语音 Adapter 由评测侧使用同一份 `REALBENCH_ASR_*` 配置识别实际播放的 16 kHz 单声道音频。需要流式阶段热词时，在 `realbench.env` 中设置 `REALBENCH_ASR_MODEL=qwen-audio-3.1-asr-flash-streaming`，并使用 `--played-audio-asr-config examples/played-audio-asr.stage-hotwords.json`。

```bash
tau2 metrics run data/results/RUN \
  --config examples/real-metrics.unified.yaml \
  --api-config-dir /path/to/config-directory
```

直接 run 使用同一个 Agent JSON 和 `--qwen-agent-config`。

## 模拟用户的后续请求

Gaia2 语音评测的公共用户配置适用于所有 Agent Provider。默认按题目文本交付后续请求。
把 `examples/user-simulation.gaia2.json` 中的 `dynamic_followup.enabled` 设为
`true`，可根据已发生的对话改写第二、三阶段的表达，同时保留题目要求。
`false` 使用题目文本。通过 `tau2 run` 或语音 smoke 的
`--user-simulation-config /path/to/caller.json` 选择配置。

## Agent 选择

qw.env 示例：

```dotenv
QWEN_AUDIO_REALTIME_PROVIDER=${QWEN_AUDIO_PROVIDER}
QWEN_AUDIO_REALTIME_MODEL=${QWEN_AUDIO_MODEL}
QWEN_AUDIO_REALTIME_BASE_URL=${QWEN_AUDIO_BASE_URL}
DASHSCOPE_API_KEY=${QWEN_AUDIO_API_KEY}
GAIA2_BACKEND_MODEL=${DEEPSEEK_MODEL}
GAIA2_BACKEND_API_BASE=${DEEPSEEK_BASE_URL}
GAIA2_BACKEND_API_KEY=${DEEPSEEK_API_KEY}
GAIA2_BACKEND_REASONING_EFFORT=none
QWEN_S2S_REASONING_EFFORT=none
```

当前评测桥接使用 Qwen Code，启动适配器将 GAIA2_BACKEND_* 映射到 OPENAI_MODEL、OPENAI_BASE_URL、OPENAI_API_KEY 与 QWEN_CODE_REASONING_EFFORT。
`none` 关闭 DeepSeek 后台的思考模式，也用于可选的 Speech-to-Speech 前端。

## 用户与评分选择

realbench.env 示例：

```dotenv
REALBENCH_USER_MODEL=${QWEN_MODEL}
REALBENCH_USER_BASE_URL=${QWEN_BASE_URL}
REALBENCH_USER_API_KEY=${QWEN_API_KEY}
REALBENCH_USER_API=chat
REALBENCH_USER_ENABLE_THINKING=false

REALBENCH_JUDGE_MODEL=${QWEN_MODEL}
REALBENCH_JUDGE_BASE_URL=${QWEN_BASE_URL}
REALBENCH_JUDGE_API_KEY=${QWEN_API_KEY}
REALBENCH_JUDGE_API=chat
REALBENCH_JUDGE_ENABLE_THINKING=false
```

模型保存原始名称。API 只接受 chat 或 responses，由适配层添加 LiteLLM 前缀。调用参数可用 REASONING_EFFORT、TEMPERATURE、MAX_TOKENS、NUM_RETRIES、TIMEOUT_SECONDS，未设置的参数不发送。
Qwen Chat 的 `ENABLE_THINKING=false` 随角色参数继承，并优先于 `REASONING_EFFORT`。

| 默认角色 | 继承它的角色 |
| --- | --- |
| USER | USER_DECISION、USER_GROUNDING、FOLLOWUP、HIDDEN_INTENT、ASR_HOTWORDS、ACTIVE_REQUEST |
| JUDGE | INTENT_GT、INTENT_PREDICTION、INTENT_EVALUATION、EXECUTION、STATE_INTERACTION、FEEDBACK_NUGGETS、FEEDBACK_ALIGNMENT、REPLY_JUDGE、REVIEW |

单独更换执行裁判时，完整填写 REALBENCH_EXECUTION_MODEL、BASE_URL、API_KEY、API 四项。仅更改参数则可以只填写，例如 `REALBENCH_USER_DECISION_TEMPERATURE=0.2`。继承不修改父角色。

`--judge-from-user-llm` 在新 run/smoke 模式下使诊断裁判与后台回复裁判复用 USER；它不会修改 Agent 后台。独立评分 YAML 如需同样行为，可设置 `api_judge_role: USER`。

独立 IntentConfig 可以设置 api_config_dir，三个阶段映射到相同的 INTENT_* 角色，连接由 `config/realbench.env` 提供。

## 语音

```dotenv
REALBENCH_ASR_PROVIDER=qwen
REALBENCH_ASR_MODEL=qwen-audio-3.1-asr-flash
REALBENCH_ASR_BASE_URL=${QWEN_AUDIO_BASE_URL}
REALBENCH_ASR_API_KEY=${QWEN_AUDIO_API_KEY}
REALBENCH_TTS_PROVIDER=qwen
REALBENCH_TTS_MODEL=qwen-audio-3.1-tts-flash
REALBENCH_TTS_BASE_URL=https://dashscope.aliyuncs.com
REALBENCH_TTS_API_KEY=${QWEN_AUDIO_API_KEY}
REALBENCH_TTS_VOICE=loongbella_v3.1
REALBENCH_TTS_VOICES_JSON='{"mamadou_diallo":"Brian_v3.1","priya_patil":"loongbella_v3.1"}'
```

Realtime、ASR、TTS 可以共用 Key，但地址、模型各自管理。ASR 地址由现有适配器转换成对应 HTTP 接口。语音模型必须符合所选适配器支持的协议。实验时序、采样、热词开关、音效继续通过运行 JSON/CLI 管理。

## 快照与记录

同一进程按规范化目录复用配置快照；编辑文件后重启对应运行生效。Key 只在调用时以私有参数传给客户端，不进入 JSON、结果或新模式的命令行参数。Agent 容器仅获得其需要的连接设置。

结果记录实际模型、非敏感地址、协议、参数、角色与 Key 引用名。诊断缓存标识反映模型与协议变化，单纯轮换 Key 不改变模型身份。历史配置快照可在没有私有文件的机器上读取；重新调用模型时仍需要相应私有配置。

当前 USER 和 JUDGE 均引用 QWEN_MODEL（qwen3.8-flash）。Reply Judge、诊断和复审默认继承 JUDGE；独立 Intent 的三个阶段也使用对应 INTENT_* 角色。文本 Agent 与 Qwen Code 后台共同读取 config/qw.env。
