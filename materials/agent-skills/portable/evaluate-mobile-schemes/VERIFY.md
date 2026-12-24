# v3.2 现场速查

只读自己的部分。沿用随单函数和原时钟。命令以本单 R 为根，证据用相对路径。已有 `init` 和 `bind` 先查状态，不重开。

## 两方各自读表

主评 `review_mobile flow source`，探索助手 `assist source`。rubric 原样复制返回的 `source.rubric` 哈希值，用原题号，逐项至少含 2、3 档。同档里能单独失败的结果分开写，控件和步骤留在本轮。quote 是该档原句片段。kind 选 state（状态）、view（页面）、delivery（交付物）、effect（动作效果）或 timing（时序）。按需加 object、when、requires（同题必要条件 key 数组）、alternative（同组任选）、rounds、media（image、tree、video 数组）。原文在其他字段时指定 field。完整格式看 [FLOW](FLOW.md)。

```json
{"reader":"自己的角色名","rubric":"粘贴 source.rubric 的原值","items":{"R1":[{"key":"a","tier":2,"quote":"原句","goal":"实际结果","kind":"effect"},{"key":"b","tier":3,"quote":"原句","goal":"增量","kind":"view"}]}}
```

主评把此对象包在 `{"reading":对象}` 中传给 `review_mobile flow propose --input -`。助手直接传给 `assist reading --input -`。两份到齐自动对照。主评用 `flow detail` 看 readings.disputes、tasks，`flow compare --input -` 传 `{"decisions":{"R1":{"choice":"first","reason":"原文依据"}}}`，second 选另一份。遗漏条件用 `flow supplement` 或助手的 `assist supplement` 提 `{"id":"R1","condition":单条条件,"premise":"遗漏前提","test":"区分方法"}`。主评接纳用 `{"ref":"提议编号"}`，拒绝另给 decision=decline、quote、reason。

## 两台机共用操作方式

Android 用 `adb`，鸿蒙把下例两处平台参数都换成 `hdc`。鸿蒙限已校准的 DevEco 5.1.1（API 19）专机，按本单授权自动确认指定窗口。换机、换窗、授权异常或静止间隔不明要停下核对。不得改录桌面或其他窗口。

先看树，以真实唯一控件为目标。主评运行下例，助手将首行换成 `assist explore adb --id R1 --input - <<'PY'`。脚本是受限 Python，禁止原始 shell、外部设备工具和独立采集。图、树与视频在对应机位落盘。仅在本单机位授权范围内采集，正式单缺授权先报主会话。保护高成本三档按 [FLOW](FLOW.md) 做。

```sh
review_mobile script adb --id R1 --input - <<'PY'
print(inspect())
PY
```

- `tap("唯一文字")`，也可用 `id:完整资源名` 或 `desc:描述`。返回操作号和读回树。条件合适才串联。可用 `enter("id:输入框","值")`、`swipe("起点文字","终点文字")`。
- Android 和鸿蒙 6.1.1 专机的自绘区先 `print(inspect("desc:图板",photo=True))` 看本机原图、树和 bounds。用 `touch("desc:图板",bounds=[20,50,640,800],at=[125,215],context="核左侧图块")` 点控件内部。坐标按本机树替换。加 `ms=750` 原地长按，加 `to=[425,215]` 滑动。长按后拖用 `to=[425,215],drag=True,hold_ms=750,ms=720`。按住默认 650 毫秒，可设 500–2500，ms 为移动用时。Android 回执的 host_hold_ms 记录主机等候。核同一次、同一对象的应用反馈和真实落点。未触发先记受阻，别用别处成功或总时长判反例。中断先读回。
- 授权专机的连续拖动与双指缩放。同一画布内，`touch` 加 `to=[425,215],via=[[125,460],[425,460]],ms=1200` 连续经过两个拐点。双指在第一指的 `at`、`to` 外加 `second=[[430,215],[530,215]]`，第二指依次给起终点，指间距必须变化。两者不与 `drag=True` 混用。鸿蒙长按拖动的按住和移动各 500–2500 毫秒。核 `media.video` 和同次前后图，参数回显不能证明已按住。专机按主机收帧时间记录，限时题另核应用计时。自绘无可读字段时 `confirmed=0`，核画面与实际落点。缺组件、授权或触点依据先报受阻。
- 对连续可判的同类变化，一次脚本内 `batch("加一",field="prefix:数量",values=["数量 1","数量 2","数量 3"],protect=["固定控件"])`。首例核实后逐轮比对，字段前后均须可读。也可用 `tap("加一",expect={"prefix:数量":"数量 1"},protect=["固定控件"])`。计数行会变字且没有固定 ID 时，用唯一的 `prefix:` 核整行新值。读回异常立停，先看 attempts、remaining 和末态。没核过效果的操作只算发出。
- 长回执折叠中段，原件看返回的 log、attempts、media。主评原件在 R，助手在 A/samples。未决用 [恢复流程](FLOW.md#未决与恢复)。若工具不返回预期结构，先查报错与原件，不重复发令。

## 仅主评

1. `review_mobile task --id R1 --brief` 看当题。主评打开真实截图和原片，`review_mobile frames evidence/…/record.mp4` 可定位原帧。按 [判档格式](FIELD-RULES.md#判一项交一条) 先 put，含原件、看过的 checked_media 和 tier3 的 action、outcome、checks。前后截图要挂同一动作两端，录像另挂。交付缺失需核完整交付范围和内嵌位置，不能用文件清单否定界面或时序。
2. 用 `review_mobile flow verify --input -` 给 `{"items":{"R1":{"outcome":"verified","op":"实际操作号","finding":"本机可见结果"}}}`。条件编号看 tasks，同题首个二档为 R1、首个三档 R1.3，其余以档位和 key 区分。跨题加 relevance。多个操作用按时序的 ops 数组。自动附前后树和本项已目验的操作画面，其他原件用 `refs:[{"file":"evidence/…","at":"L1-L3"}]`，视频同时给 `"at":"0–2 秒","interval":[0,2]`，按原片实长填写。主张只涉一句时可加 excerpt，原样摘录 observed 或 inferred。以 checked 的 gap 和 attention.open 查漏，可单补。主评主动单拍、显式取帧和 `flow fact` 选用的图或片也送原助手补看。另行看过的原件登记到对应事实或判稿，不能凭补看代替主张核证。
3. 反例 counter 另给 premise、scope、conflict，须有该版三档实际引用的原件。确实受阻用 limited、blocked 或 exempt，给 premise、attempts、limit、resume 和原件。同题同档或下档必要前提已经核实失败，后续确实无法测时用 `{"outcome":"prerequisite","via":"R1.3","premise":"为何必需","finding":"因此哪些未执行"}`。仍交助手核原件，勿把未执行写成反例。任选路径要全部排除，必需条件有一项确实失败即可。候选反例等助手独立核，不送主评自审。试助手方法后在 verify 加 method 编号。拒绝用 flow handle 给 ref、decision=decline、premise、reason、instead、evidence 路径数组。原条件仍须验证。
4. 本机采集授权失败先报主会话。仍无合法路径时，在判稿保留 visual_gap。仅对受阻条件随例外附 `media_limit`，如 `{"operation":"本条件采集失败的操作号","missing":["video"]}`。缺图另列 image。原助手核后只结束适用的受阻部分，授权或现场变化要重核。
5. `status` 看 attention.verification 的 open、methods、audited。缺口仍可处理就继续，等待助手时优先其他工作。`flow ack` 只收求助事件号。`.media` 按缺口补引用，视频区间不越实际时长。保留旧草稿所需内容后才可用 `--reset --extend` 从原判增补。提前 `finish` 要求原助手完成最后查漏。到点交当版，不补测。
