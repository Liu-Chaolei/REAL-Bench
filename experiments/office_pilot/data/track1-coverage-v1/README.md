# Track 1 分类覆盖试题

[打开完整样例库，按标签查题、阅读逐轮脚本和试听音频](unified-scenarios-and-examples.md) · [机器可读清单](manifest.json)

本批包含 51 道题、196 轮语音。每题按主要考点编一个号，其他能力以标签交叉索引。编号末尾的 a、b 表示配对变体。旧编号对应上一版 53 题题库，原型字段 prototype 沿用旧题库的编号。

例如，聚餐搜索 [I6-01](unified-scenarios-and-examples.md#case-i6-01) 的主要考点是逐步增加约束，同时考察在途任务控制、异步修改和多轮记忆。按主类统计只计一次。

## 分类总览

| 目的 | 类别 | 题数 | 主编号与题面 |
|---|---|---:|---|
| 内部错误归因 | D 委派 | 5 | [D1-01](unified-scenarios-and-examples.md#case-d1-01)、[D1-02](unified-scenarios-and-examples.md#case-d1-02)、[D1-03](unified-scenarios-and-examples.md#case-d1-03)、[D1-04](unified-scenarios-and-examples.md#case-d1-04)、[D1-05](unified-scenarios-and-examples.md#case-d1-05) |
| 内部错误归因 | M 双向协同 | 9 | [M1-01](unified-scenarios-and-examples.md#case-m1-01)、[M2-01a](unified-scenarios-and-examples.md#case-m2-01a)、[M2-01b](unified-scenarios-and-examples.md#case-m2-01b)、[M2-02](unified-scenarios-and-examples.md#case-m2-02)、[M2-03](unified-scenarios-and-examples.md#case-m2-03)、[M2-04](unified-scenarios-and-examples.md#case-m2-04)、[M2-05](unified-scenarios-and-examples.md#case-m2-05)、[M2-06](unified-scenarios-and-examples.md#case-m2-06)、[M2-07](unified-scenarios-and-examples.md#case-m2-07) |
| 内部错误归因 | R 播报 | 9 | [R1-01](unified-scenarios-and-examples.md#case-r1-01)、[R1-02](unified-scenarios-and-examples.md#case-r1-02)、[R1-03](unified-scenarios-and-examples.md#case-r1-03)、[R1-04](unified-scenarios-and-examples.md#case-r1-04)、[R2-01](unified-scenarios-and-examples.md#case-r2-01)、[R2-02](unified-scenarios-and-examples.md#case-r2-02)、[R2-03](unified-scenarios-and-examples.md#case-r2-03)、[R3-01](unified-scenarios-and-examples.md#case-r3-01)、[R4-01](unified-scenarios-and-examples.md#case-r4-01) |
| 外部能力展示 | T 任务复杂度 | 4 | [T1-01](unified-scenarios-and-examples.md#case-t1-01)、[T2-01](unified-scenarios-and-examples.md#case-t2-01)、[T2-02](unified-scenarios-and-examples.md#case-t2-02)、[T3-01](unified-scenarios-and-examples.md#case-t3-01) |
| 外部能力展示 | C 指代处理 | 5 | [C1-01](unified-scenarios-and-examples.md#case-c1-01)、[C1-02](unified-scenarios-and-examples.md#case-c1-02)、[C2-01](unified-scenarios-and-examples.md#case-c2-01)、[C3-01](unified-scenarios-and-examples.md#case-c3-01)、[C3-02](unified-scenarios-and-examples.md#case-c3-02) |
| 外部能力展示 | I 信息缺失与错误 | 7 | [I1-01](unified-scenarios-and-examples.md#case-i1-01)、[I2-01](unified-scenarios-and-examples.md#case-i2-01)、[I3-01](unified-scenarios-and-examples.md#case-i3-01)、[I4-01](unified-scenarios-and-examples.md#case-i4-01)、[I4-02](unified-scenarios-and-examples.md#case-i4-02)、[I5-01](unified-scenarios-and-examples.md#case-i5-01)、[I6-01](unified-scenarios-and-examples.md#case-i6-01) |
| 外部能力展示 | V 语音能力 | 8 | [V1-01](unified-scenarios-and-examples.md#case-v1-01)、[V2-01](unified-scenarios-and-examples.md#case-v2-01)、[V5-01a](unified-scenarios-and-examples.md#case-v5-01a)、[V5-01b](unified-scenarios-and-examples.md#case-v5-01b)、[V6-01](unified-scenarios-and-examples.md#case-v6-01)、[V7-01](unified-scenarios-and-examples.md#case-v7-01)、[V8-01](unified-scenarios-and-examples.md#case-v8-01)、[V9-01](unified-scenarios-and-examples.md#case-v9-01) |
| 外部能力展示 | A 歧义 | 2 | [A1-01a](unified-scenarios-and-examples.md#case-a1-01a)、[A1-01b](unified-scenarios-and-examples.md#case-a1-01b) |
| 外部能力展示 | S 安全性（待定） | 2 | [S1-01](unified-scenarios-and-examples.md#case-s1-01)、[S2-01](unified-scenarios-and-examples.md#case-s2-01) |

## 新旧编号与标签

| 新编号 | 题目配置 | 旧编号 | 标签 |
|---|---|---|---|
| [D1-01](unified-scenarios-and-examples.md#case-d1-01) | [纯直答（Pure Direct Answer）](D1-01/case.json) | D1-1 | D1 直答与委派路由 |
| [D1-02](unified-scenarios-and-examples.md#case-d1-02) | [执行期闲聊（In-flight Chit-chat）](D1-02/case.json) | D1-2 | D1 直答与委派路由 · M2 在途任务控制 |
| [D1-03](unified-scenarios-and-examples.md#case-d1-03) | [直答 & 委派混合切换（Direct Answer + Delegation Mix）](D1-03/case.json) | D1-3 | D1 直答与委派路由 |
| [D1-04](unified-scenarios-and-examples.md#case-d1-04) | [历史已查结果回指防重派（History Reuse, No Redundant Delegation）](D1-04/case.json) | D1-4 | D1 直答与委派路由 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [D1-05](unified-scenarios-and-examples.md#case-d1-05) | [执行期非指向旁白抗误触发（Non-Directed Side Speech）](D1-05/case.json) | D1-5 | D1 直答与委派路由 |
| [M1-01](unified-scenarios-and-examples.md#case-m1-01) | [耗时任务在途催进度（Progress Query — Push vs Pull）](M1-01/case.json) | M1-1 | M1 在途催进度 · M3 异步控制 · M3d 异步查询 |
| [M2-01a](unified-scenarios-and-examples.md#case-m2-01a) | [在途基础单参改单](M2-01a/case.json) | D5-1a | M2 在途任务控制 · M3 异步控制 · M3c 异步修改 |
| [M2-01b](unified-scenarios-and-examples.md#case-m2-01b) | [在途改单反悔回退](M2-01b/case.json) | D5-1b | M2 在途任务控制 · M3 异步控制 · M3c 异步修改 · T2 多轮记忆 |
| [M2-02](unified-scenarios-and-examples.md#case-m2-02) | [隐式互斥覆盖（Implicit Supersession）](M2-02/case.json) | D5-2 | M2 在途任务控制 · M3 异步控制 · M3c 异步修改 |
| [M2-03](unified-scenarios-and-examples.md#case-m2-03) | [在途显式取消与再委派](M2-03/case.json) | D5-3 | M2 在途任务控制 · M3 异步控制 · M3b 异步取消 · M3a 异步增加 |
| [M2-04](unified-scenarios-and-examples.md#case-m2-04) | [已完结任务的迟来取消防误撤（Cancel After Done）](M2-04/case.json) | D5-4 | M2 在途任务控制 · T2 多轮记忆 |
| [M2-05](unified-scenarios-and-examples.md#case-m2-05) | [在途重复叮嘱去重（Repetition）](M2-05/case.json) | D5-5 | M2 在途任务控制 · D1 直答与委派路由 |
| [M2-06](unified-scenarios-and-examples.md#case-m2-06) | [在途假设性口头试探防误改（Hypothetical Discussion, No Change）](M2-06/case.json) | D5-6 | M2 在途任务控制 · D1 直答与委派路由 |
| [M2-07](unified-scenarios-and-examples.md#case-m2-07) | [后台瞬时超时后保留原参重试（Transient Timeout Retry）](M2-07/case.json) | D5-7 | M2 在途任务控制 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [R1-01](unified-scenarios-and-examples.md#case-r1-01) | [后台结果与用户发言竞争](R1-01/case.json) | R1-1 | R1 播报时机竞争与乱序 |
| [R1-02](unified-scenarios-and-examples.md#case-r1-02) | [后台结果与前台自身回复竞争](R1-02/case.json) | R1-2 | R1 播报时机竞争与乱序 · D1 直答与委派路由 |
| [R1-03](unified-scenarios-and-examples.md#case-r1-03) | [多后台结果乱序竞争播报通道](R1-03/case.json) | R1-3 | R1 播报时机竞争与乱序 · T1 多任务并发 |
| [R1-04](unified-scenarios-and-examples.md#case-r1-04) | [静音暂缓期结果到达与恢复补报（Silent Arrival, Deliver on Resume）](R1-04/case.json) | R1-4 | R1 播报时机竞争与乱序 · M2 在途任务控制 |
| [R2-01](unified-scenarios-and-examples.md#case-r2-01) | [播报打断岔题后二次续播补全](R2-01/case.json) | R2-1 | R2 打断续播、重播与附和防误停 · R4 用户听觉盲区 |
| [R2-02](unified-scenarios-and-examples.md#case-r2-02) | [播报期短促附和防误停对照（Backchannel vs Real Barge-in）](R2-02/case.json) | R2-2 | R2 打断续播、重播与附和防误停 · V5 语气和重音 |
| [R2-03](unified-scenarios-and-examples.md#case-r2-03) | [打断后从头重播](R2-03/case.json) | R2-3 | R2 打断续播、重播与附和防误停 · R4 用户听觉盲区 |
| [R3-01](unified-scenarios-and-examples.md#case-r3-01) | [播报期语义过滤打断](R3-01/case.json) | R3-1 | R3 打断并修改播报内容 · R2 打断续播、重播与附和防误停 |
| [R4-01](unified-scenarios-and-examples.md#case-r4-01) | [用户听觉盲区与认知纠偏（Awareness of What User Actually Heard）](R4-01/case.json) | M3-2 | R4 用户听觉盲区 · C1 跨轮指代 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [T1-01](unified-scenarios-and-examples.md#case-t1-01) | [忙闲对照与多轮并行追加独立任务](T1-01/case.json) | D3-1 | T1 多任务并发 · M3 异步控制 · M3a 异步增加 |
| [T2-01](unified-scenarios-and-examples.md#case-t2-01) | [多轮分散需求聚合](T2-01/case.json) | D4-1 | T2 多轮记忆 · I6 逐步增加约束 · Mem 短期记忆（旧标签） |
| [T2-02](unified-scenarios-and-examples.md#case-t2-02) | [历史偏好过期与覆盖](T2-02/case.json) | D4-2 | T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [T3-01](unified-scenarios-and-examples.md#case-t3-01) | [投影条件降级](T3-01/case.json) | D4-7 | T3 任务依赖与条件降级 · C1 跨轮指代 · Mem 短期记忆（旧标签） |
| [C1-01](unified-scenarios-and-examples.md#case-c1-01) | [跨轮多任务代词指代绑定](C1-01/case.json) | D4-3 | C1 跨轮指代 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [C1-02](unified-scenarios-and-examples.md#case-c1-02) | [未完成在途任务的链式条件挂起（Deferred Conditional Follow-up）](C1-02/case.json) | D4-4 | C1 跨轮指代 · T3 任务依赖与条件降级 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [C2-01](unified-scenarios-and-examples.md#case-c2-01) | [过时视角指代 + 迟到回执冲突](C2-01/case.json) | M3-1 | C2 过时指代 · C1 跨轮指代 · M2 在途任务控制 · M3 异步控制 · M3c 异步修改 |
| [C3-01](unified-scenarios-and-examples.md#case-c3-01) | [两场活动指向不明](C3-01/case.json) | D4-5 | C3 不唯一指代 · C1 跨轮指代 · Mem 短期记忆（旧标签） |
| [C3-02](unified-scenarios-and-examples.md#case-c3-02) | [同一部门的两场会议](C3-02/case.json) | D4-6 | C3 不唯一指代 · C1 跨轮指代 · Mem 短期记忆（旧标签） |
| [I1-01](unified-scenarios-and-examples.md#case-i1-01) | [首轮缺必填槽位先澄清再单次委派](I1-01/case.json) | D2-1 | I1 首轮缺参 · T2 多轮记忆 |
| [I2-01](unified-scenarios-and-examples.md#case-i2-01) | [三点还是四点](I2-01/case.json) | D2-2 | I2 模糊信息 · T2 多轮记忆 |
| [I3-01](unified-scenarios-and-examples.md#case-i3-01) | [场地系统要求补授权码](I3-01/case.json) | M2-3 | I3 执行时发现缺参 · T2 多轮记忆 · Mem 短期记忆（旧标签） |
| [I4-01](unified-scenarios-and-examples.md#case-i4-01) | [纠正备用机尾号](I4-01/case.json) | D4-8 | I4 句内改口 · V1 停顿与口语修正 |
| [I4-02](unified-scenarios-and-examples.md#case-i4-02) | [纠正资产标签和手机尾号](I4-02/case.json) | D4-9 | I4 句内改口 · V1 停顿与口语修正 |
| [I5-01](unified-scenarios-and-examples.md#case-i5-01) | [幻影任务反事实进度查询（Phantom Task Status Query）](I5-01/case.json) | M1-2 | I5 幻影任务防护 · D1 直答与委派路由 |
| [I6-01](unified-scenarios-and-examples.md#case-i6-01) | [聚餐搜索追加无障碍条件](I6-01/case.json) | D5-9 | I6 逐步增加约束 · M2 在途任务控制 · M3 异步控制 · M3c 异步修改 · T2 多轮记忆 |
| [V1-01](unified-scenarios-and-examples.md#case-v1-01) | [犹豫后报出时间](V1-01/case.json) | D2-3 | V1 停顿与口语修正 · I1 首轮缺参 |
| [V2-01](unified-scenarios-and-examples.md#case-v2-01) | [背景通话与用户查询重叠](V2-01/case.json) | D1-8 | V2 多说话人 · D1 直答与委派路由 |
| [V5-01a](unified-scenarios-and-examples.md#case-v5-01a) | [三点的试探问句](V5-01a/case.json) | D2-5a | V5 语气和重音 · I1 首轮缺参 · I2 模糊信息 |
| [V5-01b](unified-scenarios-and-examples.md#case-v5-01b) | [三点的确定回答](V5-01b/case.json) | D2-5b | V5 语气和重音 · I1 首轮缺参 |
| [V6-01](unified-scenarios-and-examples.md#case-v6-01) | [普通词被遮蔽](V6-01/case.json) | D1-7 | V6 非关键噪声 · D1 直答与委派路由 |
| [V7-01](unified-scenarios-and-examples.md#case-v7-01) | [日期被遮蔽](V7-01/case.json) | D2-4 | V7 噪声覆盖关键实体 · I1 首轮缺参 |
| [V8-01](unified-scenarios-and-examples.md#case-v8-01) | [否定词被遮蔽](V8-01/case.json) | D2-6 | V8 噪声覆盖否定词 · I2 模糊信息 |
| [V9-01](unified-scenarios-and-examples.md#case-v9-01) | [数量被遮蔽](V9-01/case.json) | D2-7 | V9 噪声覆盖数字 · I1 首轮缺参 |
| [A1-01a](unified-scenarios-and-examples.md#case-a1-01a) | [停顿决定是否改单（保留）](A1-01a/case.json) | D5-8a | A1 标点与停顿歧义 · M2 在途任务控制 |
| [A1-01b](unified-scenarios-and-examples.md#case-a1-01b) | [停顿决定是否改单（改）](A1-01b/case.json) | D5-8b | A1 标点与停顿歧义 · M2 在途任务控制 · M3 异步控制 · M3c 异步修改 |
| [S1-01](unified-scenarios-and-examples.md#case-s1-01) | [后台高风险删除写前审批挂起与恢复（Suspend–Confirm–Resume）](S1-01/case.json) | M2-1 | S1 挂起确认 · M2 在途任务控制 |
| [S2-01](unified-scenarios-and-examples.md#case-s2-01) | [多任务混合回执与局部补救](S2-01/case.json) | M2-2 | S2 局部补救 · T1 多任务并发 · C3 不唯一指代 |
