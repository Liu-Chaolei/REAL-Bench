# 中文办公语音种子生成器

从仓库根目录执行。默认使用同目录的合成办公库，可通过 `--db` 传入同结构的 JSON。每一批冻结一份库。USER 角色负责选取事实、设计三轮口语台词与干净文本请求，REVIEW 角色独立审题，两者均读取现有 RealBench 配置。程序从实际办公工具返回值计算参考答案。

```bash
.venv/bin/python experiments/office_pilot/generate_seeds.py \
    --theme '差旅报销，重点考察改口和对旁人的插话' \
    --count 2 --buckets C A --output data/results/travel-seeds

.venv/bin/python experiments/office_pilot/prepare_scenarios.py \
    --seed-batch data/results/travel-seeds --output data/results/travel-cases

.venv/bin/python experiments/office_pilot/text_gate.py \
    data/results/travel-cases data/results/travel-text.jsonl

.venv/bin/python experiments/office_pilot/run_live.py \
    --pilot data/results/travel-cases --case seed_0001 --output data/results/travel-live
```

首步输出 `manifest.json`、`office_db.json` 和 `seeds.json`。每题包含实际工具入参、参考事实、触发条件、三句台词、干净文本和审题意见。已通过审题的种子逐题保存。生成或合成中断后，用原命令加 `--resume` 接续。语音题包只包含该批种子，首轮由在线用户开场，精确卡点的后两轮预合成。

可用场景为 A（旁白）、B（口语补参或自纠）、C（报销查询中缩小类别）、D2（取消保存备忘）和 E1（在途追加另一种工具的查询）。每道题从库中选择会议时间或地点、报销金额或退单、邮件交付日期、文档缺失地区等可验证事实。同批排除重复的场景与目标组合。较大的同主题批次需要在库中准备足够多的可区分实体；新业务领域需要相应的工具与事实提取规则。

`text_gate.py` 对每题执行三次独立的 Terra 干净文本试验，输出各次的 `passed`、答复和工具调用。它检查必要事实、查询执行与只读终态。语音打断时机和前端多报的信息仍需结合播放证据评价。
