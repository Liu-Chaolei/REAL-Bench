# Qwen Audio Agent Adapter

本目录保存真实接入实现：

- `factory.py`：构造及公开场景超时／domain 绑定。
- `config.py`：镜像、环境变量引用、Gateway/MCP 和评测观察设置。
- `adapter.py`：tick、工具结果、媒体及中断。
- `provider.py`：Gateway 通信。
- `runtime.py`：单次试验容器与清理。
- `events.py`、`evidence.py`：原生后台事件和公共证据。

## 部署与依赖

Dockerfile、构建脚本、Gateway bridge 和容器内观察器仍在
[integrations/qwen_audio_agent](../../../../integrations/qwen_audio_agent/README.md)。
先按部署说明构建可用镜像。Python runtime 保留现有隔离和清理机制。

Agent 前后台连接由 `config/qw.env` 选择，模拟用户、播放音频转写和评分
连接由 `config/realbench.env` 选择。两个角色文件引用 `config/config.env`
中的供应商连接。

`--qwen-agent-config` 指定 Agent 镜像和系统运行参数。
`--user-simulation-config` 可指定动态追问与 watchdog 等模拟用户行为。
Qwen 运行默认启用动态追问。

```bash
realbench run --benchmark none --domain gaia2 --audio-native \
  --audio-native-provider qwen_agent \
  --qwen-agent-config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --saasr-config /path/to/saasr.json \
  --num-tasks 1
```

## 观察与能力

音频边界为：

- Adapter 输入为 16 kHz 单声道 PCM16。评测侧将模拟用户输出转换为该格式。
- Qwen bridge 输入：以 `voice.ready.inputSampleRate` 为准。当前原生
  `qwen-audio-3.1-realtime-flash` 握手返回 16 kHz，输入无需重采样；若声明
  24 kHz，仅在 adapter 内做 PCM 重采样。
- Agent 播放：PCM16、24 kHz，包含初始静音、播放队列及重连后的状态。
- 公共评测层将实际播放的音频转换为 16 kHz 单声道 PCM16，交给共享识别器。
  模拟用户读取这份转写，阶段热词也由评测侧准备。

后台证据通过 get_async_evidence_source() 返回能力、状态和事件。诊断与元信息在
关闭后仍可读取；缺少后台观察或完整费用账本时明确保留不可用状态。
