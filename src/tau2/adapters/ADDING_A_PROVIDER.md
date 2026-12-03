# 为 REAL-Bench 新增语音 Agent provider

本指南以 `acme` 为示例 provider ID，目标是通过 `tau2 run --audio-native` 跑通一通英语 Gaia2 电话。接入分三步：实现通信适配器、把 provider 接入构造和配置入口、验证语音与工具调用的完整链路。已有 provider 的模型或服务地址可以通过对应适配器的运行配置选择。

## 1. 确定接入接口

先从待测系统确认如何创建会话、配置业务提示词和工具、双向传输音频、回传工具结果和结束会话。记下出入音频的编码、采样率、声道数，以及传输是否要求实时分包。服务端的语音活动检测、播放取消和后台观察接口决定 Adapter 能上报哪些事件。

| 待测系统 | 参考实现 |
| --- | --- |
| 实时语音 API，可以直接配置会话提示词和 tools | [OpenAI Realtime](openai/discrete_time_adapter.py) |
| 托管语音 Agent，接入端通过 WebRTC 拨入，提示词由服务端预配置 | [Avartha Pipecat](avartha_pipecat/README.md) |
| 完整 Agent 系统，启动时需要镜像、bridge、连接配置或观察接口 | [Qwen Audio Agent](qwen_audio_agent/README.md) · [Qwen 部署集成](../../../integrations/qwen_audio_agent/README.md) |

`runner/build.py` 从 Gaia2 环境取得公开 policy 和工具定义，由 `DiscreteTimeAudioNativeAgent` 将它们传给 Adapter。用户模拟、任务数据、隐藏意图、工具执行和评分归评测侧管理。Adapter 接收公开业务输入，转发待测系统提出的工具调用。 [Agent 构建](../runner/build.py) · [公共 Agent](../agent/discrete_time_audio_native_agent.py)

## 2. 实现 Adapter

在 `src/tau2/adapters/acme/` 中放置 Adapter 和服务客户端。按协议复杂度组织文件。

```text
src/tau2/adapters/acme/
  __init__.py
  discrete_time_adapter.py  # 实现 DiscreteTimeAdapter
  provider.py               # 连接、会话、收发、关闭
  events.py                 # 有独立事件模型时添加
  config.py                 # 有 provider 专用运行配置时添加
  factory.py                # 需要专用构造或静态能力描述时添加
  README.md                 # 连接配置及 provider 特有的运行步骤
```

需要维护镜像、启动脚本或 bridge 时，将部署材料放在 `integrations/acme/`，由 Adapter 管理每通电话的客户端和会话。 [Qwen 目录结构](qwen_audio_agent/README.md)

### 会话与 tick

继承 `tau2.adapters.base.DiscreteTimeAdapter`。标准构造路径传入 `tick_duration_ms`、`send_audio_instant`、`model`、`reasoning_effort` 和 `audio_format`。用 `super().__init__()` 初始化共享媒体状态。构造和模块导入阶段保持无连接，等到 `connect()` 再启动网络会话或本地进程。每次构造应得到独立会话资源。 [标准构造示例](openai/discrete_time_adapter.py#L65) · [公共基类](base.py)

| 方法或属性 | Adapter 的职责 |
| --- | --- |
| `connect(system_prompt, tools, vad_config, modality)` | 建立会话并配置协议支持的提示词、工具、音频和 VAD。服务端使用托管配置时，在 provider README 记录配置位置和生效条件。 |
| `is_connected` | 返回会话和相关后台循环的连接状态。 |
| `run_tick(user_audio, tick_number)` | 用 `BackgroundAsyncLoop` 等现有方式桥接到基类 `_async_run_tick()`，返回 `TickResult`。 |
| `_execute_tick(user_audio, tick_number, result, tick_start)` | 按协议转换并发送本 tick 的输入，使用 `_start_media_receiver()` 持续收取事件，再由 `_process_event()` 写入共享结果。 |
| `_send_tool_result(call_id, result, request_response, is_error)` | 把工具结果编码为服务端协议，保留调用 ID，并按协议处理错误和继续生成。基类负责排队、按顺序发送和送达记录。 |
| `disconnect()` | 释放连接、后台循环及本次会话拥有的资源，清理缓冲和计数，使失败后清理及重新连接可用。 |

如果服务端 VAD 需要专用参数，可在类上设置 `vad_config_type`。公共 Agent 会在缺省时构造该配置。 [后台循环](../voice/audio_native/async_loop.py) · [OpenAI tick 实现](openai/discrete_time_adapter.py#L180)

### 音频、事件和工具调用

- **输入音频。** 公共接口默认采用 8 kHz μ-law 电话音频。按服务端需要复用共享音频转换器，再通过 `_send_audio_chunked()` 发送。传送转换后的 PCM 时传入 `pcm_sample_rate`，使分包时长按实际采样率计算。缺省每 20 ms 分包，`send_audio_instant` 控制是否一次发送。只接受实时输入的传输应声明 `requires_realtime_input = True`。 [共享转换器](../voice/audio_native/audio_converter.py) · [公共分包逻辑](base.py#L649) · [实时传输示例](avartha_pipecat/discrete_time_adapter.py#L54)
- **输出音频。** 将解码后的块和对应的响应或音频 item ID 放入 `TickResult.agent_audio_chunks`。块的编码和采样率要与 Adapter 的 `playback_audio_format` 一致。公共层把收到的音频送入播放队列，按播放时钟生成实际呈现的样本和时间线。 [公共媒体事件](base.py#L497) · [TickResult](../voice/audio_native/tick_result.py)
- **事件和打断。** 将协议事件加入 `result.events`，把语音边界映射到 `vad_events` 的 `speech_started`、`speech_stopped` 等标准事件。取消时用 `_cancel_playback(result, ids)` 截断对应响应或 item 的待播放音频。若服务端需要同步截断，用已播放时长发送确认。保留稳定的 ID 让迟到的音频仍能关联到被取消的响应。 [OpenAI 事件映射](openai/discrete_time_adapter.py#L226) · [公共播放取消](base.py#L483)
- **工具调用。** 在协议确认调用参数收齐后，将调用 ID、名称和原始参数交给 `decode_tool_call()`，把结果加入 `TickResult.tool_calls`。评测侧按 ID 校验并执行工具，对格式错误的参数生成拒绝结果。结果经 `send_tool_result()` 进入 Adapter 队列，在后续 tick 或结束通话时送回服务端。 [工具解码及校验](../environment/execution.py) · [公共发送队列](base.py#L577) · [结束通话流程](../agent/discrete_time_audio_native_agent.py#L846)
- **转写和用量。** 服务端生成的文本可记录到 `generated_text`。评测侧的 `PlaybackObserver` 转写实际播放的音频，包括打断前听到的部分。协议提供可靠用量时，通过 `record_usage()` 写入 `UsageRecord`。 [播放转写接入](../runner/build.py#L820) · [OpenAI 用量示例](openai/discrete_time_adapter.py#L277)

## 3. 注册 provider 并接通运行配置

在各入口使用相同的 provider ID。下表列出标准路径的修改项。

| 位置 | 修改内容 |
| --- | --- |
| [adapters/registry.py](registry.py#L31) | 在 `_ADAPTER_CLASSES` 增加 `"acme": ("acme.discrete_time_adapter", "DiscreteTimeAcmeAdapter")`。模块名相对于 `tau2.adapters`。`get_adapter_class()` 按选择延迟导入。标准构造签名可使用 `create_adapter()` 的通用分支，特殊参数在该工厂按需传入。 |
| [config.py](../config.py#L359) | 在 `DEFAULT_AUDIO_NATIVE_MODELS` 登记默认模型，在 `AUDIO_NATIVE_PROVIDER_TYPES` 声明 `audio_native` 或 `cascaded`。有默认推理档位时在 `DEFAULT_AUDIO_NATIVE_REASONING_EFFORT` 中声明。 |
| [data_model/run_config.py](../data_model/run_config.py#L88) | 给 `AudioNativeConfig.provider` 的 `Literal` 加上 `acme`，补充对应字段说明和必要的运行配置校验。Python 调用可显式给 `AudioNativeConfig(provider="acme", model="acme-realtime")` 传入模型。 |
| [agent/discrete_time_audio_native_agent.py](../agent/discrete_time_audio_native_agent.py#L91) | 同步 `AudioNativeProvider` 的 `Literal`，使公共 Agent 的类型标注覆盖新 ID。 |
| [cli.py](../cli.py#L296) | 在 `--audio-native-provider` 的 `choices` 增加 `acme`。CLI 缺省从 `DEFAULT_AUDIO_NATIVE_MODELS` 取模型，`--audio-native-model` 可显式覆盖。 |

例如，下面两条记录分别添加到相应字典中。`acme-realtime` 是示例模型名。

```python
# adapters/registry.py 中的 _ADAPTER_CLASSES
"acme": ("acme.discrete_time_adapter", "DiscreteTimeAcmeAdapter"),

# config.py 中的 DEFAULT_AUDIO_NATIVE_MODELS
"acme": "acme-realtime",
```

### 专用配置和工厂

需要托管 URL、镜像、桥接时序等额外设置时，参考 Avartha 和 Qwen 的 Pydantic 配置类。在 `AudioNativeConfig` 中声明字段，由 CLI 解析该 provider 的参数，再经 `create_audio_native_agent()`、公共 Agent 和 `create_adapter()` 传到具体适配器。对必填项和 provider 适用范围做校验。运行配置、日志和轨迹记录可公开的模型与连接标识，客户端在启动时读取凭据。 [Avartha 配置](avartha_pipecat/config.py) · [Qwen 配置](qwen_audio_agent/config.py) · [CLI 解析](../cli.py#L683) · [API 配置说明](../../../docs/api-configuration.md)

需要自定义构造或在连接前报告音频格式时，可在 `_FACTORIES` 登记 provider 的工厂模块。Qwen 工厂提供三个函数。

- `create(**kwargs)` 构造一次通话使用的 Adapter。`create_adapter()` 当前在 `qwen_agent` 分支显式调用 `create_registered_adapter()`。为新工厂接通同一构造入口。
- `behavior(config, audio_format=None)` 返回 `AdapterBehavior`，声明 `input_audio_format`、`playback_audio_format` 和可用的 `protocol_trace`。公共 Agent 在连接前读取格式，runner 按能力决定是否保存协议 trace。
- `prepare_config(config, *, domain, notification_wait_seconds=None)` 根据公开 domain 和场景等待时长校验或派生配置。`runner/build.py` 目前从 `audio_native_config.qwen_agent_config` 取值并写回该字段，新增专用配置时需要接通对应字段。公共 Agent 查询 `adapter_behavior()` 的配置参数也来自当前 Qwen 字段。

[Qwen 工厂](qwen_audio_agent/factory.py) · [构造分发](registry.py#L58) · [运行前配置准备](../runner/build.py#L143) · [连接前的格式选择](../agent/discrete_time_audio_native_agent.py#L237)

### 可选诊断能力

待测 Agent 暴露后台或持久任务事件时，可实现 `enable_diagnostics()`、`get_diagnostic_evidence()` 和 `get_async_evidence_source()`，让评测侧读取实际观察到的事件。`get_run_metadata()` 可返回公开模型和运行来源。普通媒体与工具调用走公共记录链路，基类将未实现的后台证据标记为不适用。 [公共诊断接口](base.py#L560) · [Qwen 后台观察接口](qwen_audio_agent/evidence.py)

## 4. 验证接入

### 离线检查

用 in-memory client 或本地假服务测试传输。先覆盖以下场景。

1. CLI 接受新 ID，`AudioNativeConfig` 校验通过，`create_adapter()` 解析出预期的类和默认模型。构造后 `is_connected` 为 `False`。
2. 假会话收到公开 policy、tools 和正确编码的音频。播放器按实际采样率记录音频时长。会话失败、正常结束和重连都能清理资源。
3. 正常工具调用返回同一个 ID。非法参数被拒绝，重复调用不会执行两次。通话结束前已完成的工具结果能送达。
4. 支持打断的协议能取消对应响应的缓冲音频，后续迟到块不会播放。支持的后台证据能在关闭后读回。

可参考现有的注册、协议和生命周期测试。涉及服务端真实调用的测试沿用项目的 provider gates 或 `live_api` marker。 [Phonic 注册测试](../../../tests/test_voice/test_audio_native/test_phonic/test_registration.py) · [OpenAI 工具测试](../../../tests/test_voice/test_audio_native/test_openai_provider_config.py) · [Qwen 边界测试](../../../tests/test_voice/test_qwen_adapter_boundary.py) · [测试约定](../../../tests/AGENTS.md)

### Gaia2 单任务运行

从仓库根目录运行。下列命令假定 `acme` 已完成注册。安装评测依赖并配置模拟用户、播放转写和裁判所需的 API，以及 `acme` 自己的连接。先用 `--dry-run` 核对运行计划。

```bash
UV_FROZEN=1 uv sync --extra gaia2 --extra voice --extra diagnostics --extra dev

UV_FROZEN=1 uv run tau2 run --audio-native \
  --benchmark compact --domain gaia2 --language en \
  --audio-native-provider acme \
  --num-tasks 1 --max-concurrency 1 \
  --save-to acme-gaia2-smoke --dry-run
```

准备 SAASR 的 worker、模型和 Compact 场景后，移除 `--dry-run` 并传入生成的运行配置。选择明确的任务时，使用 `--task-ids` 和对应的 Compact canonical ID，并确认该任务已有场景映射。 [SAASR 准备说明](../../../integrations/saasr/README.md) · [API 配置说明](../../../docs/api-configuration.md)

```bash
UV_FROZEN=1 uv run tau2 run --audio-native \
  --benchmark compact --domain gaia2 --language en \
  --audio-native-provider acme \
  --saasr-config integrations/saasr/runtime.local.json \
  --num-tasks 1 --max-concurrency 1 \
  --save-to acme-gaia2-smoke
```

在 `data/results/acme-gaia2-smoke/` 下检查运行结果和轨迹。确认记录的 provider 和模型正确，用户与 Agent 音频可播放，工具请求与结果能按 ID 对上，任务评分已落盘。要检查独立的 REAL 诊断，运行时加 `--metrics-config examples/real-metrics.unified.yaml`。 [CLI 输出选项](../cli.py#L153) · [REAL 诊断配置](../../../docs/real-metrics.md)
