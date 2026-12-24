# v3 现场决策与恢复

只在首次建条件、发生分歧或中断时查相应小节。常规 `act`、`segment`、批量及取证操作本身会返回 `attention`。一次操作只围绕一个可核目标。原件保留在 R，`details` 指向完整输出。设 `MOBILE_REVIEW_FULL=1` 可直接看原始回执。不要把收件标记为采纳。

## 开工与量表

已有 `review_mobile` 函数沿用。[默认入口](SKILL.md#开工一次)开新单时传 `--flow enforce --view`，离线推演可用 `--flow observe`。旁路记录会挡住的策略，不解除身份、接管、截止及未决保护。开工或接续时若缺少约定的流程标识，停止发令，告知主会话核版本。用 `flow recover` 读上次现场。身份或时钟异常即停。

`review_mobile flow source` 只给原题。主评与原助手各自先按原句独立提炼全表，再对照。操作顺序、推荐入口和本包控件另记，不能当作评分要求。使用原始题号，保留缺号。下例占位文字替换成原文。条件给出唯一 key、tier、原句 quote、目标 goal。可加 rounds、object、scope、evidence、sequence、alternative、when、exception、requires、ambiguity。requires 只能引用同题其他条件。field 默认 anchors，亦可引用 action、rubric、evidence。

```json
{"reader":"主评","rubric":"原文摘要","items":{"R7":[
  {"key":"base","tier":2,"quote":"档位内的原句","goal":"需直接观察的结果"},
  {"key":"extra","tier":3,"quote":"原文增量","goal":"只写本条件","rounds":2}
]}}
```

主评用 `flow propose --input "$READING"` 传 `{"reading":上面的对象}`，助手用 `review_support.py --root "$R" source` 取得无首次答案的原文，`reading --input "$SECOND"` 交独立对象。主评 `flow compare`，必要时加 `--input` 指定 `{"decisions":{"R7":{"choice":"first","reason":"对应原文依据"}}}`。实质歧义交主会话，不擅定严宽。只有 `reusable=true` 才可 `review_mobile flow export > "$R/requirements.json"`，按同版由主会话转交这一份文件。新单 `init` 加 `--requirements "$FILE"`。已开工用 `flow diff --input "$FILE"` 核位置和字段变化，同版可 `flow reuse --input "$FILE"`。有差异时在两人交读表前用 `flow carry --input "$FILE"`，只沿用未变化的已审题，两人对剩余部分独立读表。不跨单带入状态、方法或分数。未审题直接按原文探索，不等助手。复核晚到仍保留现场，新增的分支需独立证据。

**先核设备。** 冷启动用 `review_mobile ready hdc` 或 `ready adb`，只有 `ready=true` 才说明启动和系统用户就绪。未绑定只准备门槛。按[安装件核对](FIELD-RULES.md#先硬门槛再按路径做业务)执行 `package` 和 `bind`，留安装与独立读回记录。官方链与业务服务分开记录。不要把启动、通信、工具或样本失败直接判成产品失败。

## 现场保护

下面均为 `review_mobile flow 子命令 --input -` 的 JSON 示例，输入可换为文件。用 `flow detail --id R7.3` 查原句、缺口、条件和依赖。R7 是基线，R7.3 是三档，已审拆分任务按实际编号。先保住要消失的窗口，再做顺路三档、未覆盖业务、需准备的三档和低把握探索。

| 子命令 | 一次性输入与含义 |
|---|---|
| plan | `{"tasks":{"R7.3":{"after":["R7"],"uses":["source"],"strategy":"另一条有依据的路径"}}}`。只填真实依赖。兼容取证可加 ids，判断仍逐题 |
| scene | `{"task":"R7.3","window":true,"locks":["id:cancel","text:Cancel"],"next_step":"先保基线，暂停一项核另一项"}`。普通顺路机会用 onsite。锁写当前实际控件键或受保护资源 |
| watch | 在 scene 的输入上加 `"when":[{"field":"text","prefix":"运行中","min":2}]`。仅在本包已核实树特征后启用。也可用 id、desc 和 equals。在本包前台的 `act`、`segment`、`shot --tree` 中核对。受管 script 也按本次树匹配。匹配后在实际发令前保护，滑动和拖拽核两端。定位不唯一、画面和树冲突时先看图 |
| wait | `{"task":"R7","target":"对象编号","event":"完成","locks":["id:cancel"]}`。异步等待期间可以处理无冲突工作。`wake` 传对应 task、target、event、epoch。结果超时等意外中断时另给实际反馈 actual 和等待后新原件列表 evidence，保留原有现场锁 |
| defer | `{"task":"R7.3","reason":"external","missing":"缺少独立账号","resume":"授权后恢复","evidence":["evidence/attempt.log"]}`。原因限 external、conflict、prerequisite、permission、counterexample。不能只因昂贵跳过。`restore` 给 task、changed、evidence，多项失败分别给 target、premise。客观受阻可用 `block` 给 task、reason、evidence |
| sample | `{"chain":"business","name":"本次服务与样本","checks":{"readable":true,"discriminates":true},"files":["evidence/probe.log"]}`。官方链单独用 official。服务能响应不能证明样本适用 |
| attempt | 仅完整探索尝试才记录。给 task、target、method、premise、outcome。empty 表示没有新增信息，progress 需另给 basis。普通点击和有效等待不计失败 |

已有充分原件可用 `preserve` 给 task、refs（`flow fact` 返回的编号）、basis，只解除这个现场的保护，不宣布整题完成。量表明示的条件分支经核实不成立，才用 `not-applicable` 给同样字段。两者均核对当前代次的已验证事实。陌生页面尚无可靠控件时，主评先观察，补录 `scene`。程序无法预知陌生现场，也无法拦截受管入口外的发令。

### 受阻复核

`flow block` 的 `reason` 写本题对象、方法、参数与实测反馈。跨题复用整组原件或现场代次变化时，回执提示核前提。受管模式只在提前 `finish` 时检查，照常保存判档，到点交当版。

- **仍适用**　核对后 `flow block --id R7.3 --input -` 传 `{"premise":"同一窗口、相同采集参数，日志第 12 行覆盖本题"}`。首次登记也可一并给出。
- **条件变了**　`flow restore --id R7.3 --input -` 传 `{"changed":"改回原生尺寸","evidence":["evidence/config.log"]}`，只测最能区分原因的一步。录屏用可逆动态短片，看回放能否辨认切换。未试保留缺口，禁止把一条路径的失败外推到别题。

## 未决与恢复

命令退出成功不代表操作生效。单步取新树，分段每个副作用发令前检查，批量在首个异常处停，保留已核前缀。用主评首例的 `repeat --id R7 --part 分段名 --check 'changed 标识@checked' --times 2` 只给剩余输入。核首例命中、对象和判据，再运行回执中的命令。未校准或有语义分叉时交回主评。不用空模板、自写循环或旧现场绕过。

已校准后仍需单步验证，用 `act … --exception "$FILE"`，文件给 `{"reason":"not_repeatable","why":"本次末项输入会走不同分支","resume":"核完回到同一列表","evidence":["evidence/first.json"]}`。另可用 equivalent、unstable 或 defer 的客观原因。例外只用于已校准动作，不能解除保护锁、接管或截止。

受管自写脚本走 [script](VERIFY.md)，只允许本轮本机逐步发令。单次外部命令不再获得设备执行许可。

HarmonyOS 未决操作遭其他包弹窗遮挡时，先核原始树中弹窗包、唯一控件与文字。仅允许 `review_mobile dismiss hdc --op "$OP" --tree "$TREE" --package "$OVERLAY" --control "$ID"` 请求“取消”。确有第二个退出提示时用新的原件和另一个控件核“退出应用”。不授权、不重复关闭，最后仍要核实本包原动作。用户接管时全部停止。

## 核对材料

`flow fact` 传 `{"task":"R7","files":["evidence/after.json"],"subject":"对象","action":"暂停","effect":"保持暂停","level":"verified"}`。原始观察用 observed，假设用 hypothesis，未发令给 delivery=not_sent。可带 series、录像 interval 起止秒、依赖事实 depends、关联操作 op。助手样本不能当作主评原件。

`flow cite` 传 `{"task":"R7","refs":["事实编号"],"claim":{"action":"暂停"},"answer":"主评核实的结果"}`。只比主张需要的字段，适用即止，片段错配先换材料。反例已足以回答原句才给 counterexample=true。现有状态作前提给 live=true。只有主张需要同一次采集时给 claim.same_capture=true。历史原件可佐证当时发生过的行为，不代替当前状态。具体冲突用 `flow challenge` 传 ref、reason。未拆分的一般任务由原有 put 记录同步，争议和细分条件只补涉及的部分。判档和提前交稿仍按[三档判据](FIELD-RULES.md#三档尝试如何登记)。

## 求助与回执

**技术故障交给主评的 6.3 xhigh。** 工具、构建、录屏或环境问题按[工具回报](FIELD-RULES.md#本包适配与工具回报)准备 tool、expected、actual、evidence、impact、fallback 六个字段，去掉凭证。用 `review_mobile report --id R7 --input "$DETAIL"`。仅主评有以下一次子委托权限。自动命令异常只留台账，超预估只触发探索观察。

1. 先核原时限、授权与 `technical`。本会话首次派单前按平台规则核 `orchestrator_capabilities`。按回执原样调用 `technical.delegate_task`，固定 `mode=async`、Codex `gpt-6.3-astra`、`reasoningEffort=xhigh`。之后仅用 `technical.t3_thread_send` 续接同一助手。没有参数不发，无权、路由不符或未明报主会话，不降档、不另派。只交报告编号和必要定位，不转发自由文本。
2. `review_mobile flow tech --input -` 传 `{"ref":"报告编号","receipt":{}}`，将实际平台回执放入 receipt。先登记派出回执，再继续工作。按平台 next 处理完成通知，不轮询。收到完成通知才查对应 task_status，核实目标并用同号登记。中断用 `flow recover` 查原号。首单未登记时新报告保留，核清回执后再报该项。
3. 技术支持只读本单指定材料，分清已证范围、假设和未试方案，选一项最小验证，给判据和失效条件。主评本机核后用同一命令传 `{"ref":"报告编号","result":"verified","basis":"原件定位及实际效果"}`。仅看到或不适用填 seen 或 not_applicable。回执不处置工具台账。

**业务试路找原 Qwen 探索助手。** `flow verify` 后原件自动排队，核证无需另发判断。仅遇真实障碍才求助，易失现场可加 `urgency:urgent`。 `flow request` 传 `{"task":"R7","problem":"希望核实的障碍","obstacle":"同一障碍的固定标识","context":{"evidence":"evidence/attempt.log"}}`。等候中的原助手可直接收件。收到 `t3_thread_send` 参数时由有权限的会话原样调用一次，`flow delivery` 传 ref、result（started、steered、queued、failed、unknown）、basis。不能把登记或生成参数当成受理，送达不明交主会话核对。建议回本题或下一重要回执。用 `flow detail --id R7` 的 `support_details` 按编号展开原件依据、适用前提和处理状态。`flow recover` 只带未处理信息与当前前提下的 `active_failures`，不会再次投递。按实际情况 `flow ack` 传 ref 和 result（seen、verified、not_applicable）。无风险不打扰主评，实质人工决策交主会话。一次普通拦截不唤醒。连续危及同一保护对象、同一前提反复无进展、已引用事实发生冲突或首次严格超预估，生成对应事件。未送达须先核平台，确认原请求未送达才可 `flow route` 给 `ref` 和 `retry` 依据，同号接续。截止时交当版，不等助手。
