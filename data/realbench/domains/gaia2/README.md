# Gaia2 发布数据

`manifest.json` 登记当前文件的 SHA-256、运行时指纹和 benchmark 选题。
主库 `tasks.json` 包含 1000 道三阶段题，`split_tasks.json` 定义主库分组。

| 入口 | 数量 | 来源 |
| --- | ---: | --- |
| `base` / `--benchmark gaia2` | 800 | 五类基础题，各 160 道 |
| `mind_change` | 100 | 改口题 |
| `repetition` | 100 | 重复表达题 |
| `addtask` / `modify` / `cancel` | 100 / 50 / 50 | `interaction_variants.json` |
| `all` | 1200 | 主库和交互变体 |
| `--task-set-name gaia2_hidden` | 100 | `hidden/` 中的题目、分组和私有目标图 |
| `--benchmark compact` | 100 | 主清单中的固定选题 |

交互变体按来源题 ID 和阶段构造运行视图。AddTask 包含追加请求的参考操作。
Modify 和 Cancel 使用任务管理证据，整题奖励为空值。独立的动态异步交互由
`active_metrics.persistent_task` 提供。

各题组共用 `snapshots/` 中 24 份按内容寻址的数据库快照，以及
`assets/demo_filesystem/` 中的文件。资源内容哈希记录在 `resources.json`，
下载来源和补件信息记录在 `resources.source.json`。运行结果写入 `data/results/`。

`realbench gaia2 verify` 输出离线资源与数据检查结果。显式使用
`realbench gaia2 verify --reference --seal` 会回放主库参考操作并更新发布文件的哈希。
