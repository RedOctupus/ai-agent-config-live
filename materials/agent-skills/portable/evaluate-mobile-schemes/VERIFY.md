# v3.3 现场速查

只读自己的部分。沿用随单函数和原时钟。命令以本单 R 为根，证据用相对路径。已有 `init` 和 `bind` 先查状态，不重开。

主评照常 Read 所引原图或录像 `overview`，原片与秒段照常引用。已有关键帧看得清就复用。主会话核打开记录，`lead_open` 待核不耽误下题。交稿返回 `awaiting_open_check` 时如实交回，无需再发命令。

## 两方各自读表

主评 `review_mobile flow source`，探索助手 `assist source`。rubric 原样复制返回的 `source.rubric` 哈希值，用原题号，逐项至少含 2、3 档。同档里能单独失败的结果分开写，控件和步骤留在本轮。quote 是该档原句片段。kind 选 state（状态）、view（页面）、delivery（交付物）、effect（动作效果）或 timing（时序）。按需加 object、when、requires（同题必要条件 key 数组）、alternative（同组任选）、rounds、media（image、tree、video 数组）。原文在其他字段时指定 field。完整格式看 [FLOW](FLOW.md)。

```json
{"reader":"自己的角色名","rubric":"粘贴 source.rubric 的原值","items":{"R1":[{"key":"a","tier":2,"quote":"原句","goal":"实际结果","kind":"effect"},{"key":"b","tier":3,"quote":"原句","goal":"增量","kind":"view"}]}}
```

主评把此对象包在 `{"reading":对象}` 中传给 `review_mobile flow propose --input -`。助手直接传给 `assist reading --input -`。两份到齐自动对照。主评用 `flow detail` 看 readings.disputes、tasks，`flow compare --input -` 传 `{"decisions":{"R1":{"choice":"first","reason":"原文依据"}}}`，second 选另一份。遗漏条件用 `flow supplement` 或助手的 `assist supplement` 提 `{"id":"R1","condition":单条条件,"premise":"遗漏前提","test":"区分方法"}`。主评接纳用 `{"ref":"提议编号"}`，拒绝另给 decision=decline、quote、reason。

## 两台机共用操作方式

Android 用 `adb`，鸿蒙把下例两处平台参数都换成 `hdc`。鸿蒙 5.1.1 只录已授权的指定窗口，6.1.1 仅另获整机许可的专机可录完整设备画面。换机、换窗、授权异常或静止间隔不明要停下核对。不得改录桌面或其他窗口。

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

## 短窗与同机恢复

Android 已绑定本包，受管 `review_mobile launch adb --id R1 --activity .MainActivity` 启动。确需同机冷启才加 `--cold --why "业务理由"`，题面公开的字符串参数可用 `--extras 文件`。不清数据。回执丢失用 `--check` 读回，别重复启动。只在同机、同包、同角色、同期限且另有恢复许可时自动重绑单应用。未决、接管、保护现场、授权不明时不切换。不用裸设备命令。工具报错看 [FLOW](FLOW.md#求助与回执)。

极短布尔切换可在受管 Android 脚本首步用下例。限交付 `instruction.md` 独立标题声明的 `files/名称.json` 和唯一可点击原生 ID。先核本机真实字段、前台和起态。每次发出都独立读回。保护字段变化、反馈不符或只完成一侧即停。未决先读回，不能整段重跑。

```python
print(pulse("id:pause",file="files/state.json",field="paused",start=True,protect=["screen","seed"],ms=160))
print(snapshot("files/state.json",fields=["tick","paused"]))
```

单次反转用 `toggle`，参数同上，省略 ms。ms 只是中间停留时间，按实际记录核时。短窗优先连续原片和公开字段，避免为传图错过时点。不同步数的结果不可当同一步对照。

## 仅主评

1. `review_mobile task --id R1 --brief` 核本题和成功标志。按原件实际所见，`review_mobile frames evidence/…/record.mp4` 可定位帧。参考 [判档格式](FIELD-RULES.md#判一项交一条)，一次 `put` 提交 tier、why、facts。首个二档条件一般是 R1，首个三档为 R1.3，以 `flow detail` 为准。一次操作的两端可用一个 op，决定性的截图或片段用 refs。缺授权保留障碍和已有原件，旧格式的 media_limit 无需搬入 facts。
2. 助手核证自动排队。确实采用时在对应事实加 method 编号，用收到建议后同一对象的本机操作核验。独立走通直接交实证。拒绝建议用 `flow handle` 给 ref、decision=decline、premise、reason、instead、evidence 路径数组。核 `verification.progress` 和 `attention.open`，只补能改变结论的缺口。无法判断保留未知。解释不同交用户裁决，事实冲突先核实。
3. 当版查漏通过且继续实测无价值，`finish --note` 写理由。到点交当版，不补采。
