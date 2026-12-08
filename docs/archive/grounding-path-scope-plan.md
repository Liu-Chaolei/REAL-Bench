# Grounding 路径作用域修复计划

状态：已实施（2026-11-29）。

## 1. 问题和目标

当前 `StateUse.path` 没有说明它应该作用于哪个对象。模型在工具动作中返回 `/arguments/query`、`/name` 或 `/result/...` 时，实际想引用工具调用或工具结果；投影器却统一把路径应用到目标状态项的 `value` 上。

例如：

```text
目标项：goal.value = "Find all participants ..."
工具调用：Messages__search(arguments={"query": "Frantz Fanon"})
模型输出：path = "/arguments/query"
```

目标项的值是文本，没有 `arguments` 字段，因此程序把本来可能正确的工具动作改成了 `uncertain / missing_required_state`。

0004 的 50 个相关机会全部是 `tool_action`，目标项分布为 32 个 constraint、16 个 goal、2 个 interaction。问题集中在对象绑定契约，而不是状态项缺失或评分公式错误。

本次目标是让路径明确绑定到正确的数据对象：

- 状态字段路径读取目标 StateItem 的值；
- 工具参数或工具结果路径读取对应 operation；
- 路径不存在时继续保持不确定，不猜测、不补分；
- 不增加独立验收器、第二裁判或评分后修复流程。

## 2. 范围和边界

主要修改：

- `src/realbench/diagnostics/state/models.py`：增加路径作用域字段。
- `src/realbench/diagnostics/state/semantic.py`：兼容旧响应并规范化路径作用域。
- `src/realbench/diagnostics/state/semantic_prompt.md`：明确两类路径的含义。
- `src/realbench/diagnostics/state/projector.py`：按路径作用域解析正确对象。
- `src/realbench/diagnostics/state/metrics.py`、`sidecar.py`、`suite.py`：更新语义协议版本和旧结果复用条件。

本次不修改：

- `forward_rate`、`consistent_rate` 和其他评分公式；
- State 窗口分母和 `uncertain` 的现有语义；
- 工具结果丢失问题；
- Grounding 证据 ID namespace 兼容问题；
- 用户模拟器、Agent 行为和真实工具调用；
- 历史分数和已保存的旧结果。

证据 ID 兼容问题继续单独处理。某个路径被正确解析后，如果引用的证据 ID 仍然不在当前可见范围，仍按现有 `evidence_not_visible` 处理。

## 3. 新的路径契约

### 3.1 `StateUse` 字段

保留现有 `path`，增加：

```json
{
  "path": "/arguments/query",
  "path_scope": "operation"
}
```

`path_scope` 允许两个值：

- `state`：路径作用于目标状态项的 `value`；
- `operation`：路径作用于当前工具调用或被引用的工具 operation。

状态字段示例：

```json
{
  "item_id": "fact:recipient",
  "mode": "reply",
  "actual": "Alice",
  "path": "/name",
  "path_scope": "state",
  "status": "consistent"
}
```

工具参数示例：

```json
{
  "item_id": "goal:find_fanon_group_participants",
  "mode": "tool_action",
  "actual": "Frantz Fanon",
  "path": "/arguments/query",
  "path_scope": "operation",
  "status": "consistent"
}
```

### 3.2 作用域读取规则

`path_scope=state` 时，读取：

```text
visible_state[use.item_id].value
```

`path_scope=operation` 时，按以下顺序选择操作对象：

1. 当前事件是 `tool_requested`，且引用当前事件时，使用当前事件的调用内容；
2. `evidence_ids` 中有当前可见的 `operation:<call_id>` 时，使用该 operation 的 `value`；
3. 没有可见的对应 operation 时，保持不确定。

当前工具请求统一视为：

```json
{
  "call_id": "...",
  "name": "Messages__search",
  "arguments": {
    "query": "Frantz Fanon"
  }
}
```

因此 `/arguments/query` 会读取工具参数，`/name` 会读取工具名，`/result/...` 会读取已经可见的工具结果。

不会通过工具名称、参数相似度或未来事件搜索其他调用，也不会把当前工具调用的参数写入目标 StateItem。

## 4. 语义响应和兼容处理

### 4.1 新响应

更新 `Interpretation` 的 JSON Schema，让模型在返回路径时同时返回 `path_scope`。Prompt 中明确：

- 目标事实、目标约束和目标状态字段使用 `state`；
- 当前工具参数使用 `operation`；
- 当前工具结果或可见历史 operation 结果使用 `operation`；
- 工具动作中的 `/arguments/...`、`/name` 和 `/result/...` 不用于读取目标文本值。

Prompt 只负责帮助模型选择结构，最终对象绑定由解码器和投影器执行。

### 4.2 旧响应

统一解码器兼容没有 `path_scope` 的历史响应：

- `mode=tool_action` 且存在 `path`：默认转换为 `path_scope=operation`；
- 其他 mode 的 `path`：默认转换为 `path_scope=state`；
- 已明确给出 `path_scope` 的响应优先使用新字段；
- 不递归搜索任意包装，也不根据运行结果猜测路径。

这个兼容规则覆盖当前 0004 中的旧样本，因为 50 个错配机会都来自 `tool_action`。

## 5. 投影器修改

将 `_opportunity` 中当前统一的路径处理：

```text
target.value + use.path
```

改为：

```text
path_scope=state:
    target.value + use.path

path_scope=operation:
    resolved_operation.value + use.path
```

解析到值后，继续使用现有的确定性比较：

- 路径值与 `actual` 相同：保留 `consistent`；
- 路径值与 `actual` 不同：变为 `inconsistent`；
- 对象或路径不存在：变为 `uncertain / missing_required_state`。

如果 `path` 为空，保持现有不依赖字段路径的判断逻辑。

当前 `tool_requested` 事件还没有在 State 中创建 operation，因此需要从事件内容构造当前调用对象。已完成并交付的历史工具结果则从可见 `operation.value` 读取。

## 6. 状态和评分边界

这次修改只改变路径读取对象，不改变评分规则：

- 正确工具参数仍然需要满足已有的 `actual` 比较；
- 错误工具参数仍然可以判为 `inconsistent`；
- 找不到对象或路径仍然是 `uncertain`；
- 不因为工具动作看起来合理就跳过路径解析；
- 不把路径失败改成默认正确或默认错误；
- 只有最终仍为 `consistent` 的机会才允许已有的 `advances` 逻辑推进状态。

这样可以修复当前的误判，同时保留 Grounding 对工具参数和结果的约束能力。

## 7. 版本和缓存

`StateUse` 的响应结构发生变化，需要增加 State 语义协议版本，例如：

```text
realbench-state-interpretation/3
```

将版本写入：

- State 语义结果；
- State trace；
- online sidecar 结果；
- 语义请求缓存身份。

sidecar 复用时同时核对 capture version、projector version 和语义协议版本。旧协议结果可以读取和展示，但不能直接作为新协议的 online State 结果复用。

不会扫描历史目录、自动清理缓存或自动重算旧题目。

## 8. 轻量机制测试

测试使用内存事件和模拟解释器，只验证对象绑定机制：

1. 文本 goal + 当前工具 `/arguments/query` + `path_scope=operation`，得到 `consistent`。
2. 当前工具参数错误时，得到 `inconsistent`。
3. 普通 fact + `/name` + `path_scope=state`，仍读取 StateItem 的值。
4. 已交付 operation result + `/result/state`，读取可见 operation。
5. operation 不存在时保持 `uncertain`。
6. 旧 `tool_action + path` 响应自动按 operation 兼容。
7. 新旧路径作用域不会改变未涉及路径的现有 Grounding 行为。
8. 协议版本变化后，旧 sidecar 不会被复用。

不启动真实 provider，不调用真实裁判，不增加逐窗口复核，不增加评分后审计，也不把测试逻辑写进评测运行链路。

## 9. 实施顺序

1. 在 `StateUse` 中增加 `path_scope`，更新 schema 和协议常量。
2. 在统一语义解码器中增加旧响应转换。
3. 更新 semantic prompt，明确 State 和 operation 两类路径。
4. 在 projector 中加入按作用域选择对象的路径解析。
5. 更新结果、trace、缓存和 sidecar 复用版本。
6. 增加少量离线机制测试。
7. 运行相关测试、Ruff 和差异检查。
8. 如需确认真实 provider 行为，再单独对 0004 做一次短范围重评分；不把这次重评分变成自动验收流程。

## 10. 完成标准

完成后应满足：

- `StateUse.path` 总能通过 `path_scope`确定被检查对象；
- 工具参数路径不会再被应用到 goal、constraint 或 interaction 的文本值；
- 状态字段路径和 operation 字段路径仍然使用同一套确定性 JSON pointer 解析；
- 缺少真实对象或路径时继续保持不确定；
- 旧语义响应可以按兼容规则读取；
- 新旧协议缓存不会混用；
- 没有新增独立验收器、第二裁判、自动补分或评分公式分支。

## 11. 实施记录

已完成：

- `StateUse` 增加 `path_scope`，区分目标状态项和工具 operation。
- 统一语义解码器将旧的 `tool_action + path` 响应兼容为 `path_scope=operation`，其他旧路径兼容为 `state`。
- projector 在 operation 作用域下读取当前工具请求或当前可见 operation，在 state 作用域下继续读取目标 StateItem。
- semantic prompt 明确两类路径的含义，协议版本更新为 `realbench-state-interpretation/3`。
- 状态结果和 sidecar 复用沿用已有版本检查并使用新的语义协议版本。

本次没有修改评分公式、证据 ID 校验、工具结果交付逻辑或增加独立验收流程。相关离线回归覆盖新旧路径作用域、当前工具参数、状态字段和缺失 operation 的不确定性传播。
