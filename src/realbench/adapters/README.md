# 待测 Agent 适配入口

本目录集中保存语音 Agent 的接入实现，包括 OpenAI Realtime、Grok、
Qwen Audio Agent 和其他已注册的语音 provider。

## 选择方式

现有 CLI 标识保持不变：

```bash
realbench run --audio-native --audio-native-provider qwen_agent \
  --benchmark none --domain gaia2 \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config /path/to/saasr.json
```

运行前按 [Qwen 说明](qwen_audio_agent/README.md) 配置环境变量及部署镜像。
命令仅用于说明，不会在导入适配器时执行。

## 接入结构

`registry.py` 按 provider 加载对应 Adapter，只创建本次试验实例。
`base.py` 定义公共 tick 与媒体接口。每个 Adapter 目录保存该服务的
连接、会话配置和事件解析，负责收发音频和工具结果。

领域环境通过 `get_policy()` 提供业务 policy。公共 Agent 包装层构建评测提供的会话
prompt。Qwen Audio Agent 通过 bridge 接收业务 policy，Avartha 使用托管会话配置的 prompt。

适配器沿用 `DiscreteTimeAdapter` 的连接、tick、工具结果、中断和关闭协议。
公共层负责音频转换、按回复 ID 截断本地播放、校验工具调用 ID 和在挂断前送达已完成的工具结果。
工具事件把调用 ID、工具名和原始参数交给公共解码器。公共执行层记录非法参数并返回拒绝结果。
评测配置的 `send_audio_instant` 控制发送节奏，默认按 20 毫秒分包。实时传输限定由 Adapter 声明，公共层校验配置。

可选公开接口：

- `enable_diagnostics()`：在连接前启用被动记录。
- `get_diagnostic_evidence()`：返回实际后台输入和观察证据。
- `get_async_evidence_source()`：按能力提供后台事件，不执行任务。
- `get_run_metadata()`：返回公开元信息，未知费用保留不可用。

静态 `AdapterBehavior` 描述音频格式和协议追踪能力。
读取这些设置不创建网络连接。未实现的证据接口返回不适用／不可用，不记 Agent 零分。

## 新增适配

完整步骤和 Gaia2 单任务验证命令见 [以 Qwen Audio Agent 为例接入新 provider](ADDING_A_PROVIDER.md)。

1. 建立对应系统目录，提供 adapter 和 README，按需添加 config 和 factory。
2. 实现已有通信协议，复用公共媒体和消息类型。
3. 在 `registry.py` 登记 Adapter，按接入需要定义交互指令及观察准备。
4. 如系统需要部署，将镜像和外部材料放在 integrations，运行客户端放在适配目录。
5. 用本地假 Provider 验证连接边界、工具交付和清理。

用户策略、任务选择、隐藏信息和评分留在评测侧。适配器只接收所需公开运行参数。
