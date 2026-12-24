# 设备和授权

## 鸿蒙双机复验

仅在本次授权后为 lead、assistant 分别新建专机。用 `python3 -B scripts/mobile_lab/harmony_machine.py lead` 和 `python3 -B scripts/mobile_lab/harmony_machine.py assistant`。默认 5.1.1 指定窗口，6.1.1 的建机命令都加 `--dedicated`。设备号和机位目录按角色绑定。先核安装件与身份，出错时不要重装、改包或借用其他设备。

## 系统授权与机位

只用本轮新建的独立模拟器。开工后的专机由两名受托者操作。授权动作会切换前台，不得在用户接管、已有其他共享、时限已过或目标无法确定时重开。已校准 Android 35 模拟器英文系统单应用授权页和上文鸿蒙 5.1.1 中文指定窗口授权页，鸿蒙 6.1.1 另走下述专机流程。不得由窗口授权自动切到整机。

正式测评遇到授权需求时，先说明哪台机、哪个包、辅助组件、实际录制范围和无音轨。Android 35 安装或核对取证和双指助手，系统仅选被测应用。鸿蒙 5.1.1 安装辅助 HAP，每段自动确认系统指定窗口弹框。仅主会话可管理。明确取得用户针对本次机位和操作的同意后才可安装及选择，未同意时停在本地计划。实验机权限不可沿用。以下命令使用本轮真实 R，助手机的 role 换为 `assistant`，两路各核各自的标签和机位。

```sh
python3 -B scripts/mobile_lab/capture_setup.py plan --root "$R" --role lead --label "$APP_LABEL"
# 在项目根目录，已取得本次用户许可且取得业务方空闲机位后才运行下一条
python3 -B scripts/mobile_lab/capture_setup.py enable --root "$R" --role lead --label "$APP_LABEL" --user-approved "$REQUEST"
```

**Android 35 可选同权恢复**　须本次明确同意同机冷启或已确认的取证进程崩溃后自动重绑，以及短暂切换到系统单应用选择页并核实首帧、无声短片。取得上述授权才可在 enable 带上与 plan 相同的 `--allow-rebind` 和对应 request。未指定时仍只授权当前任务。禁止套用其他机位或旧单许可。前台、安装件或授权不符先核实，不能重试选择或换用整屏录制。

**鸿蒙 6.1.1 专机**　建机时运行 `python3 -B scripts/mobile_lab/harmony_machine.py lead --dedicated`，为助手另用 `assistant`。第一行是该角色的 MACHINE_DIR，第二行是供本单绑定的设备号。新机绑定后，上述 plan 和 enable 都须追加 `--dedicated "$MACHINE_DIR"`。本次许可须涵盖该机的投屏组件和完整设备画面，含键盘与系统弹窗。只用设备侧 Hypium，既不采 Mac 也不录音。须已备好与 `review_dedicated.AGENT` 摘要相符的 ARM64 组件 `~/Library/Caches/evaluate-mobile-schemes/uitest-<完整摘要>.so`。不合即停，不覆盖同名异版，不回退到 Mac 录制。每段原始帧上限 96 MiB，按短业务动作分段。核采集回执的 `clock`、`maxGap`（毫秒）、`arrival_s` 和真实画面，短暂状态与精确用时另证。

鸿蒙目标包需用本单 `package hdc --artifact "$ARTIFACT" --install` 先核主评机首次安装，再绑定。若需启动已绑定的主入口、或在全新助手机上首次安装目标 HAP 并启动，两条命令都加 `--prepare-target`，授权说明要含对应操作。已有包身份不明时停止。辅助 HAP 属于本单本机位，配对令牌只落本机私有目录。

`plan` 只读本地绑定。`REQUEST` 为该次计划的 request，用于核对角色和现场，不是用户许可。安装件须已绑定，已有异版同名包不会覆盖。Android 系统授权后读回原任务和服务。原连接尚未就绪或首次状态为空，只在同一授权、同一端口有限次重读状态。每次重试先核前台和服务，不重复点选。任务或授权变化、回复损坏、错误应用和已有采集均停止。鸿蒙检查系统镜像、安装证明、窗口和辅助程序，5.1.1 实际取证时再核指定窗口授权。返回成功仅表示通道准备完毕。实际取证仍由受管入口完成，不能依据授权回执判为录上。
