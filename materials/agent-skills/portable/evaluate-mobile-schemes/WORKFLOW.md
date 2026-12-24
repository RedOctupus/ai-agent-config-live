# v3 现场操作与逐题核证

沿用 [开工变量](SKILL.md#开工一次)。下面题号、短号、文件和控件是示意，以本包可见界面和本轮回执替换。Android 用 `adb`，鸿蒙用 `hdc`。无对应授权或适配时保留画面缺口，报主会话。

## 逐题计时

v3 以 [现场协议](FLOW.md) 为准。简短回执看 attention 和 details。用原样首例模板或 [受管脚本](VERIFY.md) 逐次核对实际结果。

`task --id` 与 `repeat` 可查本题 `focus`、本包适配、可选脚本和助手疑点。短回执省略的字段查 `details`。红色跨题提示仍会出现，黄色只列本题。纯查计时和 `task --pause` 保持简短。助手材料读不到时按原件继续。

`act`、`segment`、`run`、`script` 和 `shot` 的首个 `--id` 确定当前任务。同一动作涉及其他题时可继续附题号，时间只计一份。首次操作是手操、读工程或单独脚本时标一次题号。切题自动暂停前题，返场累加。同题连续操作不重置。纯浏览提示、看草稿和核证不切题。

```sh
review_mobile task --id R6 --brief
review_mobile task
review_mobile task --pause
```

任务耗时是从标记到切换、该题有效提交或暂停的墙钟时间，包含操作间等待。切去独立工作时用 `task --pause`。初判保存后计时暂停，待补三档仍显示“待复测”。剩余复测开始时用同一题号继续。同轮无起点的题显示未计时。接管或封稿停表，交还后下一次带号操作再计时。

看 `task_time` 里的 `used_s` 和 `estimate_s`。单题累计首次严格超出原预估时，原助手观察一次风险，无风险继续等待。主评仍按现场决定下一步。原交稿线不变。

## 在当前现场

1. 绑定安装件后先核本包。门槛未齐只可用已绑定的门槛题作单步操作。门槛通过后，优先给主要题号。`focus` 提示顺路对象与离开前的动作，是否补测由你决定。
2. 动态动作由本机已授权的采集通道自动录制，核 media 中的操作号和文件。`act` 在新树上重找目标，读树、发令、回读和相邻附件自动记入本次 `log`。前提不成立不点。单独截图用同一通道。只查看候选和抽帧不会操作设备。
3. 重要状态拍照留图，临时意外可先 `mark`，不必当场归题。普通手操可用 `--file` 补一个本轮原件。画面和树来自相邻时点，不能声称同步。

```sh
review_mobile act adb --id R8 --inspect --match "保存"
# 受管命令按授权范围录制，检查回执及真实原片
# 确认首例本页锚点、按钮、选项与不应被覆盖的对象，再给实际 ref 或 --tree 搭配精确选择器
review_mobile act adb --id R8 --tree "$TREE" --page id:editor --tap text:保存 \
  --require id:chosen checked true --preserve id:other text --expect id:result text 已保存
review_mobile mark "列表计数未变，检查是否覆盖"
review_mobile shot adb --id R8 --tree --mark "回到列表"
```

- `--tree` 是本轮首例相对路径，可用精确 `id:`、`desc:`、`text:`。也可直接用 `--inspect` 的 ref，省略树。`--page` 独立于目标。页面切换后才能看到的新对象，用目标页先前校准过的 ref，或先发一次再看新页面。
- `--ensure "$REF" --value true` 只为准备勾选，已选不动。考查点击效果用 `--tap`。`--read "$REF" --field checked` 只读当前状态。输入、滑动、拖拽与[连续操作](SEGMENTS.md#按动作和依赖执行)同规则。工具不理解自然语言，不能从“新建”二字推断旧数据应怎样变化。
- 保留下游影响。确认新建前后的对象标识、原文、计数，对同名卡、占位节点与已有内容分别核实。`--preserve` 仅对明确选定且前后都可观察的字段有效。跨页时先标记旧状态，再独立核对旧对象。结果未命中要分清输入偏差、前提错误和产品缺陷。不要重复破坏性操作。
- `manual_tools` 只在本题有专用脚本说明时出现。先看用途和限制，按 `support_dir` 内给出的相对路径人工读源码、检查日志和目标环境，核对 `tested_sha256`。只在已有授权内手动选择。核不清时继续用原方法，不为脚本重做。助手的控制日志和样本不作业务证据。
- `adapters` 给适用的本包方法。`act` 或 `segment` 自动匹配明确目标，固定到段尾。试用首例核实结果后才批量复用。工具异常先查 `issues`、`last`、`pending`、`reported`。未解除前提不重试。紧窗口无法逐步读树时只换该步的方法，录像和实际时序仍要留。

## 从首例开始重复

**先核真实效果，再决定扩量。** 多轮、重复、边界或时序业务题先用一段 `segment` 跑通完整单次动作，单步用 `act`。例如先观察计数，再输入、打开、回到同一对象对照新计数及首项。首例失败先看现场，不能按点击次数扩大。

- 有本题 `suggested_checks` 时先核 `first_check`。对上后自动给 `batch_template.path` 和 `command`。不符时只给差异，输入和点击分在两段就用 `repeat --id R6 --last 2` 复核原有首例。无建议但有计数或选择变化时给候选模板，条件由主评选。其他情况主动用下方入口。模板只生成，绝不自行启动。
- 使用本机受管首例。已有模板会显示 `next_step.template` 与 `command`，不覆盖改动。若步骤、助手建议或设备有变，核实后用 `repeat` 显式另取。已有进度先看 `repeat_progress`，禁止换节点重放。
- 长循环走受管 `run --id`。v3 要求本机首例、未改模板和真实变化。自写脚本按 [script](VERIFY.md) 逐步核实。
- `status` 的 `batch_review` 按题区分已生成、只有模板、已有检查点、已确认变化和另跑原因。`batch_review.attention` 列出超预估或已判但三档未完、缺确认变化的候选题。查看与判档分开。

```sh
# 最新一段。不填检查项时先看候选，不会发令。多段可选 --last 3 或依次 --part 分段号
review_mobile repeat --id R6
# 示例以同组新增记录为例。替换为本题、本包 ID，只给首例之后没做过的新输入
review_mobile repeat --id R6 --last 3 --values blue green red \
  --check 'count total +1' --check 'latest row_0' --check 'same group_title'
```

打开返回的 `path` 核对动作序列、锚点、变量、条件和权限。生成不执行，也不会改已有文件。`candidates` 是本轮前后差异，`checks` 为明确给出的条件或本包建议。空条件不可启动。仅用 `--values` 指定后续输入，不直接编辑模板。无变量时用 `--times N`。权限、原值、同名对象、空白输入框、动态标签仍要现场确认。`$input` 只替换单个输入及显式标出的条件值。多个输入、未记录的手操或变化的列表位置若无法可靠复现，退回本包单步核实或求助。不得录入敏感内容。

确认后执行生成的 `command`，它使用 `review_mobile run --id … --node … -- python3 -B … --go`。命令末尾可加 `--check` 重给**整套**条件，或加 `--values`、`--times`、`--stop-after 1`。动态动作由授权通道采集，不复用旧录像。必要时按原授权在 `run` 的 `--` 前给 `--seconds`。始终受接管、停手和原截止约束。

| 核对意图 | 条件示例 |
|---|---|
| 每次新增或减少一条 | `count total +1` 或 `count total -1`，同一控件文字须含一个非负整数，前后缀稳定 |
| 本次输入成为首项 | `latest row_0`，同时核 `same group_title`。新项增长加 `count total +1`，重排旧项改用 `same total` |
| 保护原对象或确认切换 | `same card_title`、`changed favorite@checked`、`equals status 已保存`。保护项不能单独证明生效 |
| 往返到原状态 | `cycle language_selected`。主评本机在同一段做完往返，每步核 `require` 与 `expect`，中间必须有明确变化并回到原值 |
| 出现或消失 | `appears banner`、`gone dialog`，核对同一页面及遮挡。树上缺失无法单独证明已删除 |

`first_check` 先用原有首例对照条件，不重发动作。未命中时先核对是否漏选操作、条件或对象不合适。首项原来不可见时，只有明确零计数可作为空列表起点。控件用本包唯一 ID，Android 保留完整资源 ID。默认读 `text`，可加 `@desc`、`@checked`、`@selected` 等。限当前前台、可见、非敏感控件。异步结果只在已校准稳定时间后读，可显式设 `--settle-ms`。读不到、值不符、原条件已满足、对象漂移或受保护字段意外变化时核现场，防止把空跑或操作失误当反例。

每轮按模板核受保护对象与预期变化。快速时序把完整动作组当作一次输入，保留原节奏与录像。测试容量边界时，还须核实临界前后、淘汰对象、顺序和跨对象隔离。总量与末项符合只证明所见，不能替代逐次证据。

**暂停先查现场。** `run` 外层返回 3 表示批次暂停，工具故障另列。看 `status` 的 `repeat_progress` 与本轮脚本回执。`attempted` 累计每次尝试，含重试和结果不明者，可能大于 `total`。看 `confirmed` 判断已核连续前缀，`unconfirmed` 是待核项，`not_attempted` 是剩余待执行项。`gaps` 给原值、预期与实际，`last` 指向核对记录和前后树，`last_mismatch` 保留最近一次条件不符的记录。已核输入且能按唯一 ID 定位时，`input_trace` 显示实际输入、原件及提交后是否清空。清空本身不能证明保存。关键点可在 `draft --id` 找到。留证后由主评决定改方法、记录差异还是先换题。工具不自动记成功轮次、改分或关闭三档。

- 模板复用每轮第一次发令前的定位树。`gaps[].check` 为 `before` 时，本轮尚未发令，不增加尝试数和未决数。先对照上次确认值，恢复现场再继续。
- 正常分段暂停，用原命令、原节点、原输入列表加 `--resume`。已完成的任务不会自动重跑。其他进度文件损坏时，`status` 并列有效进度和警告。续时后旧窗口记录仅供回查，先核对旧原件和未决项。
- 超时、未决或部分生效时先查进程、原件与对象。只有核实连续生效的前 N 项才加 `--resume --verified N`，N 含上次已确认数。若还核实所有未确认后缀都没生效，才另加 `--retry`。进度非连续、破坏风险或无法确认时不要重发。新建节点无法继承旧进度。

已有本轮前后树可供对照时直接核原件。需自写动作时用受管 `script`，保存读回，对照实际对象、变化和保护项。确认前保留未决。

## 看候选与补证

```sh
review_mobile draft --id R8 --id R9
review_mobile draft --id R9 --from-id R8 --file "$LOG" --marker "$MARKER"
review_mobile frames "$VIDEO" --at 1.25 2.0 3.5
```

`candidates.items.R8` 给预选 `picks`、录屏 `clips` 和正在录的 `pending`。`files` 按稳定短号列原件路径、所属题和建议用途。`events` 给动作及关键标记。未归题的标记可按编号再关联。共用一次真实操作需分别核对各题前提、对象、结果。`--from-id`、`--file`、`--marker` 补来的短号在使用 `pick` 时沿用相同选项。

- `clip` 看 `outside`、`clock` 和 `candidate_s`。墙钟只辅助定位。时长对不上、缺帧或稀疏时不要按比例搬时间。`preview.frames[].at_s` 是实际解码时点，`requested_s` 仅为请求。视频就绪后已有录屏进程在后台尝试生成预览。预览缺失不影响核原件。`frames` 可指定原片 1–24 个秒点。预览图只放在 `review/previews/`，不能作为截图交分。
- **主评看图和相关原片，确认真实生效。** 录像跨题可集中回看一次，每题给自己的秒段与业务事实。检查反例、顺序、连续性、轮次和实际结果。主证优先区分相邻档位或推翻原判断，次证提供有效对照。候选可以全改，不可把“已发令”或“待回看”当作已测。
- 录屏未就绪先做其他题。意外提前 `put` 时，只有准确命中同单正在录的受管 `native.mp4` 或 `window.mp4` 才暂存。看 `deferred`，未入账。同题已有草稿时只补新字段，保留之前的观察与附件。原判已变化须先重核。丢帧、采集失败、外单材料不能转成成功。草稿也可只留观察，后续再选录屏。

## 增量草稿和提交

同题补交说明、核图顺序、画面或三档时，未确认稿和待看录像仍保留。若出现 `drafts.changed`，用 `draft --id R8` 取保留的 `row`、`waiting` 和已有的 `preferred_order`，对照最新判档。将仍需增补的字段放进 `PATCH`，需要保持顺序时用 `checked_media`。用 `draft --reset --extend --input "$PATCH"` 从新判起草，或 `--reset` 给完整新稿，重新核实并确认。旧 token 已失效。确认成功、明确弃稿或整项 `put` 完整覆盖所选内容和顺序才会清掉该稿。

```sh
review_mobile draft --input - <<'JSON'
{"R8":{"observed":"提交后结果显示已保存，列表条数不变，待核旧条目。"}}
JSON
# 回看录像与前后状态后，替换示例短号，给出自己的判断
review_mobile draft --input - <<'JSON'
{"R8":{"tier":2,"why":"指定内容可见，原条目保留。待补跨页恢复。","pick":{"k0123456789ab":"主证 · 2–6 秒，确定后列表显示新内容","k0123456789ac":"对照 · 原条目正文保持"}}}
JSON
review_mobile draft --id R8
# 核对本次预检的完整 view 和实际增量 new 后，执行回执里的 confirm 命令
review_mobile confirm "R8=$TOKEN" --viewed
```

- `draft --input` 接受与 `put` 相同的逐题 JSON。`pick` 作为按顺序选择的简写，可给短号列表，推荐逐项写清业务内容与秒段。所选短号也可填本题 `tier3.checks[].file`。直接使用 `evidence` 原件路径始终有效。未选候选不入稿。
- 同一草稿只传改变的字段。`evidence` 内单个路径设 `null` 删除待选材料。改变显示顺序可用 `checked_media` 路径列表，此处只表达顺序。退掉已挂错的原图按 [retire_media 规则](FIELD-RULES.md#先留画面再离开页面)。`--reset` 重写指定草稿，`draft --discard --id R8` 只弃草稿。
- 已判稿只补材料和判断时用 `draft --extend --input "$PATCH"`，复用仍有效的原文和附件。改档另给依据与观察，原有三档记录须核实后明确沿用或更新。只新增图片或录像也可走 `add_media`。仅补已挂证据上的三档用 `{"R8":{"tier3":{...}}}`。轮次、目标和反例字段见[正式规则](FIELD-RULES.md#三档尝试如何登记)。
- `drafts.waiting` 还在录，`review` 表示可以检查，`changed` 要重读原判。`problems` 逐项修。`view` 是含旧附件的完整排序，`new` 标出新增或已变画面。确认有效原件无需重做操作。每个 token 绑定该题版本、当前原件、顺序和回执。可一次确认多题，逐个列 `R8=… R9=…`。有画面才在本人确实逐件核实后用 `--viewed`。原件不变、先前已核过就沿用。
- `confirm` 与 `put` 复用同一校验。多题一起起草或确认时，一道业务题的草稿或附件失效，其余独立有效的题可照常处理。先看回执，只修退回项。题号重复、未知、确认串格式有误或门槛确认无效时整批拦下。若所有确认都失效，原稿也不变。查看逐题 `errors`、`deferred`、`business_judged` 和 `tier3_gate.pending`。没有 token 的草稿不能当判档，任何方法都不能替代有效三档尝试。有效门槛失败立即 `put` 停手。
