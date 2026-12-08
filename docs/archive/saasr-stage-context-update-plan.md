# SAASR 阶段上下文更新修复计划

状态：已实施并完成针对性离线验证。下文保留修复设计，实施结果见第 10 节。

## 1. 问题与目标

Gaia2 的连续任务通过已有阶段控制器释放后续请求。用户模拟器在提出新请求时，需要同步更新自己的当前目标，才能依据新阶段的信息继续对话、判断完成并发出 STOP。

standard 非实时路径在语音合成完成后会执行两项更新：

1. 将完整阶段请求加入 `_released_scenario_facts`。
2. 调用 `UserSimulator.scenario_stage_context()`，向 `state.system_messages` 追加当前阶段提示。

修复前，SAASR 非实时路径在 `_generate_saasr_first_segment()` 返回首段语音后直接返回，绕过了上述更新。新请求虽然已经通过音频进入对话，用户模拟器却没有收到明确的当前阶段提示。这可能促使它在后续阶段重新追问旧目标。

另外，修复前实时路径的 `_take_generation()` 使用 `message.content` 更新上下文。对于 SAASR 多句请求，这个字段可能只有第一句，需要同时确保实时提交时使用完整请求。

目标：复用 standard 已有的阶段更新机制，使 standard 和 SAASR 在请求准备成功或正式提交时，使用完整请求更新用户上下文。

本次修复与已完成的“删除静默主动问询”修改相互独立。阶段更新解决用户当前依据哪个任务回应，静默策略解决何时允许生成用户发言。

## 2. 实现原则与范围

- 依靠现有生成、提交和阶段控制机制完成修复。
- 只增加一个小的共用状态更新函数，并接入必要调用位置。
- 不新增运行时验收器、检查流水线、定时扫描、阶段评分或额外模型调用。
- 不新增独立状态机、阶段提交账本或持久化协议。
- 不修改任务正文、参考答案、评分规则、时限和供应商配置。
- 保留之前的对话作为背景，通过当前阶段系统提示明确新目标。
- 完整请求只来自已经释放的当前阶段；不提前暴露未来阶段。

主要实现文件：

- [user_simulator_streaming.py](../../src/realbench/user/user_simulator_streaming.py)：共用更新函数及生成、提交路径接入。
- [user_simulator.py](../../src/realbench/user/user_simulator.py)：复用 `scenario_stage_context()`，预计无需修改其提示内容。

## 3. 共用阶段更新函数

在 `VoiceStreamingUserSimulator` 中提取私有辅助函数，建议命名：

```python
_record_released_scenario_input(state, event_id, full_request)
```

函数只负责两项状态更新：

```python
self._released_scenario_facts.append(full_request)
reminder = UserSimulator.scenario_stage_context(self, event_id, full_request)
if reminder is not None:
    state.system_messages.append(reminder)
```

继续使用现有提示语义：上一阶段已经结束；当前请求是新请求；此前请求和对话仅作为背景；按当前请求应用完成与 STOP 规则。

该函数不负责生成文本、合成音频、检查任务是否完成或推进下一阶段。调用方负责选择正确的提交时机和完整请求文本。

standard 非实时路径原有的重复代码替换为一次辅助函数调用。实时提交路径也复用这一函数；实时路径已有的 `Additional user information now available` 提示可保留在原提交位置，避免扩大重构范围。

## 4. SAASR 非实时路径接入

### 4.1 调用顺序

当前分支直接返回：

```python
if self.saasr_session is not None:
    return self._generate_saasr_first_segment(user_message, state)
```

调整为：

1. 在 SAASR 切句前保存完整的 `user_message.content`。
2. 按原机制生成首段语音。
3. 首段可播放音频成功返回后，如果本次属于非实时的阶段请求，调用共用更新函数。
4. 返回首段语音，后续句子继续通过现有 SAASR 队列播放。

示意代码如下，具体成功条件使用现有消息和音频返回契约：

```python
full_request = user_message.content
first_message, state = self._generate_saasr_first_segment(user_message, state)

if scripted_input is not None and not self.realtime_generation:
    if first_segment_is_ready:
        self._record_released_scenario_input(
            state, scripted_input[0], full_request
        )

return first_message, state
```

`first_segment_is_ready` 仅表示示意条件，不引入新的检查组件。实现时直接判断已有返回消息是否携带成功生成的可播放音频，避免将取消后返回的原始文本误认为生成成功。

### 4.2 成功与失败边界

- 首段音频成功就绪：更新当前阶段上下文，然后进入现有播放流程。
- 合成抛出异常：沿用现有错误处理，不执行更新。
- 取消或未取得首段音频：不执行更新，不凭原始文本推进阶段上下文。
- 后续句子到达：只加入播放队列，不重复追加阶段提示。
- 后续播放被打断：继续由现有阶段交付和重发机制处理，本次不另建重试、去重或回滚系统。

更新的是用户模拟器知道自己正在提出的请求，不代表 Agent 已经完整听到，也不代表任务完成。

## 5. 完整请求文本的来源

阶段提示必须包含完整请求，不能使用 SAASR 首段的 `message.content` 代替整段文本。

例如请求包含“创建事件、指定时间、使用联系人地址、反馈标签”四项要求，即使第一段音频只播放“创建事件”，当前阶段上下文也必须保留完整四项要求。

文本来源约定：

- 固定阶段请求：使用已经释放的完整请求。
- 动态后续请求：使用现有流程已经接受的完整改写文本。
- 不从语音转写重建请求，不从首句补猜余下要求。
- 不在这次修复中增加新的语义审核；沿用动态请求原有的生成和接受流程。

非实时 SAASR 路径可直接使用切句前的完整 `user_message.content`。standard 非实时路径也使用该完整语义文本更新上下文，确保启用动态改写时，当前提示与本次实际提出的完整请求一致。

## 6. 实时提交路径的处理

实时路径继续在 `_take_generation()` 中更新正式状态，不在后台准备线程中更新。

现有流程已经在此处完成生成结果接收、有效性处理、阶段事件 ID 对照及队列取出。复用这些机制即可，不新增一层提交审核。

对于阶段请求，完整文本按以下来源取得：

1. 如果已有 `dynamic_followup` 元数据记录了本次完整生成文本，使用 `generated_utterance`；动态生成失败后沿用原请求的情况也使用现有回退结果。
2. 否则使用阶段队列中保存的完整 `source_text`。

这两种文本都已经存在于当前流程，无需新增完整请求存储结构或新的序列化字段。SAASR 首段消息继续只承载第一段实际语音文本。

提交被取消、作废或失败时，正式用户上下文不更新。一次被接受的阶段生成提交只调用一次更新函数，后续音频片段不再调用。

## 7. 阶段推进与交付边界

各项职责保持清晰：

- 当前阶段提示：由用户模拟器在请求准备成功或提交时更新。
- 新阶段释放：由 `ScenarioStages.release()` 控制。
- 实际音频交付：由 `ScenarioStages.delivered()` 记录。
- 完成与 STOP：继续使用现有用户生成和阶段控制逻辑。

不把“阶段提示已更新”作为 Agent 听完请求或完成任务的证据，不修改 `awaiting_delivery`、阶段完成标记或奖励。

普通回复、backchannel 和工具回复没有阶段请求身份，不执行此次阶段更新。

## 8. 轻量离线验证

使用现有假 TTS、假 SAASR stream 和可控 Future，在测试目录中覆盖以下边界：

1. **多句阶段请求**：仅首句音频返回时，已释放事实及当前阶段提示包含完整请求；取后续分句不会重复更新。
2. **动态改写**：上下文使用完整的已接受改写文本，不退回原文或截断为首句。
3. **失败与取消**：未取得首段音频，或实时生成结果未被提交时，不更新正式上下文。
4. **原路径兼容**：standard 非实时和实时提交仍正常更新；普通回复不产生阶段提示。

优先扩展现有测试文件：

- [test_saasr_stream.py](../../tests/test_voice/test_saasr_stream.py)
- [test_async_user_generation.py](../../tests/test_streaming/test_async_user_generation.py)
- 必要时复用 [test_scenario_voice.py](../../tests/test_streaming/test_scenario_voice.py) 的阶段样例。

只运行相关离线回归、Ruff 和差异检查。上述检查全部留在开发测试中，不进入评测运行链路。此次不安排完整三题长跑、全数据集重评、额外裁判调用或新的验收系统。

如实现过程中需要遵循仓库已有的数据或参考验证要求，复用现有工具完成必要范围验证，不新增规则，不手工改写封印。

## 9. 实施顺序与完成标准

1. 提取共用阶段上下文更新函数，替换 standard 原有重复代码。
2. 接入 SAASR 非实时分支，确保成功取得首段音频后更新完整请求。
3. 调整实时提交处的完整文本选择，复用已有动态元数据和队列原文。
4. 补充少量离线用例，运行相关检查。
5. 按项目现有方式更新用户模拟器运行版本，区分新旧行为；不增加新版本体系。
6. 核对差异，确认未重新引入静默主动问询，未加入评分或运行时验收逻辑。

完成标准：SAASR 和 standard 都能在既有提交时机把完整的新阶段请求写入用户上下文；失败生成不提前更新；音频分段不导致目标截断或逐段重复更新。

本修复解决阶段上下文缺失，不预先承诺修复后整题耗时或正确率。实际改善需要后续在用户要求时，通过相同配置的真实运行观察。

## 10. 实施结果

- 已增加 `_record_released_scenario_input()`，复用现有阶段提示与已释放信息列表。
- standard 和 SAASR 非实时路径在音频成功就绪后，使用切句前的完整请求调用共用更新函数；动态改写使用本次实际生成的完整文本。
- 实时路径在原提交位置从 `dynamic_followup.generated_utterance` 或阶段队列原文取得完整请求。准备期间不更新正式用户上下文。
- 实时 SAASR 阶段请求未携带首段音频时，沿用现有生成作废与回收机制，不消耗阶段队列，不更新阶段提示。
- 后续分句只进入现有音频队列；普通回复不调用阶段更新函数。
- 用户模拟器版本已更新为 `v1.8`。

验证结果：125 项相关离线测试通过；Ruff 检查、格式检查、差异检查与 `realbench check-data` 通过。0004、0006、0011 三道参考样例的执行与严格回放均通过。样例验证报告保存于本地运行目录的 `validation-saasr-stage-context/reference-verification.json`。

上述验证均在开发测试或现有参考工具中执行，没有向评测系统加入新的验收模块或评分检查，没有新增模型调用或重跑真实语音评测。
