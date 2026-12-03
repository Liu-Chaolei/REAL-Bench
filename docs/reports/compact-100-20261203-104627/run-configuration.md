# Compact 100 题运行配置

运行名为 `compact-100-stage-hotwords-4c-20261203-024819`，2026 年 12 月 3 日启动。运行参数以保存的结果和启动日志为准，Agent 前后端以逐题轨迹中的 `agent_system_metadata` 为准。评分侧通过本轮使用的 YAML 和当前 API 配置核对。 [结果与运行元数据](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/results.json) · [Agent 运行快照](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/qwen_agent_config.json) · [逐题元数据样例](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/simulations/4bef78d1-f8e0-4453-a817-fb53847c9cf5.json)

## 题集与运行参数

| 项目 | 生效值 |
| --- | --- |
| Domain 与语言 | `gaia2`，英语 `en` |
| 题集选择 | 从 Compact 场景 manifest 显式传入 100 个 task ID，`--task-split-name all`，`--benchmark none` |
| 题型 | 70 道基础题，30 道交互变体。变体包括改意 8 道、加任务 8 道、重复 7 道、修改 4 道、取消 3 道 |
| 场景类别 | execution 35、search 32、ambiguity 22、time 9、adaptability 2 |
| 试验与并发 | 每题 1 次，任务并发上限 4，任务自动重试 0 次 |
| 随机种子 | 启动 seed 为 300，已保存试验的 seed 为 626729 |
| 对话与步长 | Full duplex，0.2 秒每 tick，单题最多 6,000 ticks，对应 1,200 秒模拟时间 |
| 墙钟与错误上限 | 启动器传入 `--timeout 1350` 秒，`max_errors=10` |
| 运行记录 | 启用 verbose 日志与 audio taps。逐题保存轨迹、音频及诊断证据 |

结果中的 100 个 task ID 已与 manifest 核对一致。manifest 记录的任务列表 SHA-256 为 `807329d02ff7c71331de151acdddd7fea31279f9f4621bc35aa7221ed3e4a802`。 [题集 manifest](../../../integrations/saasr/scenes/compact/manifest.json) · [批量启动脚本](../../../scripts/run_compact_100.sh) · [启动器默认值与参数展开](../../../integrations/qwen_audio_agent/smoke.py)

## Agent、用户模拟器与语音链路

| 环节 | 配置 |
| --- | --- |
| 被测 Agent | `discrete_time_audio_native_agent`，provider `qwen_agent`，适配器模型名 `qwen-audio-agent` |
| Agent 语音前端 | DashScope `qwen-audio-3.1-realtime-flash`。使用场景时钟，时间工具为 `System__get_current_time` |
| Agent 工具后端 | `deepseek-flash`，Qwen 协议，`backend_reasoning_effort=none` |
| Agent 容器 | `docker.v2.aispeech.com/sjtu/sjtu_yukai-tau-qwen-agent:0.5.4-scenario-clock`。启动超时 180 秒，工具超时 120 秒，音频缓冲上限 1,200 秒 |
| 用户模拟器 | `voice_streaming_user_simulator` v1.10。用户生成与决策均用 DashScope 兼容 Chat API 的 `qwen3.8-flash`，`enable_thinking=false`、`num_retries=0`。动态 follow-up 和用户 watchdog 均关闭 |
| 用户侧独立 TTS | `qwen-audio-3.1-tts-flash`，英语 16 kHz，请求超时 60 秒。默认 `loongbella_v3.1`，`mamadou_diallo` 映射到 `Brian_v3.1`，`priya_patil` 映射到 `loongbella_v3.1` |
| 用户连续场景渲染 | `saasr-continuous-v2`，Compact 场景索引，场景包要求 `Qwen/Qwen3-TTS-12Hz-1.7B-Base`。1 个 Docker worker，宿主 GPU 7 映射为容器内 `cuda:0`。配置了 `data/saasr/prepared`，请求和准备超时分别为 120 和 3,600 秒 |
| 音频时序 | PCM 16 kHz，电话通道 8 kHz，Agent 回放 24 kHz。`realtime_generation=false` 控制 SAASR 等待首段音频的方式，`send_audio_instant=false` |
| 轮次与插话 | 对方结束后等待 1 秒，自身回复间隔阈值 5 秒。被打断与打断对方的让话阈值分别为 1 秒和 5 秒，插话检查间隔 2 秒。音频整合窗口 0.5 秒，静音标注阈值 4 秒，backchannel 采用 LLM 策略 |

逐题样例记录的 Agent 镜像 ID 为 `sha256:7c5e2dcc44b8bc0004947d9992ec4ad3d1e3d35491ecd738a7da41d2003da59b`，Qwen Code 为 `0.26.0`，Agent 源码 revision 为 `02426d53050d3e7be59d45e5b4646e3c4e7c0dd9`。SAASR 保存的模型 SHA-256 为 `512d07a23275e3bf60913f7646e16748d5101e4af0865857c8349c648f19d58d`。 [Agent 配置](../../../integrations/qwen_audio_agent/config.gaia2.unified.json) · [SAASR 配置](../../../integrations/saasr/runtime.local.json) · [运行元数据](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/results.json)

### Agent 回放转写

- 用户模拟器听到的 Agent 回放由独立 observer 转写，轨迹标记 `transcript_origin=recorded_audio`。本轮模型是 `qwen-audio-3.1-asr-flash`，通过 DashScope HTTP 分段识别。分段阈值 4 秒，静音阈值 0.6 秒，语音 RMS 阈值 80。配置中的 `asr_append_seconds=2.0` 由流式实现读取。 [回放 observer](../../../src/tau2/voice/transcription/played_audio/observer.py) · [分段实现](../../../src/tau2/voice/transcription/played_audio/qwen.py)
- ASR 热词启用 `gaia2_stage_gt`，目录为 `data/gaia2_stage_hotwords/v2`，配置权重 50，词表上限 2,000。词表随任务阶段累计启用，目录 manifest 记录了 `first-50-cumulative-v1` 和溢出权重 5。 [ASR 热词配置](../../../examples/played-audio-asr.stage-hotwords.json) · [热词目录 manifest](../../../data/gaia2_stage_hotwords/v2/manifest.json)
- 启用对已回放音频的 ASR 复核。缓冲 60 秒，单段复核最长 20 秒，前后文参数 2 秒，复核超时 15 秒。 [运行元数据](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/results.json)

## 评分与诊断

| 项目 | 配置 |
| --- | --- |
| 任务评分 | 逐题保存 Gaia2 outcome reward，样例评分版本为 `tau-outcome-grading-v4`。运行选择的 communication scoring 为 `scorer` 与 `judge` |
| Pass@1 | 每题 1 次，reward 在 1 的 \(10^{-6}\) 容差内记为通过。分母为有分且可计分的试验，排除 `infrastructure_error`、`user_error`、`pending`、`failed` 与缺少 reward 的记录 |
| 诊断指标 | `intent`、`execution`、`voice`、`state_interaction`、`conciseness`。自动评分开启，状态 sidecar 使用 `online_full` |
| Judge | 当前本地解析的 `REPLY_JUDGE`、intent、execution、state interaction 和反馈相关角色均走 `qwen3.8-flash` Chat API，关闭 thinking，API 配置重试 0 次 |
| 诊断预算 | `concurrency=2`，每次试验共享请求预算 96 次，state interaction 独立于此请求上限。诊断配置超时 300 秒，文本上限 200,000 字符 |
| 简洁度校准 | `examples/calibration/concise-feedback.en-v1.json` |

Pass@1 直接从 outcome reward 计算。诊断结果随证据单独保存。用户侧和 judge 的角色配置来自 `config/realbench.env`，Agent 的前后端角色配置来自 `config/qw.env`。 [诊断 YAML](../../../examples/real-metrics.unified.yaml) · [诊断配置定义](../../../src/tau2/diagnostics/config.py) · [Pass@1 实现](../../../src/tau2/metrics/agent_metrics.py)

## 启动与续跑记录

- `02:48` 首次启动。该次日志最后显示 `1/100 complete`。 [首次启动日志](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819.launcher.log)
- `02:55:39` 第一次续跑。checkpoint 校验报告 8 道 `addtask_v1` 的任务定义变更，退出。 [第一次续跑日志](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819.resume-20261203-025539.launcher.log)
- `02:58:36` 第二次续跑。日志记录 `Resuming run from 0 runs. 100 runs remaining.`，当前结果来自这次从零继续的运行。时间均为 UTC+08:00。 [第二次续跑日志](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819.resume-20261203-025836.launcher.log)

从仓库根目录用新的运行名启动同一套配置。

```bash
MAX_CONCURRENCY=4 bash scripts/run_compact_100.sh
```

结果记录的仓库 commit 是 `40e06941c05eea86f31af4151a9be3462cad04a3`。运行时工作区含未提交改动，启动入口和本地配置也参与决定实际行为，单凭 commit 无法还原本轮全部源码与参数。 [运行元数据](../../../data/results/compact-100-stage-hotwords-4c-20261203-024819/results.json) · [同批运行早期结果快照](README.md)
