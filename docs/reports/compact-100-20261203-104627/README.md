# Compact 100 题运行结果快照

快照时间：2026-12-03T10:46:27+08:00（UTC+08:00）。本轮仍在运行；以下是阶段性结果。

- 运行名：`compact-100-stage-hotwords-4c-20261203-024819`。
- 已完成 **88/100**，未完成 **12**；并发 **4**，每题 1 次。
- 通过 **9** 题。有效已评分任务的 **Pass@1 = 9/84 = 10.71%**。
- 所有已完成任务口径：**9/88 = 10.23%**；该分母包含运行/评分错误，仅用于进度对照。
- 超时 **60** 题，占已完成任务 **68.18%**。超时和通过独立统计，超时任务也可能通过。

## 分母与异常

Pass@1 采用仓库指标实现的有效结果筛选规则：排除 infrastructure_error、user_error、评分状态 pending/failed，以及没有 reward 的任务。每题仅一次试验，所以有效任务的通过比例即 Pass@1。未完成题目不计作失败，阶段性比例不代表全量最终成绩。

| 结束原因 | 数量 |
| --- | ---: |
| infrastructure_error | 2 |
| timeout | 60 |
| too_many_errors | 2 |
| user_error | 1 |
| user_stop | 23 |

异常任务（只列已保存的状态，不从结束原因推断具体根因）：

| Task ID | 结束原因 | 评分状态 | Reward |
| --- | --- | --- | ---: |
| `0117_21kzyhlzscui6zvrqouyc1n2xuyhkbal` | infrastructure_error | missing | None |
| `0296_yxauylkdn61cesadi3fx0zplw3pfd0qg` | user_error | skipped | 0.0 |
| `0802_k8uzg7pa8rk1256zjuo1mwf0aer6cdbj` | user_stop | failed | None |
| `0187_wk3hw6dtnbrvzs94r1cjqmkwogkjziv6__mind_change_v1` | infrastructure_error | skipped | 0.0 |

## 按类别

| 类别/类型 | 总题数 | 已完成 | 通过 | 有效已评分 | 有效 Pass@1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| adaptability | 2 | 2 | 0 | 2 | 0.00% |
| ambiguity | 22 | 20 | 0 | 19 | 0.00% |
| execution | 35 | 29 | 2 | 28 | 7.14% |
| search | 32 | 28 | 7 | 27 | 25.93% |
| time | 9 | 9 | 0 | 8 | 0.00% |

## 按任务类型

| 类别/类型 | 总题数 | 已完成 | 通过 | 有效已评分 | 有效 Pass@1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| addtask | 8 | 3 | 0 | 3 | 0.00% |
| base | 70 | 70 | 9 | 67 | 13.43% |
| cancel | 3 | 0 | 0 | 0 | — |
| mind_change_v1 | 8 | 8 | 0 | 7 | 0.00% |
| modify | 4 | 0 | 0 | 0 | — |
| repetition_v1 | 7 | 7 | 0 | 7 | 0.00% |

## 运行配置与限制

- Gaia2 / English；100 个任务来自 compact scene manifest，与逐题 CSV 的 100 个 task ID 对应。
- Qwen 音频前端：`qwen-audio-3.1-realtime-flash`；工具后端：`deepseek-flash`；用户模拟器和评分类模型：`qwen3.8-flash`。
- Seed 300；6000 ticks × 0.2 秒，最大会话时长 1200 秒，启动命令 wall timeout 1350 秒；因此日志中约 1350 秒的结束时长是实际墙钟时长。
- 实际保存的 observer ASR：`qwen-audio-3.1-asr-flash`；热词模式 `gaia2_stage_gt`。之前对话中将本轮称为流式 ASR 的说法与保存配置不符，此处以结果元数据为准。
- SAASR 使用 compact 场景；TTS 429 进入最多 5 次重试。ASR transient HTTP 状态 408/429/500/502/503/504 在启用请求重试时最多尝试 3 次，HTTP 退避为 2、4 秒；重试耗尽仍可能失败。
- 本快照直接使用已保存 reward，没有重新评分；不同任务类型的评分适用性需结合 benchmark 定义理解，不能仅凭 0 分归因于模型能力。
- 运行记录的 Git revision：`40e06941c05eea86f31af4151a9be3462cad04a3`。本地还有未提交修改及本轮重试修复，因此 revision 不能完整代表执行时源码。

## 文件

- [summary.json](summary.json)：结构化汇总、配置白名单和原始 results.json 的 SHA-256。
- [tasks.csv](tasks.csv)：全部 100 个 task ID、完成状态、reward、结束原因和指标分母资格。
- 本次只发布上述小文件及本报告；未包含音频、完整对话/工具轨迹、日志、凭据或本机路径。
