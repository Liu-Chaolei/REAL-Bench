# State 语义响应格式修复计划

状态：已实施（2026-11-29）。

## 1. 问题和目标

`forward_rate` 没有独立的裁判输出。它由 State 语义解释结果中的推进信息投影为窗口状态，再由已有指标汇总计算。

当前真正不稳定的是模型调用层到 State 解释层之间的响应协议：调用层只要求模型返回普通 JSON，`SemanticInterpreter` 收到字符串后才尝试将其转换为 `Interpretation`。因此，模型返回合法 JSON 但包含错误字段、错误枚举、错误类型或 provider 包装层时，问题会在最后才暴露。

这会造成以下结果：

- 语义解释抛出 `ValidationError`，对应窗口被标记为不可评分。
- `forward_rate` 的有效窗口数量减少，结果看起来像推进率异常，但公式本身没有出错。
- 当前投影器只保存异常类型，无法知道具体是哪个字段不符合协议。

本次目标是让模型调用天然遵守已有的 `Interpretation` 结构，并让 State 只消费已经解码的语义对象。目标依靠结构化响应协议、统一适配器和类型化反序列化实现，不新增逐窗口验收、额外裁判或评分后修复流程。

## 2. 范围和边界

主要修改以下现有边界：

- `src/realbench/diagnostics/model.py`：为 State 语义请求提供结构化响应协议入口。
- `src/realbench/diagnostics/state/semantic.py`：集中处理 provider 响应解码和已知传输包装。
- `src/realbench/diagnostics/state/models.py`：作为 `Interpretation` 的唯一语义结构来源，必要时增加传输层 wire model。
- `src/realbench/diagnostics/state/projector.py`：记录细化后的格式错误，但不改变推进和 Grounding 评分规则。
- `src/realbench/diagnostics/state/metrics.py`、`suite.py`：携带协议版本并避免复用旧协议产物。

本次不修改：

- `forward_rate` 和 `consistent_rate` 的计算公式；
- 有效窗口、`uncertain`、`scoreable` 的现有语义；
- 工具结果交付、Grounding 字段路径和证据 ID 逻辑；
- 用户模拟器、Agent 行为和真实工具调用；
- 既有的额外裁判调用；
- 历史结果文件和旧分数。

## 3. 统一响应协议

### 3.1 语义对象

`Interpretation` 继续作为唯一的语义输出结构，字段保持现有定义：

```json
{
  "updates": [],
  "uses": [],
  "fulfills": [],
  "advances": [],
  "regresses": [],
  "related_items": [],
  "greeting": false,
  "uncertain": false
}
```

所有嵌套对象继续使用现有的 `ItemUpdate`、`StateUse` 和 `Fulfillment` 类型。不要为了兼容模型而放宽语义枚举、把任意字符串转成合法状态，或允许未知字段静默进入状态。

### 3.2 已知传输包装

增加一个很薄的 wire 解码层，允许以下两种输入：

1. 直接的 `Interpretation` 对象；
2. provider 添加已知传输元数据的对象，例如：

```json
{
  "type": "json_object",
  "updates": [],
  "uses": []
}
```

解码器只移除明确属于传输层的字段，例如 `type`。对于未知的 `output`、`result`、`answer` 等包装，不猜测其含义，也不递归搜索其中可能的语义对象。

解码完成后只输出一个 `Interpretation` 实例。后续投影器不再处理 provider 格式差异。

## 4. 模型调用机制

### 4.1 原生结构化响应优先

State 语义调用使用 `Interpretation` 的 JSON Schema 作为响应协议：

- provider 支持 JSON Schema 时，发送原生 `json_schema` 响应格式；
- provider 只支持 JSON Object 时，发送 `json_object`，同时使用同一个本地解码器；
- provider 不支持结构化响应参数时，保留普通 JSON 兼容路径，但仍必须经过统一解码器。

具体 provider 能力由模型调用层处理，不把判断散落到 `SemanticInterpreter` 或投影器中。配置可以提供结构化模式的显式选项，默认使用兼容模式，避免把 provider 特性写死在 State 评分逻辑里。

### 4.2 不增加修复循环

本次不添加无限重试或逐窗口的“重新让裁判修 JSON”流程。结构化响应协议是主要保证；如果 provider 仍返回不符合协议的结果，统一解码器返回格式错误，沿用现有不确定性机制。

这样可以确保：

- 不因格式修复增加大量模型请求；
- 不增加独立的验收阶段；
- 不把模型猜测结果强行写入状态；
- 不改变有效窗口的统计定义。

### 4.3 缓存边界

只有通过统一解码的响应才写入 State 语义缓存。缓存身份需要包含：

- `Interpretation` schema；
- 语义响应协议版本；
- provider 结构化模式；
- 解码器实现版本。

无效响应不作为有效语义结果缓存。缓存读取时使用同一解码协议，保证历史缓存不会绕过新的响应边界。

## 5. 错误处理

增加一个轻量的 State 语义格式错误类型，至少包含：

- 错误类别，例如 `json_decode_error`、`unknown_envelope`、`schema_error`、`truncated_response`；
- Pydantic 或 JSON Schema 的字段路径；
- 原始事件 ID。

例如：

```json
{
  "event_id": "request:...",
  "reason": "interpretation_format_error",
  "path": "uses[0].status",
  "error_type": "literal_error"
}
```

只记录紧凑的结构化错误信息，不把完整模型输出写进正式评分结果，也不建立独立响应巡检系统。

如果解码失败：

1. 当前事件保持 `uncertain`；
2. 当前窗口保持不可评分；
3. 后续事件继续按顺序处理；
4. 不补写 `advances`、`uses`、`fulfills`；
5. 不把格式错误转换成成功、失败或默认的 `stagnated` 语义。

`forward_rate` 仍然只使用现有投影结果。格式错误不会被补入正确或错误分子，也不会通过放宽分母来掩盖问题。

## 6. 版本和旧结果复用

增加独立的语义响应协议版本，例如：

```text
realbench-state-interpretation/2
```

State 结果、状态轨迹和缓存中保存该版本。在线 sidecar 复用结果时，继续检查已有的 capture version 和 projector version，并额外检查语义响应协议版本。

旧协议结果仍然可以读取和展示，但不作为新协议下的在线评分结果复用。不会扫描历史目录、自动清理旧缓存或自动重算历史题目。

## 7. 轻量离线测试

测试只覆盖协议机制和现有投影边界，不启动真实 provider，不加入评测运行链路：

1. 直接 `Interpretation` JSON 可以解码。
2. `type: json_object` 这类已知传输包装可以解码。
3. 未知包装不会被猜测或递归提取。
4. 未知语义字段不会被静默删除。
5. 错误枚举、错误类型和截断 JSON 会得到明确的格式错误。
6. 格式错误事件会保持 `uncertain`，不会伪造推进结果。
7. 结构化响应参数被传到模型调用边界。
8. 协议版本变化后，旧 State sidecar 不会被复用。
9. 有效缓存可以正常读取，并得到同一个规范化 `Interpretation`。

优先扩展：

- `tests/test_diagnostics/test_state_interaction.py`；
- `tests/test_diagnostics/test_model.py`；
- `tests/test_diagnostics/test_streamed_evidence.py`。

只运行这些相关离线测试、Ruff 和差异检查。不新增全量数据验收，不调用真实裁判，不加入额外的模型交叉检查。

## 8. 实施顺序

1. 固定 `Interpretation` 为语义响应协议，并设计 wire 解码器。
2. 在 `DiagnosticJsonModel` 增加结构化响应入口，统一处理 provider 模式。
3. 将 `SemanticInterpreter` 改为消费解码后的 `Interpretation` 对象。
4. 在投影器中记录结构化格式错误，但保持现有不确定性和评分行为。
5. 增加语义响应协议版本、缓存身份和 sidecar 复用条件。
6. 增加少量离线机制测试。
7. 运行相关测试、Ruff 和差异检查。
8. 最后使用 0004 做一次短范围重评分，观察格式错误数量和 State 结果变化；不把重评分写成自动验收流程。

## 9. 完成标准

完成后，State 语义结果应满足：

- 模型调用有明确的结构化响应协议；
- 已知 provider 包装可以统一转换；
- 未知结构不会被猜测或静默修复；
- 投影器只接收类型化的 `Interpretation`；
- 格式失败仍然保持不确定，不污染推进或 Grounding 分数；
- 旧协议结果不会被误当成新协议结果复用；
- 整个实现没有新增独立验收器、逐窗口审核、第二裁判或自动修复系统。

## 10. 实施记录

已完成：

- `ModelProfile` 增加结构化响应模式。State 语义请求优先使用 JSON Schema；provider 明确不支持时只做一次传输层回退到 JSON Object。
- `DiagnosticJsonModel` 将响应格式纳入缓存身份，State 语义缓存使用新的 `realbench-json/3` 调用实现标识。
- `semantic.py` 增加统一解码器，只接受直接 `Interpretation` 或已知的 `type: json_object` 传输包装。未知包装、错误类型和错误枚举不会被猜测或静默删除。
- 格式错误使用紧凑的错误码、字段路径和错误类型写入 State 事件问题；投影器继续沿用原有 `uncertain` 和不可评分行为。
- State 结果、轨迹和 sidecar 复用条件增加 `realbench-state-interpretation/2` 协议版本，旧协议产物不会直接复用。
- 未增加额外裁判、逐窗口验收、自动格式修复或评分公式分支。

针对性验证覆盖响应包装、schema 字段路径、协议版本、结构化响应模式、缓存复用边界和 State 不确定性传播。已完成 94 项 State、模型、流式证据和 runner 相关测试，以及 60 项 conciseness/interaction/model 回归和 84 项 intent 回归；相关 Ruff、差异检查、数据检查和三个 Gaia2 参考回放均通过。下一步可进行一次 0004 短范围重评分，观察实际 provider 的格式错误变化。
