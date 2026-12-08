# 为 REAL-Bench 新增语音 Agent provider

本指南以仓库中已接入的 **Qwen Audio Agent** 为例。它在 CLI 和运行配置中的 provider ID 是 `qwen_agent`，Python 实现位于 `src/realbench/adapters/qwen_audio_agent/`。从适配器注册到英语 Gaia2 单任务运行，均可对照现有代码和配置。

## 1. 确定接入接口

Qwen Audio Agent 每通电话启动一个独立容器，Adapter 通过 WebSocket 连接 bridge。`initialize` 消息携带会话 ID、业务 policy 和工具 schema，bridge 用 `ready` 确认协议版本并返回输入采样率。后续通过同一条连接传输音频、工具调用和播放回执。接入其他系统时，先确认这些接口，以及出入音频的编码、采样率、声道数和分包要求。 [Qwen 会话握手](qwen_audio_agent/provider.py#L104) · [部署说明](../../../integrations/qwen_audio_agent/README.md)

| 待测系统 | 参考实现 |
| --- | --- |
| 实时语音 API，可以直接配置会话提示词和 tools | [OpenAI Realtime](openai/discrete_time_adapter.py) |
| 托管语音 Agent，接入端通过 WebRTC 拨入，提示词由服务端预配置 | [Avartha Pipecat](avartha_pipecat/README.md) |

`runner/build.py` 从 Gaia2 环境取得公开 policy 和工具定义，由 `DiscreteTimeAudioNativeAgent` 将它们传给 Adapter。用户模拟、任务数据、隐藏意图、工具执行和评分归评测侧管理。Adapter 接收公开业务输入，转发待测系统提出的工具调用。 [Agent 构建](../runner/build.py) · [公共 Agent](../agent/discrete_time_audio_native_agent.py)

## 2. 实现 Adapter

在 `src/realbench/adapters/` 下为新 provider 建立独立目录，放置 Adapter 和服务客户端。Qwen Audio Agent 按以下职责组织代码。需要镜像、启动脚本或 bridge 的接入可以参照 `integrations/qwen_audio_agent/`。

| Qwen Audio Agent 文件 | 职责 |
| --- | --- |
| [adapter.py](qwen_audio_agent/adapter.py) | 实现 `DiscreteTimeAdapter`，处理 tick、音频、工具回传和中断。 |
| [provider.py](qwen_audio_agent/provider.py) | 管理 WebSocket 握手、消息收发和连接关闭。 |
| [runtime.py](qwen_audio_agent/runtime.py) | 启动和清理每通电话使用的容器。 |
| [config.py](qwen_audio_agent/config.py) · [factory.py](qwen_audio_agent/factory.py) | 校验专用配置，声明媒体能力，构造每次通话的 Adapter。 |
| [events.py](qwen_audio_agent/events.py) · [evidence.py](qwen_audio_agent/evidence.py) | 将原生后台事件映射到评测侧的证据接口。 |

### 会话与 tick

`DiscreteTimeQwenAgentAdapter` 继承 `realbench.adapters.base.DiscreteTimeAdapter`，并用 `super().__init__()` 初始化共享媒体状态。构造时保存配置和客户端，`connect()` 才启动后台循环、网络会话和容器。新 provider 也应按通话构造独立实例，在连接阶段获取外部资源。 [Qwen 构造与连接](qwen_audio_agent/adapter.py#L18) · [公共基类](base.py)

| 方法或属性 | Adapter 的职责 |
| --- | --- |
| `connect(system_prompt, tools, vad_config, modality)` | 建立会话并配置协议支持的提示词、工具、音频和 VAD。服务端使用托管配置时，在 provider README 记录配置位置和生效条件。 |
| `is_connected` | 返回会话和相关后台循环的连接状态。 |
| `run_tick(user_audio, tick_number)` | 用 `BackgroundAsyncLoop` 等现有方式桥接到基类 `_async_run_tick()`，返回 `TickResult`。 |
| `_execute_tick(user_audio, tick_number, result, tick_start)` | 按协议转换并发送本 tick 的输入，使用 `_start_media_receiver()` 持续收取事件，再由 `_process_event()` 写入共享结果。 |
| `_send_tool_result(call_id, result, request_response, is_error)` | 把工具结果编码为服务端协议，保留调用 ID，并按协议处理错误和继续生成。基类负责排队、按顺序发送和送达记录。 |
| `disconnect()` | 释放连接、后台循环及本次会话拥有的资源，清理缓冲和计数，使失败后清理及重新连接可用。 |

Qwen 的 `run_tick()` 在后台循环调用 `_async_run_tick()`，再根据实际播放进度发送回执。其他 provider 按协议需要实现回执或 VAD 参数。类上声明 `vad_config_type` 时，公共 Agent 会在缺省时构造该配置。 [Qwen tick 实现](qwen_audio_agent/adapter.py#L147) · [VAD 配置初始化](../agent/discrete_time_audio_native_agent.py#L260)

### 音频、事件和工具调用

- **输入音频。** Qwen 声明 16 kHz 单声道 PCM16 输入。`_execute_tick()` 先用 `StreamingPcm16Converter` 转到 bridge 协商的 16 或 24 kHz，再调用 `_send_audio_chunked()`，以 `input_audio` 消息发送。传入 `pcm_sample_rate` 使默认 20 ms 分包按实际采样率计算。新 provider 按自己的协议选择接口格式和分包方式，只接受实时输入的传输可声明 `requires_realtime_input = True`。 [Qwen 输入协商](qwen_audio_agent/adapter.py#L138) · [Qwen 分包发送](qwen_audio_agent/adapter.py#L172) · [公共分包逻辑](base.py#L649)
- **输出音频和播放。** Qwen 将 bridge 的 `audio` 事件转换为配置指定的 PCM16 播放格式，缺省 24 kHz，并把 `(bytes, response_id)` 加入 `TickResult.agent_audio_chunks`。公共播放队列按时钟生成实际呈现的音频和时间线。出入音频格式不同时，按输出格式初始化播放队列和每 tick 的字节数。 [Qwen 播放格式](qwen_audio_agent/adapter.py#L40) · [公共媒体事件](base.py#L497)
- **打断。** Qwen 将 bridge 的 `clear` 映射到 `_cancel_playback()`，按 `response_id` 取消待播放音频，并丢弃同一响应的迟到块。`audio_done` 记录服务端音频流结束，`playback.ended` 等到样本实际播完才回传。新协议可按实测事件映射 `vad_events`，并复用公共播放时钟实现截断。 [Qwen 事件映射](qwen_audio_agent/adapter.py#L208) · [播放回执](qwen_audio_agent/adapter.py#L297)
- **工具调用。** Qwen 将 bridge 发出的 `tool_call` 的 ID、名称和原始参数交给 `decode_tool_call()`，结果加入 `TickResult.tool_calls`。评测侧校验并执行工具，用原调用 ID 将结果排队。Qwen 的 `_send_tool_result()` 将 ID、内容和错误标志编码为 `tool_result` 回送 bridge。公共层负责在后续 tick 或结束通话时发送排队结果。 [工具解码及校验](../environment/execution.py) · [Qwen 结果编码](qwen_audio_agent/adapter.py#L160) · [结束通话流程](../agent/discrete_time_audio_native_agent.py#L846)
- **转写和用量。** Qwen 将生成的文本写入 `generated_text`，评测侧的 `PlaybackObserver` 识别用户实际听到的音频，包括打断前的片段。协议提供可靠用量时，Adapter 可用 `record_usage()` 记录 `UsageRecord`。 [Qwen 生成文本](qwen_audio_agent/adapter.py#L256) · [播放转写接入](../runner/build.py#L820)

## 3. 注册 provider 并接通运行配置

Qwen 在各个入口都使用 `qwen_agent`。添加 provider 时，将自己的 ID 和对应声明同步到这些位置。

| 位置 | Qwen 的声明及用途 |
| --- | --- |
| [adapters/registry.py](registry.py#L31) | `_ADAPTER_CLASSES` 登记 `"qwen_agent": ("qwen_audio_agent.adapter", "DiscreteTimeQwenAgentAdapter")`。`get_adapter_class()` 按 provider 延迟导入，模块路径相对于 `realbench.adapters`。 |
| [config.py](../config.py#L359) | `DEFAULT_AUDIO_NATIVE_MODELS` 的值是 `DEFAULT_QWEN_AGENT_MODEL`，即 `qwen-audio-agent`。`AUDIO_NATIVE_PROVIDER_TYPES` 将该 provider 标为 `audio_native`，`DEFAULT_AUDIO_NATIVE_REASONING_EFFORT` 的值为 `None`。Qwen 内部的模型连接和推理由系统配置管理。 |
| [data_model/run_config.py](../data_model/run_config.py#L88) | `AudioNativeConfig.provider` 的 `Literal` 包含 `qwen_agent`，`validate_qwen_agent_config()` 校验该 provider 的专用配置。 |
| [agent/discrete_time_audio_native_agent.py](../agent/discrete_time_audio_native_agent.py#L91) | `AudioNativeProvider` 的 `Literal` 包含 `qwen_agent`，用于公共 Agent 的类型标注。 |
| [cli.py](../cli.py#L296) | `--audio-native-provider` 的 `choices` 包含 `qwen_agent`。CLI 缺省从 `DEFAULT_AUDIO_NATIVE_MODELS` 取值。 |

### 专用配置和工厂

Qwen 的 JSON 通过 `--qwen-agent-config` 载入，CLI 用 `QwenAgentConfig` 校验，再填入 `AudioNativeConfig.qwen_agent_config`。runner 先补齐公开的场景参数，`create_discrete_time_audio_native_agent()` 再把配置交给公共 Agent。公共 Agent 在首次需要 Adapter 时调用 `create_adapter()`。运行配置记录镜像、连接引用和超时等字段，客户端在启动时解析凭据。 [Qwen 运行 JSON](../../../integrations/qwen_audio_agent/config.gaia2.unified.json) · [CLI 解析](../cli.py#L683) · [Agent 工厂](../agent/discrete_time_audio_native_agent.py#L983) · [API 配置说明](../../../docs/api-configuration.md)

`_FACTORIES` 将 `qwen_agent` 映射到 `realbench.adapters.qwen_audio_agent.factory`。工厂的三个入口分别接入以下环节。 [工厂注册](registry.py#L58) · [Qwen 工厂](qwen_audio_agent/factory.py)

- `create(*, qwen_agent_config, **kwargs)` 构造独立的 `DiscreteTimeQwenAgentAdapter`。`create_adapter()` 在 `qwen_agent` 分支调用 `create_registered_adapter()`，并传入语言和 trace 路径等参数。 [Qwen 构造分支](registry.py#L155)
- `behavior(config, audio_format=None)` 返回 `AdapterBehavior`，声明 `input_audio_format`、`playback_audio_format` 和 `protocol_trace`。公共 Agent 在连接前读取格式，runner 在 `--verbose-logs` 下查询 trace 能力。这两个调用点都传入 Qwen 配置字段。 [连接前的格式选择](../agent/discrete_time_audio_native_agent.py#L237) · [runner 的 trace 配置](../runner/batch.py#L403)
- `prepare_config(config, *, domain, notification_wait_seconds=None)` 返回绑定公开 domain 的配置副本。带场景等待的任务还会校验 Qwen 工具调用的超时。`runner/build.py` 从 `audio_native_config.qwen_agent_config` 取值并把派生配置写回该字段。 [运行前配置准备](../runner/build.py#L143)

新 provider 可以先使用 `create_adapter()` 的通用分支，构造函数接收 `tick_duration_ms`、`send_audio_instant`、`model`、`reasoning_effort` 和 `audio_format`。需要专用配置或静态能力时，参照 Qwen 接通自己的 CLI 参数、运行字段和构造分支。使用工厂的场景参数或媒体声明时，也要将对应字段传给 `prepare_adapter_config()` 或 `adapter_behavior()` 的调用点。 [通用构造分支](registry.py#L172)

### 可选诊断能力

待测 Agent 暴露后台或持久任务事件时，可实现 `enable_diagnostics()`、`get_diagnostic_evidence()` 和 `get_async_evidence_source()`，让评测侧读取实际观察到的事件。`get_run_metadata()` 可返回公开模型和运行来源。普通媒体与工具调用走公共记录链路，基类将未实现的后台证据标记为不适用。 [公共诊断接口](base.py#L560) · [Qwen 后台观察接口](qwen_audio_agent/evidence.py)

## 4. 验证接入

### 离线检查

用 in-memory client 或本地假服务测试传输。先覆盖以下场景。

1. CLI 接受新 ID，`AudioNativeConfig` 校验通过，`create_adapter()` 解析出预期的类和默认模型。构造后 `is_connected` 为 `False`。
2. 假会话收到公开 policy、tools 和正确编码的音频。播放器按实际采样率记录音频时长。会话失败、正常结束和重连都能清理资源。
3. 正常工具结果沿用请求 ID。非法参数和重复 ID 由评测侧拦截。通话结束前已完成的工具结果能送达。
4. 支持打断的协议能取消对应响应的缓冲音频，并丢弃属于同一响应的迟到块。支持的后台证据能在关闭后读回。

Qwen 的现有离线测试可从仓库根目录运行。涉及服务端真实调用的测试沿用项目的 provider gates 或 `live_api` marker。 [Qwen 边界测试](../../../tests/test_voice/test_qwen_adapter_boundary.py) · [Qwen PCM 测试](../../../tests/test_voice/test_qwen_pcm_audio.py) · [测试约定](../../../tests/AGENTS.md)

```bash
UV_FROZEN=1 uv sync --extra gaia2 --extra voice --extra diagnostics --extra dev
UV_FROZEN=1 uv run pytest -q \
  tests/test_voice/test_qwen_adapter_boundary.py \
  tests/test_voice/test_qwen_pcm_audio.py
```

### Gaia2 单任务运行

从仓库根目录运行。配置模拟用户、播放转写和裁判所需的 API，以及 Qwen Audio Agent 的连接。先用仓库自带的统一配置和 `--dry-run` 核对英语 Gaia2 Compact 单任务计划。 [API 配置说明](../../../docs/api-configuration.md)

```bash
UV_FROZEN=1 uv run realbench run --audio-native \
  --benchmark compact --domain gaia2 --language en \
  --audio-native-provider qwen_agent \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --num-tasks 1 --max-concurrency 1 \
  --save-to qwen-gaia2-smoke --dry-run
```

准备统一配置引用的 Qwen 镜像，以及 SAASR 的 worker、模型和 Compact 场景后，用生成的 SAASR 配置运行一通真实评测电话。需要固定任务时，用 `--task-ids` 指定已有场景映射的 Compact canonical ID。 [Qwen 部署说明](../../../integrations/qwen_audio_agent/README.md) · [SAASR 准备说明](../../../integrations/saasr/README.md)

```bash
UV_FROZEN=1 uv run realbench run --audio-native \
  --benchmark compact --domain gaia2 --language en \
  --audio-native-provider qwen_agent \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config integrations/saasr/runtime.local.json \
  --num-tasks 1 --max-concurrency 1 \
  --save-to qwen-gaia2-smoke
```

在 `data/results/qwen-gaia2-smoke/` 下检查运行结果和轨迹。确认 provider 记录为 `qwen_agent`，用户与 Agent 音频可播放，工具请求和结果能按 ID 对上，任务评分已落盘。要检查独立的 REAL 诊断，运行时加 `--metrics-config examples/real-metrics.unified.yaml`。 [CLI 输出选项](../cli.py#L153) · [REAL 诊断配置](../../../docs/real-metrics.md)
