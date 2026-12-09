# REAL-Bench 首版数据发布清单

首版覆盖 Gaia2 英文文本、Gaia2 Hidden Intent 和 Compact 100 题语音。完整复跑包的 Hugging Face 页面公开，登录并同意条款后自动获得文件访问权限。Compact 多说话人预渲染位于 `prepared-audio/`，评测者可按目录下载。

## Gaia2 复跑包（约 301 MiB）

保留 `data/realbench/domains/gaia2/` 的相对路径。使用独立下载目录时，`REALBENCH_DATA_DIR` 指向包含 `realbench/` 的数据根目录。打包时以 [Gaia2 manifest](../data/realbench/domains/gaia2/manifest.json) 和 [资源清单](../data/realbench/domains/gaia2/resources.json) 为准。

| 路径 | 评测用途 |
| --- | --- |
| `manifest.json`、`tasks.json`、`split_tasks.json` | 1,000 道三阶段任务及参考动作和评分条件。默认 Gaia2 选 800 道基础题，另外 100 道改口、100 道重复。Compact 的 100 个任务 ID 及顺序由 manifest 固定。 |
| `interaction_variants.json` | 200 道交互变体，包括 100 道追加、50 道修改和 50 道取消。Compact 会选用部分变体。 |
| `hidden/{tasks,split_tasks,goal_graphs}.json` | 100 道 Hidden Intent 题与 caller 使用的目标图。目标图和其他评分真值由评测端持有。 |
| `snapshots/*.json.gz` | 24 份环境初始状态快照，供邮件、联系人、日历等应用读取。 |
| `language/en/{pack.yaml,metadata.json}` | 共同用于文本和语音的 caller 配置、任务映射和语音选择。 |
| `resources.json`、`resources.source.json`、`assets/demo_filesystem/` | 原样保留索引中的 298 个附件及其来源和校验信息。附件约 252 MiB，范围由索引确定，排除 `assets/.cache/`。 |

附件包括带有答案字段的原版 GAIA 验证集元数据，以及四个来自原版 GAIA 的补件。原版条款要求再分发使用 Hugging Face 的 gated 或私有仓库。 [Meta Gaia2](https://huggingface.co/datasets/meta-agents-research-environments/gaia2) · [Gaia2 Filesystem](https://huggingface.co/datasets/meta-agents-research-environments/gaia2_filesystem) · [原版 GAIA 的访问条款](https://huggingface.co/datasets/gaia-benchmark/GAIA)

## Compact 语音

- **场景源数据，约 229 MiB。** 保留 `integrations/saasr/scenes/compact/` 的场景索引、manifest、YAML、对话 JSON、VCTK 和 SAASR 音色参考、DEMAND 噪声及署名文件。当前场景索引只覆盖 Compact 100 题。发布前确认两份 SAASR 参考录音的再分发权限。 [场景安装说明](../integrations/saasr/README.md) · [素材来源与许可](../integrations/saasr/scenes/compact/THIRD_PARTY_NOTICES.md)
- **固定阶段热词，约 9 MiB。** 发布 `data/gaia2_stage_hotwords/v2/` 的 manifest 和 1,000 个源词表，与 `examples/played-audio-asr.stage-hotwords.json` 配套。评测端按任务加载词表。使用 `gaia2_stage_gt` 的实验需要它，词表包含源任务和参考动作衍生的词语。 [词表加载器](../src/realbench/user/stage_asr_hotwords.py)
- **Compact 三阶段 ASCII v3 热词表，约 0.3 MiB。** 为 `compact-100-three-stage-ascii-v3` 单独绑定 100 个档案，见 [词表 manifest](../data/gaia2_stage_hotwords/compact-100-three-stage-ascii-v3/manifest.json) 和[专用配置](../examples/played-audio-asr.compact-three-stage-v3.json)。该配置显式开启阶段热词，不改变全局默认开关。
- **多说话人预渲染，约 2.05 GiB。** 从 `data/saasr/prepared/gaia2/` 选 Compact 100 题带背景对话的版本。每题只带 `scene.json`、`background.npy`、`active.npy`、`noise.npy` 和内容哈希。部署在不同目录时，先通过导入步骤按本机路径重新登记缓存。评测配置使用 `main_speaker_only` 为 `false`。 [运行时读取逻辑](../src/realbench/voice/saasr.py) · [场景和缓存身份](../src/realbench/data_model/saasr.py) · [缓存查找](../src/realbench/voice/saasr_prepared.py)
- **现场生成的部分。** 主说话人的回复仍由运行环境生成。单说话人场景可用同一份场景源数据和固定配置在评测端准备。Qwen3-TTS 权重从上游获取，Qwen Agent 镜像、桥接代码和语音前端的模型依赖随运行指南固定版本。 [SAASR 环境](../integrations/saasr/README.md) · [Qwen 集成](../integrations/qwen_audio_agent/README.md) · [语音前端资产下载](../integrations/qwen_audio_agent/speech/prepare_assets.py)

## 首版发布范围之外的文件

| 路径 | 用途 |
| --- | --- |
| `examples/`、`src/realbench/diagnostics/`、`data/realbench/metrics/` | 独立评分配置、诊断规则、校准文件、caller 配置和动态任务模板。Gaia2 数据 manifest 内的 `language/en/` 随主包保留。 |
| `data/results/`、`data/simulations/`、`data/analyses/` | 已生成的结果、音频证据、对话轨迹和内部分析。需要展示基线时单独从中挑选汇总或脱敏样例。 |
| `data/datasets/compact-100-stage1/`、`data/datasets/compact-100-three-stage/` | 用于复现特定历史实验。首版 Compact 直接使用当前 manifest 的选题。 |
| `data/voice/background_noise_audio_pcm_mono_verified/` | 9 个旧语音噪声 WAV，约 18 MiB。保留给独立的音频合成工具，当前 SAASR 路径从场景源数据载入噪声。 |
| `data/.asr_hotword_cache/`、`.execution_metadata_cache/`、其余预渲染分轨和工作目录 | 本机缓存、派生分轨和运行日志。 |

上传清单应按上述路径及索引取文件。本机 API 配置、凭证、内部服务地址、`runtime.local.json` 和其他本机配置留在环境中。

## 当前验证结果

- 对发布目录运行了完整参考回放和重新封存。1,000 道题全部通过，298 个附件齐全且哈希匹配。封存后的发布目录再次通过离线验证和 Compact 单题 dry-run。当前运行时代码的指纹以 [Gaia2 manifest](../data/realbench/domains/gaia2/manifest.json) 为准。 [参考验证](gaia2.md)
- Compact 场景包 102 项离线测试通过。100 份多说话人预渲染在新目录导入后均能被 runner 定位，重复导入也通过。
- 阶段热词用当前的 1,300 道主库、交互及 Hidden Intent 任务逐题加载通过。统一诊断配置成功读入英文校准文件。

## Hugging Face 发布版本

- 公开仓库包含数据卡和三道题的第一阶段请求。 [公开示例集](https://huggingface.co/datasets/lcllcllcllcllcl/real-bench-gaia2-examples/tree/fe744d5281d6710f1a3704e0aee14ae69765445d)
- 自动审批仓库包含完整数据和可选多说话人预渲染，约 2.58 GiB。已比对远端的文件清单和校验值。 [Real Bench 完整复跑包](https://huggingface.co/datasets/lcllcllcllcllcl/real-bench/tree/ca52556d61e73d92ccc171b40dc85802cf418564)
- 发布包通过当前工作区的 `realbench` 运行时验证。公开代码仓库默认分支当前提供早期的 `tau2` CLI，外部完整复跑还需要配套的代码版本。
