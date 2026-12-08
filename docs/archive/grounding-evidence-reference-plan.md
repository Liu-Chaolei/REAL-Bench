# Grounding 证据引用 ID 修复计划

状态：已实施（2026-11-29）。

## 1. 问题和目标

`StateUse.evidence_ids` 目前混用了两类引用：

- 事件来源 ID，例如 `request:...`、`delivered:...`、`dialogue:...`；
- 当前可见 State 对象 ID，例如 `operation:...`、`goal:...`、`constraint:...`。

本地校验器只收集事件来源 ID，因此模型引用了一个确实存在且当前可见的 `operation:<id>` 或 `constraint:<id>` 时，仍然被判为 `evidence_not_visible`。

0004 中的 21 个机会属于这个问题。目标是让本地校验接受所有当前可见的合法引用，同时保持时间顺序、组件可见性和现有 Grounding 评分规则。

## 2. 范围和边界

主要修改：

- `src/realbench/diagnostics/state/projector.py`：增加统一可见引用解析，并让 Grounding 校验使用它。
- `src/realbench/diagnostics/state/semantic.py`：必要时增加引用协议兼容信息。
- `src/realbench/diagnostics/state/metrics.py`、`sidecar.py`、`suite.py`：按现有机制更新协议或缓存版本。
- `tests/test_diagnostics/test_state_interaction.py`：增加少量命名空间和可见性回归。

本次不修改：

- Grounding 评分公式和分母；
- `uncertain`、`evidence_not_visible` 的现有评分含义；
- State 路径作用域机制；
- 工具结果交付逻辑；
- Grounding 字段路径解析；
- 用户模拟器、Agent 行为和工具调用；
- 历史分数。

不增加独立验收器、全量轨迹巡检、第二裁判或评分后自动修复流程。

## 3. 统一可见引用解析器

增加一个只依赖当前 `visible` State 的内部解析函数，例如：

```python
resolve_visible_reference(reference_id, visible_state, current_event)
```

它依次识别：

1. 当前事件 ID；
2. 当前可见对话事件 ID；
3. 可见 StateItem 的自身 ID；
4. 可见 StateItem 的 `source_refs`。

StateItem 自身 ID包括：

```text
goal:<id>
constraint:<id>
fact:<id>
interaction:<id>
operation:<call_id>
```

解析成功时返回命名空间、引用 ID 和可见对象；解析失败返回 `None`。解析器不读取最终 State、未来事件或原始私有 State。

## 4. `evidence_ids` 校验

将当前基于集合的判断：

```python
allowed = source_refs + dialogue_ids
```

改为逐个调用统一解析器：

```text
每个 evidence_id
    → resolve_visible_reference()
    → 成功则保留
    → 失败则标记 evidence_not_visible
```

以下引用应被接受：

- `request:`、`delivered:`、`dialogue:` 等可见事件 ID；
- 当前可见的 `operation:<id>`；
- 当前可见的 `goal:`、`constraint:`、`fact:`、`interaction:`；
- 当前正在处理的事件 ID。

以下引用继续被拒绝：

- 私有组件的 StateItem ID；
- 尚未发生的事件 ID；
- 不存在的 ID；
- 只在最终 State 中出现、当前时刻尚不可见的 ID。

一个机会包含多个引用时逐个解析。只要有一个引用不可见，继续沿用当前规则，将整个机会标记为 `uncertain / evidence_not_visible`。

## 5. operation 路径解析复用

当前 `path_scope=operation` 的 operation 查找也改为复用同一个解析器：

```text
evidence_id
    → resolve_visible_reference()
    → 确认引用的是 operation
    → 读取 operation.value
    → 解析 /arguments/... 或 /result/...
```

这样证据 ID 校验和 operation 路径解析使用同一个命名空间规则，避免一个地方接受 `operation:<id>`、另一个地方拒绝它。

路径读取仍然遵守现有规则：对象或路径不存在时保持不确定，不通过搜索其他 operation 或未来事件来补齐。

## 6. 可见性和时间边界

解析器只使用当前事件传入的 `visible_state`：

- backend operation 对前端不可见时继续拒绝；
- 当前事件之后产生的 operation 继续拒绝；
- operation 已执行但尚未交付时继续遵守现有可见性；
- StateItem 的自身 ID只有在该对象出现在当前 `visible_state` 中时才有效。

这次修复只扩大当前可见对象的合法引用类型，不扩大对象的可见范围。

## 7. 版本和历史缓存

如果现有 sidecar 缓存需要区分这次语义变化，则递增 State 语义协议版本，例如：

```text
realbench-state-interpretation/4
```

新版本写入 State 结果、trace、缓存身份和在线 sidecar 复用条件。旧结果仍可读取和展示，但不会作为新版本在线结果直接复用。

不会扫描历史目录、自动清理旧缓存或自动重算历史题目。

## 8. 轻量机制测试

使用内存 State、事件和模拟解释器测试：

1. 可见 `operation:<id>` 被 `evidence_ids` 接受。
2. 可见 `constraint:<id>`、`goal:<id>` 被接受。
3. `request:<id>` 和 `delivered:<id>` 继续被接受。
4. 当前事件 ID 被接受。
5. 私有 operation 和未来 operation 被拒绝。
6. 一个引用列表中混入不可见 ID 时仍保持 `evidence_not_visible`。
7. operation 路径解析和 evidence ID 校验使用同一引用对象。
8. 现有 State 路径和 Grounding 评分行为不受影响。

不调用真实裁判，不进行全量评测，不增加评测运行链路中的检查步骤。

## 9. 实施顺序

1. 实现统一可见引用解析器。
2. 替换 `evidence_ids` 的本地允许集合判断。
3. 让 operation 路径解析复用引用解析器。
4. 按现有缓存机制更新语义协议版本。
5. 增加少量离线机制测试。
6. 运行相关测试、Ruff 和差异检查。

## 10. 完成标准

完成后应满足：

- 当前可见的 StateItem ID 和事件来源 ID都能被正确识别；
- 私有、未来和不存在的引用仍然被拒绝；
- `evidence_ids` 和 operation 路径解析使用同一命名空间机制；
- Grounding 评分公式、分母和不确定性规则保持不变；
- 没有新增独立验收器、第二裁判、自动补分或全量巡检流程。

## 11. 实施记录

已完成：

- projector 增加统一可见引用解析器，接受当前可见 StateItem 自身 ID、可见事件 ID、`source_refs` 和当前事件 ID。
- `evidence_ids` 校验和 `path_scope=operation` 的 operation 查找共用同一解析器。
- 私有 operation、未来引用和不存在的 ID 继续产生 `evidence_not_visible`。
- State 语义协议更新为 `realbench-state-interpretation/4`，旧 sidecar 不会直接复用。
- 增加了可见 State ID、可见 operation ID、私有 operation 和 operation 路径解析回归。

没有修改 Grounding 评分公式、证据可见性边界或其他评测阶段逻辑。
