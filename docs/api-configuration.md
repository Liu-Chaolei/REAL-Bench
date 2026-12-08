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

直接使用 `realbench run` 时，`--api-config-dir` 配置评测侧的模拟用户、裁判和已播放音频转写。模拟用户 JSON 可以指定自己的目录。Qwen Adapter 的前后台连接由同一目录下的 `qw.env` 提供。

所有语音 Adapter 由评测侧使用同一份 `REALBENCH_ASR_*` 配置识别实际播放的 16 kHz 单声道音频。需要流式阶段热词时，在 `realbench.env` 中设置 `REALBENCH_ASR_MODEL=qwen-audio-3.1-asr-flash-streaming`，并使用 `--played-audio-asr-config examples/played-audio-asr.stage-hotwords.json`。

```bash
realbench metrics run data/results/RUN \
  --config examples/real-metrics.unified.yaml \
  --api-config-dir /path/to/config-directory
```

直接 run 使用同一个 Agent JSON 和 `--qwen-agent-config`。

## 模拟用户的后续请求

Gaia2 语音评测的公共用户配置适用于所有 Agent Provider。默认按题目文本交付后续请求。
把 `examples/user-simulation.gaia2.json` 中的 `dynamic_followup.enabled` 设为
`true`，可根据已发生的对话改写第二、三阶段的表达，同时保留题目要求。
`false` 使用题目文本。通过 `realbench run` 或语音 smoke 的
`--user-simulation-config /path/to/caller.json` 选择配置。

## Agent 选择

qw.env 示例：

```dotenv
QWEN_AUDIO_REALTIME_PROVIDER=${QWEN_AUDIO_PROVIDER}
QWEN_AUDIO_REALTIME_MODEL=${QWEN_AUDIO_MODEL}
QWEN_AUDIO_REALTIME_BASE_URL=${QWEN_AUDIO_BASE_URL}
DASHSCOPE_API_KEY=${QWEN_AUDIO_API_KEY}
GAIA2_BACKEND_MODEL=${QWEN_MODEL}
GAIA2_BACKEND_API_BASE=${QWEN_BASE_URL}
GAIA2_BACKEND_API_KEY=${QWEN_API_KEY}
GAIA2_BACKEND_REASONING_EFFORT=none
QWEN_S2S_REASONING_EFFORT=none
```

当前评测桥接使用 Qwen Code，启动适配器将 GAIA2_BACKEND_* 映射到 OPENAI_MODEL、OPENAI_BASE_URL、OPENAI_API_KEY 与 QWEN_CODE_REASONING_EFFORT。
`none` 关闭后台的思考模式，也用于可选的 Speech-to-Speech 前端。

## 用户与评分选择

realbench.env 示例：

```dotenv
REALBENCH_USER_MODEL=${DEEPSEEK_MODEL}
REALBENCH_USER_BASE_URL=${DEEPSEEK_BASE_URL}
REALBENCH_USER_API_KEY=${DEEPSEEK_API_KEY}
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

User模拟器的网络重试由项目层单独控制：

```dotenv
REALBENCH_USER_REQUEST_TIMEOUT_SECONDS=60
REALBENCH_USER_REQUEST_MAX_RETRIES=1
```

这两个设置仅用于`api_role=USER`的调用，不随USER连接继承到FOLLOWUP、USER_GROUNDING或其他独立角色。每份输入默认最多初次请求加一次重试，SDK及LiteLLM内部重试关闭；普通回复、插话/附和判断都使用此预算。`REALBENCH_USER_NUM_RETRIES`仍保留，供继承角色沿用原设置，对USER本身由上述独立策略优先。非零的LiteLLM全局默认重试会使USER在发请求前明确报配置错误，避免Responses内部悄悄叠加预算；不在并发调用之间切换该全局值。

重试只覆盖超时、连接、限流与选定临时服务错误，参数/认证错误不重发。429遵循有上限的Retry-After；超过10秒等待上限则停止本次局部重试。60秒是网络阶段超时，不是整轮严格墙钟截止。空回复、事实校验拒绝、结构纠正仍保留各自原恢复预算。语音上下文过期或任务停止会阻止尚未发送的重试；正在执行的同步HTTP请求仍需自行结束。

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
REALBENCH_TTS_MAX_CONCURRENCY=3
REALBENCH_TTS_VOICES_JSON='{"mamadou_diallo":"Brian_v3.1","priya_patil":"loongbella_v3.1"}'
```

Realtime、ASR、TTS 可以共用 Key，但地址、模型各自管理。ASR 地址由现有适配器转换成对应 HTTP 接口。语音模型必须符合所选适配器支持的协议。实验时序、采样、热词开关、音效继续通过运行 JSON/CLI 管理。

`REALBENCH_TTS_MAX_CONCURRENCY` 限制评测侧同时进行的 API TTS 合成，默认 **3**，设为 **0** 关闭。用户主语音和插话共用限制；同一 provider、端点和 model 的所有音色及 Key 共用一组名额，不假定不同 Key 对应独立账户额度。不同 provider、端点或模型分别计数。这是并发限制，不是每秒请求数限制，也不控制被测 Agent 容器内部的语音服务或 SAASR 本地背景渲染。

多个 worker 通过共享文件锁协调，默认目录为 `REALBENCH_DATA_DIR/.tts-concurrency`；未指定 `REALBENCH_DATA_DIR` 时使用项目 `data/`。若 worker 使用不同数据目录，可在同一配置中设置 `REALBENCH_TTS_CONCURRENCY_DIR`，让它们指向同一个共享目录。多机需要共享同一物理目录，且文件系统支持跨主机 `flock`；互不共享的本地目录不能提供跨机器限制。运行期间不要删除锁文件。

名额只在合成调用期间占用，失败和异常退出会释放；重试退避期间不占名额，重试时重新排队。进程被杀后由系统释放锁，无需猜测过期租约。若两个运行对同一组配置了不同上限，调整只在该组没有进行中的调用时生效，避免扩容绕过当前限制；同一批 worker 应使用相同配置。

排队不改写对话时间或提前播放回复；等待计入实际生成延迟。TTS 请求自身的网络超时在拿到名额后开始。直接使用 provider JSON 配置时，对应字段为 `max_concurrency` 和可选 `concurrency_dir`；它们随 user 配置序列化到 worker。旧配置不含新字段时使用默认3。

## 快照与记录

同一进程按规范化目录复用配置快照；编辑文件后重启对应运行生效。Key 只在调用时以私有参数传给客户端，不进入 JSON、结果或新模式的命令行参数。Agent 容器仅获得其需要的连接设置。

结果记录实际模型、非敏感地址、协议、参数、角色与 Key 引用名。诊断缓存标识反映模型与协议变化，单纯轮换 Key 不改变模型身份。历史配置快照可在没有私有文件的机器上读取；重新调用模型时仍需要相应私有配置。

默认 USER 引用 DEEPSEEK_MODEL（deepseek-flash），JUDGE 引用 QWEN_MODEL（qwen3.8-flash）。Reply Judge、诊断和复审默认继承 JUDGE，独立 Intent 的三个阶段使用对应的 INTENT_* 角色。文本 Agent 与 Qwen Code 后台共同读取 config/qw.env。
