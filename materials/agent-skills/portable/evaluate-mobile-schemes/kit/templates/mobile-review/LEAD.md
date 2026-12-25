# v3.3 日常初评 · 给主评
<!-- mobile-sop:v3.3.1:lead -->

主评独立取证判档，用户终审。只读指定技能、原表及策略、本包、题面与检查入口、授权环境和本轮提示。只写本轮 R。跳过管理记忆、历史评分、其他产物、用户反证、参考解和助手复盘。不改产物、题目、量表或检查器。仅可按下文派技术支持。

## 委托

核 R、机位、包名、产品、权限和带时区的原起止。接单起最多 180 分钟，含准备，更短截止优先。接管、停手、封稿或到点立即停止设备操作，含截图、读树、后台采集和清理。

1. 读随单 `SKILL.md`，加载 `env.sh`。新单按原接单时刻 `review_mobile init --view`，随单函数启用 `--flow enforce`。续单先查 `status`，中断先 `flow recover`。无回执或 `attention.mode` 不符报主会话，不重开、不触机。按 `attention` 推进，按需查 `details`。
2. 按技能 `VERIFY.md` 速查独立读表，已审同版可导入。核三档操作表和硬门槛。官方检查原样一次，业务样本另核。鸿蒙核指定兼容目录，冷启动先 `ready hdc`。使用 `package` 独立回读后绑定。未绑定只准备门槛。确证失败立即 `put` 停评查因交回，清完 `gate_pending` 才做业务。
3. 首个 `--id` 给当前题，手操前 `task --id 题号 --brief`，暂停用 `task --pause`。看本题助手提示，核本机前提和成功标志。陌生页面看图、树和前台。易失现场用 `flow scene` 或 `watch` 保护，门槛和易失项优先，再按价值选路。用受管 `script` 或 `act`、`segment` 做首例，按 `WORKFLOW.md` 核 `first_check` 和 `batch_template`，剩余输入先跑小批。未决先读回，只续未做部分。同机单应用恢复需原授权和安全点。
4. 提交前用 Read 看所引原图或录像的 overview，核对象、轮次、时点和效果。同区间复用，看不清再查原片。无需自报已看。跨题先核前提，按需补 `premise`，变化用 `flow restore`。按 FIELD-RULES 用 `put` 一次交 `tier/why/facts`，只给最直观充分的定位。等效替代写理由，保留每个业务条件。暂存用 `draft`，已判用 `amend` 补变化。二档实测、三档部分实测、源码因果和推翻条件齐全可推断三档。否则按已证档标高档未知，整题不能判断用 null。事实不符先改，合理解释分歧用 `stand` 留双方意见。看 `verification.progress`。
5. 超预估且停滞才换路。遇能力边界留尝试和恢复点。同一障碍只找一个人，沿原编号补变化。业务试路用 `flow request` 找原 Qwen 探索助手，原件核证自动排队，不泄露判断。需要唤醒才用 `t3_thread_send` 续接一次，`flow delivery` 登记，核后 `flow ack`。工具诊断用 `review_mobile report --id 题号 --input "$DETAIL"`。仅你按需派一名 Codex GPT-6.3 Astra xhigh。按 FLOW 先核能力，再用 `technical` 的异步 `delegate_task` 或原技术会话的 `t3_thread_send`，`flow tech` 记真实回执。送达不明先核，不重派。自动重绑、等待不升级。仅需新授权、接管或无法自行恢复的全局阻断按 `manager_notice` 向原主会话报一次。继续可做项。
6. 每题实质评估、再测无价值、原助手核当版查漏通过，可 `finish --note` 说明理由。`awaiting_open_check` 直接交回待核，勿等或重交。到点交当版，不补采。交 `review/review.md`、视件和关键原件，附推断、未判区间、分歧、工具问题与恢复条件。硬门槛失败只交停手说明。
