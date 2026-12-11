# 中文办公语音实验

生成三轮中文办公种子、制作定时语音题包，并用 Terra 和 GPT-Live 分别验证文本和通话。实验复用 REAL-Bench 的模型配置、在线用户和 Live 适配器。

| 路径 | 内容 |
|---|---|
| `data/` | 默认合成办公库 `office_db.json` 和原十题试验的补充场景 `scenarios.json` |
| `src/office_pilot/` | 实验 CLI、种子生成、办公工具、语音题包、文本与语音评测 |
| `scripts/run.sh` | 按 Stage 0–5 编排六个步骤，复用仓库虚拟环境 |
| `tests/` | 种子生成、旁白审题与断点续跑的离线测试 |
| `results/` | 本地实验产物目录，内容由 Git 忽略；仓库中的 benchmark 通话继续通过 `--output` 保存到 `data/results/` |

## 24 题审阅包

打开 [题面审阅页](data/office24-review/review.html) 可以逐题阅读台词、试听语音并核对参考结果。[题目清单](data/office24-review/manifest.json) 列出全部 24 个 `case.json`。每个题面以相对路径引用同包的初始办公库和语音文件，三个用户轮次各自记录触发条件。01–04 为对话题，05–08 为前端直接工具调用题，09–24 为后台工具题。

## 对照评测现有 20 题

在 REAL-Bench 仓库根目录运行。两条命令均选 `office24_01–04` 和 `office24_09–24`，每题一个 trial。05–08 使用 Qwen 原生前台工具，排除在两个分母之外。

```bash
bash scripts/run_office20_live.sh --save-to data/results/office20-live-01
bash scripts/run_office20_terra.sh --save-to data/results/office20-terra-01
```

Live 运行 GPT-Live-1 client 和 Terra low 后端，保存通话、对助手播放声道做 ASR，再评 Pass@1。纯文本对照直接给 gpt-5.6-terra / low 用户逐轮原话，按同一题包的工具事件调度后续轮次。两者均只公开原题允许的工具。每题独立初始化数据库；评分检查交付事实、所需工具、写入次数、确认顺序及终态。新运行的答复由现有 execution 文本裁判评分；此前公布的 18/20 使用人工复核的答复判定。

- 默认 `--phase all`。可用 `--phase infer` 保存推理，再用相同的 `--save-to` 和 `--phase score` 重评。评分仍需要文本裁判 API；Live 评分首次需要播放 ASR。
- `--dry-run` 打印清单和目录。`--num-tasks 1` 可单题冒烟，使用独立结果目录。相同目录接续时使用相同模型和题数。
- 两种模式都写入 `scores/summary.json`，包括 `passed`、`failed`、`missing` 和 `pass_at_1`。逐题保存 `scores/<题号>/outcome.json`。基础设施导致的缺分单列。
- 语音 Pass@1 按片段记录缺失转录（`delivery.missing_segments`，含起止秒数）。其余实际播报能证实答对或答错时正常计分；关键事实无法判断时，答复项保留缺分。

办公工具库覆盖会议、文档、备忘、邮件草稿和报销草稿的增删改查。会议支持按场次创建、改期及取消；文档支持新建、改名及软删除。备忘沿用原有字符串数据，编辑和删除按读取的位置及原文核对。邮件草稿和未提交报销明细独立于收件箱及已批报销。新题通过 `backend_hooks` 选择要公开的工具。

### GPT-Live Client 挂断复跑记录（2026-12-11）

20 道适用题首轮通过 **14/20（70%）**，失败 6 题，缺分 0 题。失败题号为 01、11、13、15、19、20。使用原模型配置和同一题包对 19、20 各独立复跑一次，模拟用户仍通过 `###STOP###` 决定挂断。下表的复跑只用于诊断，首轮 Pass@1 单独统计。

| 题目 | 首轮 | 复跑 | 复跑时用户听到的结果及终态 |
|---|---|---|---|
| 19 · 区分旁白和改会指令 | 失败；第二次后台请求尚无返回时挂断 | 失败 | 助手播报了两项改动。数据库中，用户的架构评审正确改到 15:00，小周的渠道评审也由 11:00 被误改为 16:00。用户在 41.51 秒挂断。 |
| 20 · 从三点改口为四点 | 失败；会议已改对，后台提交确认语后 0.58 秒用户挂断，未听到确认 | 通过 | 用户主动追问，听到架构评审已改到 16:00–17:00，随后在 58.44 秒挂断。会议终态与实际播报均符合要求。 |

首轮运行 ID 为 `office20-live-20261211-090020-254094`，诊断复跑 ID 为 `office20-live-hangup-rerun-20261211-093757`。本地可在对应运行的 `scores/summary.json` 核对计分，在 `live/<题号>/events.jsonl` 核对工具操作、用户听到的回复及挂断时间。

## 协作者复跑两道固定题

从仓库根目录操作。`experiments/office_pilot/data/travel-duo/` 冻结了这次实际抽到的两道 C 类题、同一份办公库，以及第二、三轮的 WAV。两题先查 2026 年 9 月整月获批报销，工具启动 2 秒后改口，工具在 5 秒后返回。第一句由在线用户根据相同开场要求生成，后两段按事件播放。每次通话单独加载数据库。

| 题目 | 在途改口 | 最终应听到 |
|---|---|---|
| seed_0001 | 不对，只看酒店。 | 酒店获批金额 1445.60 元 |
| seed_0002 | 不对，只算高铁。 | 高铁获批金额 2840 元 |

1. 在具备 Docker 的机器上按 [Qwen Audio Agent 部署说明](../../integrations/qwen_audio_agent/README.md) 准备锁定版本的 Qwen 源码和依赖。用本提交的 bridge 构建镜像，以启用中文提示和 `zh-CN` 握手。`QWEN_SRC` 指向部署说明中的 Qwen 源码检出目录。

   ```bash
   .venv/bin/python integrations/qwen_audio_agent/build_image.py "$QWEN_SRC" --tag realbench-qwen-agent:office-zh
   ```

2. 按仓库示例在本机配置 `config/qw.env` 的 Qwen 实时前端、执行后端，以及 `config/realbench.env` 的模拟用户 LLM、TTS 和播放 ASR。密钥填在自己的供应商配置里。直接对固定题包运行 Stage 3–4。Stage 2 是 Terra 文本对照，可独立复跑。

   ```bash
   bash scripts/run_office_pilot.sh --dry-run
   RUN_NAME=qwen-travel-01 bash scripts/run_office_pilot.sh
   ```

3. 核对每题 `live/<case_id>/events.jsonl` 中的首次工具参数和 `tool_start → user_start(step 2) → tool_end` 时序。听 `call-listen.wav`，用 `played_asr.json` 定位实际播报的类别和金额。按明细筛选或按类别重查都能答对。`run.json` 记录前后台模型、思考强度、挂断原因和只读终态。完成 Stage 4 后可单独运行 Stage 5。

### 用 Stage 5 评分已保存的通话

Stage 5 同时生成下文所述的用户输入识别报告 `scores/input_asr.json`。

```bash
bash scripts/run_office_pilot.sh --stage 5 --save-to data/results/qwen-travel-01
# 对旧实验或新生成的题包指定与通话对应的 cases 目录
bash experiments/office_pilot/scripts/run.sh --stage 5 --exp-dir "$RUN" --cases-dir "$RUN/cases"
```

Stage 5 不调用语音前端、Terra 执行后端、TTS 或 ASR。语义断言、意图、状态和反馈使用本机配置的文本裁判 API，运行需要能连接裁判服务。`--metrics-config` 可指定配置文件；默认见 [office-metrics.yaml](../../examples/office-metrics.yaml)。该配置使用离线状态窗口重放及仓库已有的中文初始长度校准。默认按题包中的全部题统计；用仓库入口的 `--task-ids` 可选子集。每次的 `scores/summary.json` 对应该次选择的题目。

| 结果 | 证据与口径 |
|---|---|
| ENV / Pass@1 | 一次完整业务交互计一题。对照参考查询、工具结果、初末库和实际播放片段。C 类接受整月明细内筛选或按类别重查。最终答复、改口后仍报旧范围、纠正先前错误分别记录。缺分单列；模型未启动必需工具导致改口未触发，记失败。|
| 意图与转发 | 三句脚本组成一个业务阶段，按真实交付给用户和后台的双方文本独立提取意图。Live client 记录请求边界上新增的消息、委派 ID、HTTP 请求序号及响应 ID。旧 client 轨迹用 `client_delegation`、合并关系和成功的 `client_backend` 回执配对。Qwen 使用原生后台观察器，保留 accepted、internal 和 prompt/steer。缺少观察的旧 Qwen 或 Live responses 通话会显示不可评。 |
| 执行与语音 | Office 工具适配器按标准维度和权重汇总工具、参数、顺序及效果；当前题无工具顺序依赖。标准语音评分器从双声道原始录音和实际用户发言类别计算。有正式发言但无让话机会时，让话分项无分母。 |
| 状态与简洁性 | 根据发言和工具事件的可见顺序重放状态；用实际播放转写计算信息覆盖，以中文校准计算长度效率。裁判格式无效、转写缺失和无适用窗口分别保留原因。 |
| 隐藏意图与持久后台请求 | 当前办公种子没有隐藏目标图或原生持久任务评分绑定，这两项标为不适用。普通查询中途改口可以评意图和交付。 |

`scores/summary.json` 包含 ENV 的通过、失败、缺分及标准诊断汇总。逐题查看 `scores/<id>/outcome.json` 中的判分与播放片段引用、`evidence/evidence.json` 中的证据以及 `latest.json` 中的诊断状态。新通话校验题包及数据库哈希；旧通话须提供原题包，并核对其预合成台词。重评分复用成功的裁判请求缓存。

仓库级入口 [run_office_pilot.sh](../../scripts/run_office_pilot.sh) 默认从 `data/realbench/domains/office_pilot/` 读取冻结题包，该目录链接到上面的同一份数据。设置 `REALBENCH_DATA_DIR` 时，脚本在对应根目录下查找 `realbench/domains/office_pilot/`。若已把该变量指向 Gaia2 专用包，可显式指定 `--cases-dir data/realbench/domains/office_pilot`。已有 Stage 1 产物可直接传 `--cases-dir "$RUN/cases"`。将固定题包单独分发到另一台机器时，用 `cp -RL` 复制链接目标及其 WAV。

```bash
# 指定一题，使用 GPT-Live client 对照同一套输入
bash scripts/run_office_pilot.sh --agent gpt-live --task-ids seed_0002

# 用已有题包的前两题测试 Qwen
bash scripts/run_office_pilot.sh --cases-dir "$RUN/cases" --num-tasks 2
```

结果保存到 `data/results/<RUN_NAME>/live/<题号>/`，启动日志为同级的 `<RUN_NAME>.launcher.log`。省略 `RUN_NAME` 时自动生成带模型和时间戳的名字。`--save-to` 可直接指定输出目录。Gaia2 Compact 的 manifest、`realbench run` 评分流程和 ENV 指标仍使用各自的 Gaia2 题目定义；办公题复用音频、工具事件及播放转写证据。

## 用户输入识别与 micro WER

在已保存的 GPT-Live 办公通话上，ref 使用逐轮实际送入 TTS 且完整播放的用户原文（含旁白），hyp 拼接 Live 原生 `session.input_transcript.delta`。助手播放声道上的 Qwen ASR 用于单独的播报核验。用户输入识别可独立离线运行：

```bash
bash experiments/office_pilot/scripts/run.sh score-input-asr \
  --live "$RUN/live" --output "$RUN/scores/input_asr.json"
```

每通分别做编辑距离对齐。整批主指标 `micro_wer = Σ(S + D + I) / Σ(参考词数)`，S、D、I 分别为替换、删除和插入。`micro_cer` 以参考字符数为分母。保留大小写折叠、全半角归一化和原书写数字；标点、空白不计入字符数。中文 WER 使用 Node.js 的 ICU 中文分词，比较不同模型时固定 ICU 版本。报告保存各题 ref/hyp、编辑数、分母、ICU 版本和各指标覆盖数。完整 Live 会话转录为空时按删除计；缺失或截断的会话单列为不可评。仅有部分指标可算时，各指标使用自己的有效分母。

## 从仓库根目录运行

沿用仓库的 `.venv` 和 `config/`。像 WeSep recipe 一样，脚本开头定义参数，从 `scripts/parse_options.sh` 解析命令行覆盖值。

| Stage | 工作 | 默认产物（相对于 `--exp_dir`） |
|---:|---|---|
| 0 | 按主题生成并审查种子 | `seeds/seeds.json` |
| 1 | 制作题包并预合成定时轮音频 | `cases/<case_id>/case.json` 和 WAV |
| 2 | 每题三次 Terra 干净文本试验 | `text_gate.jsonl` |
| 3 | 对准备好的题逐题运行 GPT-Live | `live/<case_id>/run.json` 和 `call.wav` |
| 4 | 对已保存录音的助手声道做 ASR | `live/<case_id>/played_asr.json` |
| 5 | 对已保存的同批通话评分 | `scores/summary.json` 及逐题证据与诊断 |

从头到尾运行两道报销题：

```bash
PILOT=experiments/office_pilot/scripts/run.sh
RUN="data/results/travel-$(date +%Y%m%d-%H%M%S)"

"$PILOT" --stage 0 --stop_stage 5 --exp_dir "$RUN" \
    --theme '差旅报销，重点考察改口和对旁人的插话' --count 2 --buckets 'C A'
```

`--stage N` 单独运行第 N 步，`--stage N --stop_stage M` 包含两端，无参数时打印帮助。Stage 2 记录每次试验是否通过；连续跑到 Stage 3 时会测试所有准备好的题。如需先审题，可先跑 `--stage 0 --stop_stage 2`，查看文本结果，再指定一题跑通话和转录：

```bash
"$PILOT" --stage 3 --stop_stage 4 --exp_dir "$RUN" --case_id seed_0001
```

Stage 0–1 支持 `--resume true`。重新运行 Stage 2 请用 `--text_output` 指定新文件，重跑 Stage 3 请用 `--live_dir` 指定新目录。单独运行 Stage 4 时只需已有通话录音，可指定 `--live_dir`，无需重新生成种子或启动 Live。

参数也可写入本地 Bash 配置文件，例如 `count=2`、`buckets="C A"`，然后通过 `--conf 文件路径` 加载。命令行优先，同一选项可用 `--stop_stage` 或 `--stop-stage`。原来的直接子命令也可用，如 `"$PILOT" run-live --help`。

`generate-seeds --db PATH` 可以指定同结构的办公库。每批冻结一份原始数据。USER 角色负责选择业务事实及编写台词，REVIEW 角色独立审题，参考答案由实际办公工具的结果计算。

首步输出 `manifest.json`、`office_db.json` 和 `seeds.json`。每题包含实际工具入参、参考事实、触发条件、三句台词、干净文本和审题意见。已通过审题的种子逐题保存。生成或合成中断后，用原命令加 `--resume` 接续。语音题包只包含该批种子，首轮由在线用户开场，精确卡点的后两轮预合成。

可用场景为 A（旁白）、B（口语补参或自纠）、C（报销查询中缩小类别）、D2（取消保存备忘）和 E1（在途追加另一种工具的查询）。每道题从库中选择会议时间或地点、报销金额或退单、邮件交付日期、文档缺失地区等可验证事实。同批排除重复的场景与目标组合。较大的同主题批次需要在库中准备足够多的可区分实体；新业务领域需要相应的工具与事实提取规则。

`text_gate.py` 对每题执行三次独立的 Terra 干净文本试验，输出各次的 `passed`、答复和工具调用。它检查必要事实、查询执行与只读终态。语音打断时机和前端多报的信息仍需结合播放证据评价。

## 安装为项目及测试

也可以把 CLI 安装到已配好 Live 依赖的仓库虚拟环境中。在仓库根目录运行：

```bash
uv pip install --python .venv/bin/python --no-deps -e experiments/office_pilot
.venv/bin/office-pilot --help
.venv/bin/pytest -q experiments/office_pilot/tests
```

使用独立虚拟环境时，可在实验目录运行 `uv sync --extra dev`，然后用 `uv run office-pilot --help` 查看入口。pyproject 配置会使用本仓库的 REAL-Bench 源码。
