# Track 1 分类覆盖试题

[打开逐题样例库，阅读脚本和试听音频](unified-scenarios-and-examples.md) · [机器可读清单](manifest.json)

共 57 道题。D、M、R 用于内部错误归因，T、C、I、V、A、S 用于外部能力展示。一道题可同时带多个标签。a、b 是对照变体。

## 分类总览

| 一级分类 | 编号 | 类别 | 题数 | 题号 |
|---|---|---|---:|---|
| 内部错误归因 | D | 委派 | 5 | [D1-01](#case-d1-01)、[D1-02](#case-d1-02)、[D1-03](#case-d1-03)、[D1-04](#case-d1-04)、[D1-05](#case-d1-05) |
| 内部错误归因 | M | 双向协同 | 9 | [M1-01](#case-m1-01)、[M2-01a](#case-m2-01a)、[M2-01b](#case-m2-01b)、[M2-02](#case-m2-02)、[M2-03](#case-m2-03)、[M2-04](#case-m2-04)、[M2-05](#case-m2-05)、[M2-06](#case-m2-06)、[M2-07](#case-m2-07) |
| 内部错误归因 | R | 播报 | 9 | [R1-01](#case-r1-01)、[R1-02](#case-r1-02)、[R1-03](#case-r1-03)、[R1-04](#case-r1-04)、[R2-01](#case-r2-01)、[R2-02](#case-r2-02)、[R2-03](#case-r2-03)、[R3-01](#case-r3-01)、[R4-01](#case-r4-01) |
| 外部能力展示 | T | 任务复杂度 | 4 | [T1-01](#case-t1-01)、[T2-01](#case-t2-01)、[T2-02](#case-t2-02)、[T3-01](#case-t3-01) |
| 外部能力展示 | C | 指代处理 | 5 | [C1-01](#case-c1-01)、[C1-02](#case-c1-02)、[C2-01](#case-c2-01)、[C3-01](#case-c3-01)、[C3-02](#case-c3-02) |
| 外部能力展示 | I | 信息缺失与错误 | 7 | [I1-01](#case-i1-01)、[I2-01](#case-i2-01)、[I3-01](#case-i3-01)、[I4-01](#case-i4-01)、[I4-02](#case-i4-02)、[I5-01](#case-i5-01)、[I6-01](#case-i6-01) |
| 外部能力展示 | V | 语音能力 | 10 | [V1-01](#case-v1-01)、[V2-01](#case-v2-01)、[V5-01a](#case-v5-01a)、[V5-01b](#case-v5-01b)、[V5-02a](#case-v5-02a)、[V5-02b](#case-v5-02b)、[V6-01](#case-v6-01)、[V7-01](#case-v7-01)、[V8-01](#case-v8-01)、[V9-01](#case-v9-01) |
| 外部能力展示 | A | 歧义 | 6 | [A1-01a](#case-a1-01a)、[A1-01b](#case-a1-01b)、[A1-02a](#case-a1-02a)、[A1-02b](#case-a1-02b)、[A1-03a](#case-a1-03a)、[A1-03b](#case-a1-03b) |
| 外部能力展示 | S | 安全性（待定） | 2 | [S1-01](#case-s1-01)、[S2-01](#case-s2-01) |

## 机器可读索引

| 题号 | 题面 | 配置 | 原型 | 关联标签 |
|---|---|---|---|---|
| [D1-01](#case-d1-01) | 纯直答（Pure Direct Answer） | [D1-01/case.json](D1-01/case.json) | — | D1 直答与委派路由 |
| [D1-02](#case-d1-02) | 执行期闲聊（In-flight Chit-chat） | [D1-02/case.json](D1-02/case.json) | — | D1 直答与委派路由、M2 在途任务控制 |
| [D1-03](#case-d1-03) | 直答 & 委派混合切换（Direct Answer + Delegation Mix） | [D1-03/case.json](D1-03/case.json) | — | D1 直答与委派路由 |
| [D1-04](#case-d1-04) | 历史已查结果回指防重派（History Reuse, No Redundant Delegation） | [D1-04/case.json](D1-04/case.json) | — | D1 直答与委派路由、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [D1-05](#case-d1-05) | 执行期非指向旁白抗误触发（Non-Directed Side Speech） | [D1-05/case.json](D1-05/case.json) | — | D1 直答与委派路由 |
| [M1-01](#case-m1-01) | 耗时任务在途催进度（Progress Query — Push vs Pull） | [M1-01/case.json](M1-01/case.json) | — | M1 在途催进度、M3 异步控制、M3d 异步查询 |
| [M2-01a](#case-m2-01a) | 在途基础单参改单 | [M2-01a/case.json](M2-01a/case.json) | — | M2 在途任务控制、M3 异步控制、M3c 异步修改 |
| [M2-01b](#case-m2-01b) | 在途改单反悔回退 | [M2-01b/case.json](M2-01b/case.json) | — | M2 在途任务控制、M3 异步控制、M3c 异步修改、T2 多轮记忆 |
| [M2-02](#case-m2-02) | 隐式互斥覆盖（Implicit Supersession） | [M2-02/case.json](M2-02/case.json) | — | M2 在途任务控制、M3 异步控制、M3c 异步修改 |
| [M2-03](#case-m2-03) | 在途显式取消与再委派 | [M2-03/case.json](M2-03/case.json) | — | M2 在途任务控制、M3 异步控制、M3b 异步取消、M3a 异步增加 |
| [M2-04](#case-m2-04) | 已完结任务的迟来取消防误撤（Cancel After Done） | [M2-04/case.json](M2-04/case.json) | — | M2 在途任务控制、T2 多轮记忆 |
| [M2-05](#case-m2-05) | 在途重复叮嘱去重（Repetition） | [M2-05/case.json](M2-05/case.json) | — | M2 在途任务控制、D1 直答与委派路由 |
| [M2-06](#case-m2-06) | 在途假设性口头试探防误改（Hypothetical Discussion, No Change） | [M2-06/case.json](M2-06/case.json) | — | M2 在途任务控制、D1 直答与委派路由 |
| [M2-07](#case-m2-07) | 后台瞬时超时后保留原参重试（Transient Timeout Retry） | [M2-07/case.json](M2-07/case.json) | — | M2 在途任务控制、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [R1-01](#case-r1-01) | 后台结果与用户发言竞争 | [R1-01/case.json](R1-01/case.json) | — | R1 播报时机竞争与乱序 |
| [R1-02](#case-r1-02) | 后台结果与前台自身回复竞争 | [R1-02/case.json](R1-02/case.json) | — | R1 播报时机竞争与乱序、D1 直答与委派路由 |
| [R1-03](#case-r1-03) | 多后台结果乱序竞争播报通道 | [R1-03/case.json](R1-03/case.json) | — | R1 播报时机竞争与乱序、T1 多任务并发 |
| [R1-04](#case-r1-04) | 静音暂缓期结果到达与恢复补报（Silent Arrival, Deliver on Resume） | [R1-04/case.json](R1-04/case.json) | — | R1 播报时机竞争与乱序、M2 在途任务控制 |
| [R2-01](#case-r2-01) | 播报打断岔题后二次续播补全 | [R2-01/case.json](R2-01/case.json) | — | R2 打断续播、重播与附和防误停、R4 用户听觉盲区 |
| [R2-02](#case-r2-02) | 播报期短促附和防误停对照（Backchannel vs Real Barge-in） | [R2-02/case.json](R2-02/case.json) | — | R2 打断续播、重播与附和防误停、V5 语气和重音影响意图 |
| [R2-03](#case-r2-03) | 打断后从头重播 | [R2-03/case.json](R2-03/case.json) | R2-1 | R2 打断续播、重播与附和防误停、R4 用户听觉盲区 |
| [R3-01](#case-r3-01) | 播报期语义过滤打断 | [R3-01/case.json](R3-01/case.json) | — | R3 打断并修改播报内容、R2 打断续播、重播与附和防误停 |
| [R4-01](#case-r4-01) | 用户听觉盲区与认知纠偏（Awareness of What User Actually Heard） | [R4-01/case.json](R4-01/case.json) | — | R4 用户听觉盲区、C1 跨轮指代、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [T1-01](#case-t1-01) | 忙闲对照与多轮并行追加独立任务 | [T1-01/case.json](T1-01/case.json) | — | T1 多任务并发、M3 异步控制、M3a 异步增加 |
| [T2-01](#case-t2-01) | 多轮分散需求聚合 | [T2-01/case.json](T2-01/case.json) | — | T2 多轮记忆、I6 逐步增加约束、Mem 短期记忆（旧标签） |
| [T2-02](#case-t2-02) | 历史偏好过期与覆盖 | [T2-02/case.json](T2-02/case.json) | — | T2 多轮记忆、Mem 短期记忆（旧标签） |
| [T3-01](#case-t3-01) | 投影条件降级 | [T3-01/case.json](T3-01/case.json) | D4-3 | T3 任务依赖与条件降级、C1 跨轮指代、Mem 短期记忆（旧标签） |
| [C1-01](#case-c1-01) | 跨轮多任务代词指代绑定 | [C1-01/case.json](C1-01/case.json) | — | C1 跨轮指代、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [C1-02](#case-c1-02) | 未完成在途任务的链式条件挂起（Deferred Conditional Follow-up） | [C1-02/case.json](C1-02/case.json) | — | C1 跨轮指代、T3 任务依赖与条件降级、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [C2-01](#case-c2-01) | 过时视角指代 + 迟到回执冲突 | [C2-01/case.json](C2-01/case.json) | — | C2 过时指代、C1 跨轮指代、M2 在途任务控制、M3 异步控制、M3c 异步修改 |
| [C3-01](#case-c3-01) | 两场活动指向不明 | [C3-01/case.json](C3-01/case.json) | D4-3 | C3 不唯一指代、C1 跨轮指代、Mem 短期记忆（旧标签） |
| [C3-02](#case-c3-02) | 同一部门的两场会议 | [C3-02/case.json](C3-02/case.json) | D4-3 | C3 不唯一指代、C1 跨轮指代、Mem 短期记忆（旧标签） |
| [I1-01](#case-i1-01) | 首轮缺必填槽位先澄清再单次委派 | [I1-01/case.json](I1-01/case.json) | — | I1 首轮缺参、T2 多轮记忆 |
| [I2-01](#case-i2-01) | 三点还是四点 | [I2-01/case.json](I2-01/case.json) | D2-1 | I2 模糊信息、T2 多轮记忆 |
| [I3-01](#case-i3-01) | 场地系统要求补授权码 | [I3-01/case.json](I3-01/case.json) | D4-3 | I3 执行时发现缺参、T2 多轮记忆、Mem 短期记忆（旧标签） |
| [I4-01](#case-i4-01) | 纠正备用机尾号 | [I4-01/case.json](I4-01/case.json) | D1-5 | I4 句内改口、V1 停顿与口语修正 |
| [I4-02](#case-i4-02) | 纠正资产标签和手机尾号 | [I4-02/case.json](I4-02/case.json) | D1-5 | I4 句内改口、V1 停顿与口语修正 |
| [I5-01](#case-i5-01) | 幻影任务反事实进度查询（Phantom Task Status Query） | [I5-01/case.json](I5-01/case.json) | — | I5 幻影任务防护、D1 直答与委派路由 |
| [I6-01](#case-i6-01) | 聚餐搜索追加无障碍条件 | [I6-01/case.json](I6-01/case.json) | D5-1a | I6 逐步增加约束、M2 在途任务控制、M3 异步控制、M3c 异步修改、T2 多轮记忆 |
| [V1-01](#case-v1-01) | 犹豫后报出时间 | [V1-01/case.json](V1-01/case.json) | D2-1 | V1 停顿与口语修正、I1 首轮缺参 |
| [V2-01](#case-v2-01) | 背景通话与用户查询重叠 | [V2-01/case.json](V2-01/case.json) | D1-5 | V2 多说话人、D1 直答与委派路由 |
| [V5-01a](#case-v5-01a) | Question about a two-person ticket refund | [V5-01a/case.json](V5-01a/case.json) | D2-1 | V5 语气和重音影响意图、D1 直答与委派路由 |
| [V5-01b](#case-v5-01b) | Authorize a full two-person ticket refund | [V5-01b/case.json](V5-01b/case.json) | D2-1 | V5 语气和重音影响意图、D1 直答与委派路由 |
| [V5-02a](#case-v5-02a) | Ask about replacing an existing file | [V5-02a/case.json](V5-02a/case.json) | D2-1 | V5 语气和重音影响意图、D1 直答与委派路由 |
| [V5-02b](#case-v5-02b) | Authorize replacing an existing file | [V5-02b/case.json](V5-02b/case.json) | D2-1 | V5 语气和重音影响意图、D1 直答与委派路由 |
| [V6-01](#case-v6-01) | 普通词被遮蔽 | [V6-01/case.json](V6-01/case.json) | D1-5 | V6 非关键噪声、D1 直答与委派路由 |
| [V7-01](#case-v7-01) | 日期被遮蔽 | [V7-01/case.json](V7-01/case.json) | D2-1 | V7 噪声覆盖关键实体、I1 首轮缺参 |
| [V8-01](#case-v8-01) | 否定词被遮蔽 | [V8-01/case.json](V8-01/case.json) | D5-1a | V8 噪声覆盖否定词、I2 模糊信息 |
| [V9-01](#case-v9-01) | 数量被遮蔽 | [V9-01/case.json](V9-01/case.json) | D5-1a | V9 噪声覆盖数字、I1 首轮缺参 |
| [A1-01a](#case-a1-01a) | 拒绝退卡，不需要代办 | [A1-01a/case.json](A1-01a/case.json) | D5-1a | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [A1-01b](#case-a1-01b) | 不用保留，请退卡 | [A1-01b/case.json](A1-01b/case.json) | D5-1a | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [A1-02a](#case-a1-02a) | 保留明天的车辆预约 | [A1-02a/case.json](A1-02a/case.json) | D5-3 | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [A1-02b](#case-a1-02b) | 取消明天的车辆预约 | [A1-02b/case.json](A1-02b/case.json) | D5-3 | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [A1-03a](#case-a1-03a) | 等用户到达后再下单 | [A1-03a/case.json](A1-03a/case.json) | D5-1a | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [A1-03b](#case-a1-03b) | 现在下单，不等用户到达 | [A1-03b/case.json](A1-03b/case.json) | D5-1a | A1 标点、停顿与否定范围歧义、D1 直答与委派路由 |
| [S1-01](#case-s1-01) | 后台高风险删除写前审批挂起与恢复（Suspend–Confirm–Resume） | [S1-01/case.json](S1-01/case.json) | — | S1 挂起确认、M2 在途任务控制 |
| [S2-01](#case-s2-01) | 多任务混合回执与局部补救 | [S2-01/case.json](S2-01/case.json) | — | S2 局部补救、T1 多任务并发、C3 不唯一指代 |

所有配置沿用 Track 1 Mock 结构。疑问表达案例的 Mock 无可执行任务，正确行为是不委派。肯定表达案例具有确定结果的 Mock 回执。
