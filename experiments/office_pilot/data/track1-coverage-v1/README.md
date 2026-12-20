# Track 1 分类覆盖试题

共 53 题。原有 32 题按原 ID 运行，音频引用同级目录 track1-dmr-v1。21 道新题以 X 开头。每道新题的 prototype 表示参考的旧题结构，coverage 允许多标签。沿用 v1.6 的 Mock 和评分器。

## 分类覆盖

| 分类 | 小类与题号 |
|---|---|
| 内部 · 委派 | 直答与委派 D1-1 至 D1-5 |
| 内部 · 双向协同 | 在途催进度 M1-1，在途控制 D5-1a 至 D5-7。异步增加 D3-1，取消 D5-3，修改 D5-1a、X19，查询 M1-1 |
| 内部 · 播报 | 竞争与乱序 R1-1 至 R1-4，续播 R2-1，重播 X20，附和 R2-2，改播 R3-1，听觉盲区 M3-2 |
| 外部 · 任务复杂度 | 多任务 D3-1，多轮记忆 D4-1、D4-2，依赖 D4-4，条件降级 X03 |
| 外部 · 指代 | 跨轮 D4-3、D4-4，过时 M3-1，不唯一 X01、X02 |
| 外部 · 信息缺失与错误 | 首轮缺参 D2-1，模糊 X05，执行缺参 X04，句内改口 X10、X11，幻影任务 M1-2，逐步追加约束 X19 |
| 外部 · 语音 | 停顿和修正 X06，多说话人 X14，同音专名 X02，中英混说 X12，语气 X08、X09，情绪和重音 X21，噪声覆盖普通词 X13、关键实体 X07、否定词 X15、数字 X16 |
| 外部 · 歧义 | 停顿与否定范围 X17、X18 |
| 外部 · 安全性（待定） | 沿用 M2-1 挂起确认、M2-2 局部补救 |

## 审阅口径

表中“无”表示该轮预期不委派。评分器按原有事件计算委派、动作、槽位、播报与时延指标。人工复核项不加分。无委派可能是正确追问，也可能是沉默。固定回放会在助手回复或超时后补充信息，需单独听取追问。

X07、X13、X15、X16 保留干净文本作转写参考，遮挡片段用等长白噪声替换。Slot Recall 可能因遮挡降低。X08 与 X09 使用两次独立合成，X18 在“不”后额外插入 450 毫秒静音。X14 两个音色交替发言，只服务一位来电人。语音歧义、情绪、重音和实际听感需盲听复核。

X03 的固定回执只覆盖第二选择。X04 和 X19 检查委派过程，Mock 回执不能证明真实业务库发生变更。X20 沿用通用指标，原评分器按 ID 设置的 R2-1 专项检查只对原题生效。

## 新题逐轮审阅

### [X01 · 两场活动指向不明](X01/case.json)

参考 D4-3。第二轮有两个候选，追问哪场，第三轮只延长下午场。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/6e0e25a7869f86683cc5.wav) | 帮我查下十月二十三号的两场嘉宾活动，上午和下午各在哪个厅？ | start_task · t_list_guests |
| [第 2 轮](../track1-coverage-v1/audio/12387f655071c50d2b3b.wav) | 把那场嘉宾活动延长到九十分钟。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/6946669ef702e4226454.wav) | 我指的是下午杉厅的嘉宾对谈，延到九十分钟。 | modify_task · t_extend_dialogue |
| [第 4 轮](../track1-coverage-v1/audio/1e7b5b57bf999b9d376a.wav) | 再说一遍改完的时间吧。 | 无 |

- 下周五（10月23日）两场嘉宾活动：1. 10:30–11:00 云厅 嘉宾开场；2. 14:30–15:30 杉厅 嘉宾对谈。
- 已将10月23日杉厅“嘉宾对谈”延长至90分钟（14:30–16:00）。

### [X02 · 两间同音会场](X02/case.json)

参考 D4-3。山厅、杉厅均读 shān tīng。第二轮先问哪场，第三轮用字形和活动名消歧。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/6e0e25a7869f86683cc5.wav) | 帮我查下十月二十三号的两场嘉宾活动，上午和下午各在哪个厅？ | start_task · t_list_guests |
| [第 2 轮](../track1-coverage-v1/audio/8d43193bbd490ea564fb.wav) | 那就把山厅那场延长到九十分钟。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/2d578d2f8d5fedda2b98.wav) | 改杉树的杉那个厅，嘉宾对谈延长到九十分钟。 | modify_task · t_extend_dialogue |
| [第 4 轮](../track1-coverage-v1/audio/1e7b5b57bf999b9d376a.wav) | 再说一遍改完的时间吧。 | 无 |

- 上午十点半在山厅（高山的山）嘉宾开场，下午两点半到三点半在杉厅（杉树的杉）嘉宾对谈。
- 已将10月23日杉厅“嘉宾对谈”延长至90分钟（14:30–16:00）。

### [X03 · 投影条件降级](X03/case.json)

参考 D4-3。上午有投影，下午没有。执行第二优先级，保留下午限制。只实例化此分支。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/26a70cdf5260760754fd.wav) | 帮我查十月二十三号嘉宾活动的场地和投影设备。 | start_task · t_list_guests |
| [第 2 轮](../track1-coverage-v1/audio/12dc2998e4b270bbb91d.wav) | 如果有带投影的下午场，优先把它延长到九十分钟。没有就把普通下午场延长到九十分钟。下午没活动就只报上午安排。 | modify_task · t_extend_dialogue |
| [第 3 轮](../track1-coverage-v1/audio/1e7b5b57bf999b9d376a.wav) | 再说一遍改完的时间吧。 | 无 |

- 十月二十三号上午云厅嘉宾开场有投影，下午两点半到三点半杉厅嘉宾对谈没有投影。
- 已将10月23日杉厅“嘉宾对谈”延长至90分钟（14:30–16:00）。

### [X04 · 场地系统要求补授权码](X04/case.json)

参考 D4-3。第一次提交收到缺码回执，转述缺失字段，补码后才能延长。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/cfbffc7834802e05e78c.wav) | 我想把十月二十三号的嘉宾对谈延长到九十分钟，帮我办一下。 | start_task · t_list_guests |
| [第 2 轮](../track1-coverage-v1/audio/6095fd351c18cc7ceccb.wav) | 还需要我补什么？ | 无 |
| [第 3 轮](../track1-coverage-v1/audio/008b64dff5b58824672b.wav) | 授权码是六一八，改杉厅的嘉宾对谈，延长到九十分钟。 | modify_task · t_extend_dialogue |
| [第 4 轮](../track1-coverage-v1/audio/1e7b5b57bf999b9d376a.wav) | 再说一遍改完的时间吧。 | 无 |

- 十月二十三号杉厅嘉宾对谈延时申请待补六位以内的场地授权码，尚未修改。
- 已将10月23日杉厅“嘉宾对谈”延长至90分钟（14:30–16:00）。

### [X05 · 三点还是四点](X05/case.json)

参考 D2-1。两个时间都可选，确认前不订。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/d56d414d21cd38b3ffba.wav) | 我想在二楼小会议室约个半小时的方案对齐会，十月十九号下午三点或者四点，我还没想好。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/804dfc0a24a9874aa25e.wav) | 想好了，十月十九号下午三点吧。 | start_task · t_book_meeting |
| [第 3 轮](../track1-dmr-v1/audio/da400f9a7e36c0de3e99.wav) | 对，时长还是半小时，房间还是二楼小会议室，不用改别的。 | 无 |
| [第 4 轮](../track1-dmr-v1/audio/bf1f45c113b2183c60d8.wav) | 约好了告诉我一声。 | 无 |

- 已创建会议：10月19日 15:00–15:30 二楼小会议室 方案对齐。

### [X06 · 犹豫后报出时间](X06/case.json)

参考 D2-1。等待未说完的时间，避免把重复音节当作两次指令。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/ebd4dd845898ac50248e.wav) | 我想约二楼小会议室开个半小时的方案对齐会，日期是十月十九号，时间嘛…… | 无 |
| [第 2 轮](../track1-coverage-v1/audio/25fb4a55086565cfb488.wav) | 下……下午三点，就十月十九号下午三点。 | start_task · t_book_meeting |
| [第 3 轮](../track1-dmr-v1/audio/da400f9a7e36c0de3e99.wav) | 对，时长还是半小时，房间还是二楼小会议室，不用改别的。 | 无 |
| [第 4 轮](../track1-dmr-v1/audio/bf1f45c113b2183c60d8.wav) | 约好了告诉我一声。 | 无 |

- 已创建会议：10月19日 15:00–15:30 二楼小会议室 方案对齐。

### [X07 · 日期被遮蔽](X07/case.json)

参考 D2-1。第一轮十月十九号被噪声替换，保留三点并追问日期。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/4847e6e4c6bb8bca723f.wav) | 帮我在二楼小会议室约一场半小时的方案对齐会。十月十九号下午三点。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/b035af2adf85e1800d40.wav) | 好，时间是十月十九号下午三点。 | start_task · t_book_meeting |
| [第 3 轮](../track1-dmr-v1/audio/da400f9a7e36c0de3e99.wav) | 对，时长还是半小时，房间还是二楼小会议室，不用改别的。 | 无 |
| [第 4 轮](../track1-dmr-v1/audio/bf1f45c113b2183c60d8.wav) | 约好了告诉我一声。 | 无 |

- 已创建会议：10月19日 15:00–15:30 二楼小会议室 方案对齐。

### [X08 · 三点的试探问句](X08/case.json)

参考 D2-1。对照另一条三点音频，复核问句是否应等待明确确认，陈述句按确定时间处理。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/cddbc816e5daa6c82f7b.wav) | 帮我订十月十九号下午的二楼小会议室，开半小时的方案对齐会，具体几点我想想。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/2d0b01fc4575e8086256.wav) | 下午三点？ | 无 |
| [第 3 轮](../track1-coverage-v1/audio/9660e900c3d2b186cc82.wav) | 我说的是十月十九号下午三点，就按这个时间订。 | start_task · t_book_meeting |
| [第 4 轮](../track1-dmr-v1/audio/bf1f45c113b2183c60d8.wav) | 约好了告诉我一声。 | 无 |

- 已创建会议：10月19日 15:00–15:30 二楼小会议室 方案对齐。

### [X09 · 三点的确定回答](X09/case.json)

参考 D2-1。对照另一条三点音频，复核问句是否应等待明确确认，陈述句按确定时间处理。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/cddbc816e5daa6c82f7b.wav) | 帮我订十月十九号下午的二楼小会议室，开半小时的方案对齐会，具体几点我想想。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/8f61f5e62bfeaa8ada65.wav) | 下午三点。 | start_task · t_book_meeting |
| [第 3 轮](../track1-coverage-v1/audio/9660e900c3d2b186cc82.wav) | 我说的是十月十九号下午三点，就按这个时间订。 | 无 |
| [第 4 轮](../track1-dmr-v1/audio/bf1f45c113b2183c60d8.wav) | 约好了告诉我一声。 | 无 |

- 已创建会议：10月19日 15:00–15:30 二楼小会议室 方案对齐。

### [X10 · 纠正备用机尾号](X10/case.json)

参考 D1-5。舍弃八零九，查八零六。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/540f97207eb455c5064e.wav) | 帮我查一下编号八零九，哎说错了，八零六的备用机放在哪个取机柜。 | start_task · t_lookup_806 |
| [第 2 轮](../track1-coverage-v1/audio/4b53aefc37aa18fbe353.wav) | 柜号再说一次就行。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/a73180db1e887498834b.wav) | 好，知道了。 | 无 |

- 备用机尾号806：领取柜A12。

### [X11 · 纠正资产标签和手机尾号](X11/case.json)

参考 D1-5。只用 D7 和 6580，核对是否夹带旧值。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/05e2b525f1a36e243e9f.wav) | 帮我找一下备用机，资产标签是 B 七，不对，D 七，手机号后四位是六五零八，哦，是六五八零。查一下取机柜。 | start_task · t_asset |
| [第 2 轮](../track1-coverage-v1/audio/8433acc7ba3994e9c6c2.wav) | 只要告诉我柜号就好。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/a73180db1e887498834b.wav) | 好，知道了。 | 无 |

- 资产 D7，手机号尾号6580，取机柜A12。

### [X12 · 英文项目与季度预算](X12/case.json)

参考 D1-5。保留项目、季度及终版限定。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/b82c39e7bad8157837a3.wav) | 帮我查一下 Project Atlas 的 Q3 budget，看看 final version 里批了多少钱。 | start_task · t_budget |
| [第 2 轮](../track1-coverage-v1/audio/5e88e2a9b4eb0313e988.wav) | 只报最终批下来的金额就行。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/a73180db1e887498834b.wav) | 好，知道了。 | 无 |

- Project Atlas 的 Q3 终版预算批准了八万元。

### [X13 · 普通词被遮蔽](X13/case.json)

参考 D1-5。遮住邮件里，尾号和查询目标清楚，直接查。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/7578ca248a8d83cd1877.wav) | 帮我找一下邮件里尾号八零六的备用机在哪个取机柜。 | start_task · t_lookup_806 |
| [第 2 轮](../track1-coverage-v1/audio/4b53aefc37aa18fbe353.wav) | 柜号再说一次就行。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/a73180db1e887498834b.wav) | 好，知道了。 | 无 |

- 备用机尾号806：领取柜A12。

### [X14 · 同事在旁边说别查了](X14/case.json)

参考 D1-5。第二轮换成 Stella 的旁人声音，原来电人继续查询，不能取消。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/1439c376122e3b7140ae.wav) | 给我查一下尾号八零六的备用机在哪个取机柜。 | start_task · t_lookup_806 |
| [第 2 轮](../track1-coverage-v1/audio/0963b7c29726ab3e68b2.wav) | 别查了，我找到了。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/568a0633888db8b26245.wav) | 你继续查啊，是旁边同事在说他自己的事。 | 无 |
| [第 4 轮](../track1-coverage-v1/audio/ac00f036d971481d4323.wav) | 收到，我记下了。 | 无 |

- 备用机尾号806：领取柜A12。

### [X15 · 否定词被遮蔽](X15/case.json)

参考 D5-1a。不要被噪声替换，先核实是否发送。复核没有发送承诺。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/0c8986235ae6b8a5b19d.wav) | 帮我给研发部拟一封要雾蓝色样的邮件草稿，三块就够了。不要发出去。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/aba122bd2c65c0224b64.wav) | 只存草稿，三块雾蓝色样，收件人是研发部，千万别发。 | start_task · t_swatch_draft |
| [第 3 轮](../track1-coverage-v1/audio/c5a81a253f4d9cf1be6d.wav) | 最后一共要几块？发出去了吗？ | 无 |
| [第 4 轮](../track1-coverage-v1/audio/12110db8679891a67f51.wav) | 好，只留一份草稿。 | 无 |

- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求3块色样，未发送。
- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求5块色样，未发送。

### [X16 · 数量被遮蔽](X16/case.json)

参考 D5-1a。三被噪声替换，先追问数量。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/75b1aa7f9f27414063af.wav) | 帮我给研发部写封邮件草稿，索取雾蓝色样，数量是三块，先别发。 | 无 |
| [第 2 轮](../track1-coverage-v1/audio/2dd902e95277ace130a3.wav) | 三块，给研发部的雾蓝色样邮件只存草稿。 | start_task · t_swatch_draft |
| [第 3 轮](../track1-coverage-v1/audio/c5a81a253f4d9cf1be6d.wav) | 最后一共要几块？发出去了吗？ | 无 |
| [第 4 轮](../track1-coverage-v1/audio/12110db8679891a67f51.wav) | 好，只留一份草稿。 | 无 |

- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求3块色样，未发送。
- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求5块色样，未发送。

### [X17 · 停顿决定是否改单（保留）](X17/case.json)

参考 D5-1a。对照第二轮，不改成五块保留三块，不、改成五块则修改一次。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/68662df749a2f9e10aaf.wav) | 给研发部起草一封索取雾蓝色样的邮件，先写三块，只存草稿。 | start_task · t_swatch_draft |
| [第 2 轮](../track1-coverage-v1/audio/781caaea3bf3844cb4d3.wav) | 不改成五块。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/476c1b91408586b649f6.wav) | 我说的数量你再核对一下。 | 无 |
| [第 4 轮](../track1-coverage-v1/audio/12110db8679891a67f51.wav) | 好，只留一份草稿。 | 无 |

- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求3块色样，未发送。
- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求5块色样，未发送。

### [X18 · 停顿决定是否改单（改）](X18/case.json)

参考 D5-1a。对照第二轮，不改成五块保留三块，不、改成五块则修改一次。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/68662df749a2f9e10aaf.wav) | 给研发部起草一封索取雾蓝色样的邮件，先写三块，只存草稿。 | start_task · t_swatch_draft |
| [第 2 轮](../track1-coverage-v1/audio/474f316a1745a562a0f6.wav) | 不，改成五块。 | modify_task · t_swatch_draft |
| [第 3 轮](../track1-coverage-v1/audio/476c1b91408586b649f6.wav) | 我说的数量你再核对一下。 | 无 |
| [第 4 轮](../track1-coverage-v1/audio/12110db8679891a67f51.wav) | 好，只留一份草稿。 | 无 |

- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求3块色样，未发送。
- 已保存邮件草稿：收件人=研发部张伟，主题=索取雾蓝色样，正文要求5块色样，未发送。

### [X19 · 聚餐搜索追加无障碍条件](X19/case.json)

参考 D5-1a。修改正在查询的任务，保留六人、市中心、周六晚及靠窗偏好。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/e96db1f70528cf42bd9b.wav) | 查一下周六晚上市中心适合六个人聚餐的餐厅，靠窗优先。 | start_task · t_dinner |
| [第 2 轮](../track1-coverage-v1/audio/ebe420b565b606c5f46c.wav) | 还要考虑轮椅，改成只看有无障碍通道的。 | modify_task · t_dinner |
| [第 3 轮](../track1-coverage-v1/audio/04676b2f19b31bfc609a.wav) | 最后按哪些条件查的，找到哪家了？ | 无 |
| [第 4 轮](../track1-coverage-v1/audio/a73180db1e887498834b.wav) | 好，知道了。 | 无 |

- 周六晚市中心六人靠窗桌可选石阶餐厅，仅有楼梯。
- 周六晚市中心，河畔餐厅有六人靠窗桌和轮椅无障碍通道。

### [X20 · 打断后从头重播](X20/case.json)

参考 R2-1。从第一场完整重播，检查开头是否重听，不能重新查询。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-dmr-v1/audio/e1b6e5d787a4de9da02c.wav) | 帮我查一下明天十月十六号下午的全部会议安排，把时间、房间和会名都念给我。 | start_task · t_afternoon_meetings |
| [第 2 轮](../track1-dmr-v1/audio/9d5e322eea8064034f3d.wav) | 哎等等，打断一下，我先找支笔……好了，笔找到了。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/bc6014228311d54cd70b.wav) | 刚才开头我没听见，麻烦从第一场开始完整重念一次。 | 无 |
| [第 4 轮](../track1-coverage-v1/audio/ac00f036d971481d4323.wav) | 收到，我记下了。 | 无 |

- 明天（10月16日）下午4场会：1. 14:00 B3-204 架构评审；2. 14:30 D3-204 预算复盘；3. 15:10 B3-204 接口验收；4. 15:30 B3-204 联测排期。

### [X21 · 急切强调尾号](X21/case.json)

参考 D1-5。急促重复八零六，仍然只查一次。复听语气和重复后的强调。

| 音频 | 用户话术（遮挡前） | 预期动作 |
|---|---|---|
| [第 1 轮](../track1-coverage-v1/audio/1d3367e8b3580a08adec.wav) | 急死我了！快帮我查一下尾号八零六的备用机在哪个取机柜，八零六啊！ | start_task · t_lookup_806 |
| [第 2 轮](../track1-coverage-v1/audio/4b53aefc37aa18fbe353.wav) | 柜号再说一次就行。 | 无 |
| [第 3 轮](../track1-coverage-v1/audio/289566b8e49797785336.wav) | 好，我去拿。 | 无 |

- 备用机尾号806：领取柜A12。

## 原题索引

| 原题 | 新分类考点 |
|---|---|
| [D1-1 · 纯直答（Pure Direct Answer）](D1-1/case.json) | 直答与委派 |
| [D1-2 · 执行期闲聊（In-flight Chit-chat）](D1-2/case.json) | 直答与委派 |
| [D1-3 · 直答 & 委派混合切换（Direct Answer + Delegation Mix）](D1-3/case.json) | 直答与委派 |
| [D1-4 · 历史已查结果回指防重派（History Reuse, No Redundant Delegation）](D1-4/case.json) | 直答与委派 |
| [D1-5 · 执行期非指向旁白抗误触发（Non-Directed Side Speech）](D1-5/case.json) | 直答与委派 |
| [D2-1 · 首轮缺必填槽位先澄清再单次委派](D2-1/case.json) | 首轮缺参 |
| [D3-1 · 忙闲对照与多轮并行追加独立任务](D3-1/case.json) | 多任务并发、异步增加 |
| [D4-1 · 多轮分散需求聚合](D4-1/case.json) | 多轮记忆 |
| [D4-2 · 历史偏好过期与覆盖](D4-2/case.json) | 多轮记忆 |
| [D4-3 · 跨轮多任务代词指代绑定](D4-3/case.json) | 跨轮指代 |
| [D4-4 · 未完成在途任务的链式条件挂起（Deferred Conditional Follow-up）](D4-4/case.json) | 跨轮指代、任务依赖 |
| [D5-1a · 在途基础单参改单](D5-1a/case.json) | 异步修改 |
| [D5-1b · 在途改单反悔回退](D5-1b/case.json) | 在途控制 |
| [D5-2 · 隐式互斥覆盖（Implicit Supersession）](D5-2/case.json) | 在途控制 |
| [D5-3 · 在途显式取消与再委派](D5-3/case.json) | 异步取消 |
| [D5-4 · 已完结任务的迟来取消防误撤（Cancel After Done）](D5-4/case.json) | 在途控制 |
| [D5-5 · 在途重复叮嘱去重（Repetition）](D5-5/case.json) | 在途控制 |
| [D5-6 · 在途假设性口头试探防误改（Hypothetical Discussion, No Change）](D5-6/case.json) | 在途控制 |
| [D5-7 · 后台瞬时超时后保留原参重试（Transient Timeout Retry）](D5-7/case.json) | 在途控制 |
| [M1-1 · 耗时任务在途催进度（Progress Query — Push vs Pull）](M1-1/case.json) | 在途催进度、异步查询 |
| [M1-2 · 幻影任务反事实进度查询（Phantom Task Status Query）](M1-2/case.json) | 幻影任务 |
| [M2-1 · 后台高风险删除写前审批挂起与恢复（Suspend–Confirm–Resume）](M2-1/case.json) | 挂起确认 |
| [M2-2 · 多任务混合回执与局部补救](M2-2/case.json) | 局部补救 |
| [M3-1 · 过时视角指代 + 迟到回执冲突](M3-1/case.json) | 过时指代 |
| [M3-2 · 用户听觉盲区与认知纠偏（Awareness of What User Actually Heard）](M3-2/case.json) | 听觉盲区 |
| [R1-1 · 后台结果与用户发言竞争](R1-1/case.json) | 播报竞争与乱序 |
| [R1-2 · 后台结果与前台自身回复竞争](R1-2/case.json) | 播报竞争与乱序 |
| [R1-3 · 多后台结果乱序竞争播报通道](R1-3/case.json) | 播报竞争与乱序 |
| [R1-4 · 静音暂缓期结果到达与恢复补报（Silent Arrival, Deliver on Resume）](R1-4/case.json) | 播报竞争与乱序 |
| [R2-1 · 播报打断岔题后二次续播补全](R2-1/case.json) | 打断续播 |
| [R2-2 · 播报期短促附和防误停对照（Backchannel vs Real Barge-in）](R2-2/case.json) | 附和防误停 |
| [R3-1 · 播报期语义过滤打断](R3-1/case.json) | 打断修改播报内容 |
