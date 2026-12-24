# 正式验收及已冻结任务的兼容流程

> 本包按 v3.2.0 发布清单分发。以下 references/ 指向本地历史补充资料，未随包提供。调用旧契约或承诺台账检查前先核对应文件是否齐全。

仅按 SKILL.md 指定条件进入。旧批次保留原清单和口径。新任务即使要求正式验收也受同一三小时总截止约束。交付检查 passed 仅反映检查结果。按 coverage 各报实际判档、业务判档和待核数，有缺口按部分判档交回。下文新批次指选择正式验收的任务。

## 正式验收起步

1. **先手操探索**。在授权设备逐步观察和操作，核入口、前置、目标状态、恢复方法、动态行为和取证成本。首次探索即可手操，不必先写脚本或等两次失败。探索记录可直接满足对应的预检与组件检查。正式判档证据从 start-gate 后采集。
2. **逐项选择**。一次性可观察的布局、入口和普通交互优先 manual；多轮重复、压力、精确时序、请求竞争和批量一致性用 script；需人眼确认同时有自动测量的项目用 hybrid。结合量表要求、已有可靠路径和实际成本决定。不能为省脚本省掉轮数、对照、录屏或复核。
3. **按 SKILL 的复用边界选脚本**。跨产物只复用通用操作，不复制业务探针、页面假设、设备标识、证据或评分。手操后确需脚本才按平台和节点查 scripts/reuse_operations.py。同产物已验证的路径核对初态、预期、依赖和页面后再选用，复位后独立复验再接入校准，源码列入 probe_files。记录所用来源和调整。不同产物的候选只供阅读。
4. **同一条正式链**。双端 PLAYBOOK 约定每项 mode、why、evidence 及相应手操步骤或脚本清单。所有方式均过通道、六类组件、格式预演、冻结、复位和启动检查。纯手操免业务探针与脚本冒烟；混合只校准自动化部分。正式手操用 scripts/assessment_modes.py begin/finish 按项一次登记，绑定原始文件和操作日志。只有冻结时预先声明的手操可用于判档。链中不得改方式绕过失败，计划内抽检仍走 planned。旧批沿用原清单。

## 冻结前先核现有证据

1. 首次探索、每次失败和收到交回时，先逐项列出已有证据、能证明的事实和唯一缺口。核本次产物、机位、前台、初态、动作送达、时刻及可观察结果。证据齐直接采纳，禁止为换工具或确认已知事实重复操作。自动化失败但手操已验证同一动作，先记测量适配问题。绕行只能证明导航可用。对业务的通过或扣分另取正式证据。
2. 冻结前按双端 PLAYBOOK 用 `scripts/preflight_evidence.py` 离线复核已有记录。通道只补受支持的失败项，组件可一次采纳六类的既有结果。失败的业务脚本可显式撤下，关联项改为预登记手操或混合，保留其余脚本校准。原失败与预算保留。Agent 实测独立于 HUMAN_CONFIRMED，不能代用户签认。
3. 只有确实缺证才补最小动作。界面机械失败最多两次即停止改脚本，Agent 可据新鲜截图或布局逐步定位并核前后状态，无需用户代操作。排障手操合计最多两次、180 秒，取剩余预算较小值。无法送达、同一假设无新判别力、达到停手线或剩余时间不足时立即交回，列明已证事实、缺口和可选决策。跨探针同节点由 Agent 累计。禁清账或扩大权限。
4. 时序、并发和压力保留可核的定量证据。观察效应需要同对象、同初态、等长窗口、同一已核实动作，只有观测工具不同。无工具组必须推进。两组均不动、动作未证送达或仅有最终完成，都不足以判断观察工具影响或归因环境、模型。不要重复已失效的空等。
5. 仅决定继续自动化或沉淀可复用脚本时，才固化参数、定位、断言、超时与清理，复位后独立回放。两败后继续自动化按 PLAYBOOK 在 retry.json 记 node 和 route，manual 路线保留五件套，其他路线说明依据。回放不符即停。候选须回放和校准均通过，经验记录注明边界。冻结后禁止换方式或补跑。

## 每次测评默认执行：经验采集与下轮迭代素材

无须用户另行提示。开工、派单、续跑、暂停和交付均适用。每个产物用自己的评测根目录 $R，合并报告也分别沉淀。复盘独立于正式证据、评分、冻结文件及报告。只记真实经历，禁为凑数加测、绕过停手、自动改技能或泄露账号、令牌和个人数据。

1. **开工即建档**。首次取得工作区后执行 `python3 "$D/eval_experience.py" --eval-root "$R" init`。双端新 runner 也会自动建档并追加阶段、用时、退出状态。续跑先看已有记录。非模板评测也须执行，人工操作和脚本外耗时由评测 Agent 补记。
2. **随事追加**到 `experience/EVAL-EXPERIENCE.md`。关注效率与空转、产物探索、工具复用、测量与归因、诊断恢复、技能规则、人机介入和成功实践。区分产物缺陷、工具、环境、方法和规则。普通事件简记，重大事件逐条写编号、时间与阶段、分类、目标、现象、初判、每次尝试及结果、根因与可信度（已验证/疑似/未确认）、有效方法、次数与实际耗时、影响、原始证据相对路径、现有规则覆盖及失效原因、预防办法、改进和回归方法、适用范围及 P0/P1/P2。保留成功做法和被推翻的假设。
3. **暂停或异常**。立即落盘两份阶段小结，在上述命令中用 `pause` 替换 `init`，记录未决项和恢复入口后交回，不为复盘继续测。强制中断后下次先核最后一次开始与结束，缺失标未确认。采集失败单独报告和补记，不改变原退出码、评分或停止决定。
4. **每个产物结束**。用 `finish` 替换 `init`，在经验文件总结总耗时、分阶段耗时、重试次数及原因、可确认的无效耗时、主线程和用户各自介入次数、工具问题、测量失效与返工次数。区分累计快照和单次记录，不重复相加，重试时间不能全部算浪费。未知写未统计或未确认。
5. **写实质结论**到 `experience/EVAL-IMPROVEMENTS.md`。按影响列最多五个问题、实际损失及成功做法，评价保留、修改、新增、简化和待验证项。每项指向事件与证据，注明跨平台/平台/同类场景/当前产物、优先级、改动位置（技能/脚本/模板/工具/派单）、具体方案、预期收益、风险和验收办法。单例不推成全局规则，无新增项明确写核对范围和原因。不能只交自动时间线、模板或空泛建议。
6. **交回前核对**。两份文件都要有本次实质内容。向主线程或用户简报最有价值的发现和两份文件路径，缺失如实披露。无需用户批准采集，后续技能改动另行安排。

## 新批次预检（补充 R-1-08 / R-2-14）
- 新工作区立即使用本版，已有批次沿用原模板、清单和证据。派单写明产物、机位、预算、停手边界。每个产物独立探索 10 分钟内记录入口、导航、恢复、数据准备、观察时机、限制和证据到 preflight/exploration.json（见各端 PLAYBOOK），到点未完成交回。只复用操作方法，禁沿用其他模型的页面假设。
- 通道由 runner 的 preflight 或 channel 登记，已有实测可直接用于生成契约。明确缺口可用上述离线复核。先 seed 并核读，save-only 不当实时状态。下载中间态需先验证测试服务延迟可控、过程可见、结束恢复。瞬间完成不能证明暂停或取消，禁改官方检查器和被测包。
- mark_observation 的 context_valid 须核身份、页面、前置、完整观察范围和样本；业务缺项写 missing 和 business_passed=False，保留候选待正式复核。空读、页面错误或采集不完整判测量无效；业务未决用 None。旧 mark_path 的 ok 也只代表测量有效。预检不作正式得分证据。
- 失败先保存现场，依次核页面/seed、设备与隧道、最新位置与遮挡、事件命中、观察时机。对照分别从相同页面和数据态开始。跳转后控件消失不能证明旧坐标过期。导航只用本产物已验证路径，核前台及目标页，兜底不能代替被测行为。区分工具、环境、业务和未决，已有验证可直接引用。
- scripts/attempt_guard.py 监管新模板。通道、校准（组件和全部探针合计）各限执行 1500 秒和墙钟 2100 秒；单探针从首次开始限 600 秒。设备重试前填 retry.json。离线复核直接引用 proof，无需重复填重试说明。三连败或阶段累计四败停手交主线程，离线复核也需最新 after 和授权。明确授权后仅一次验证，仍败或超预算交用户。程序仅校验授权记录结构，须核原始授权。禁清账、改名重试或以人工确认掩盖机械故障。正式全链沿用原快停、抽检、证据与交付要求。

核心原则：**先验证测量有效，再归因模型；先补自己的取证缺口，再给模型降档。** 四个类级门闸覆盖整类问题；具体设备坑只是实例（references，可增长不改门闸）。
**单一权威**：本文件=类级不变量+规则 ID；细则/表/矩阵全文在 [contract](references/evidence-contract.md)；机械实现在 scripts；实例在 [pitfalls](references/mobile-pitfalls.md)；叙事在 [CHANGELOG](CHANGELOG.md)。规则↔RED↔测试溯源见 [rule-trace](references/rule-trace.md)。改规则只改 owner 一处。

## 门闸 1 · 测量有效性
- R-1-01 适配层：HarmonyOS=preflight(`--target/--add-port/--clean/--fixture-port`)/observe(`--target/--tag/--out/--against/--require-change/--stable-secs/--allow-confirm/--allow-system-dialog`)；非 kiwix 必给参数；改后跑假 hdc 冒烟。Android=项目侧 aobs/aact（见 android-adapter；其 `--allow-system` 对应 observe `--allow-system-dialog`），语义同命令族不同。
- R-1-02 划界：门1=观察有效性（valid=false 作废）；门2=证据完备与归因。观察无效不进诊断环；观察有效但 tap 无效才进。
- R-1-03 委托脚本：preflight ok=false 禁开跑；observe valid=false 作废；仅剩一问=契约分支/前置对吗（测错分支=无效测量）。
- R-1-04 设置类生效硬判：`observe --against` 比 bounds/text；无差=读值≠生效=无效观察。
- R-1-05 通道语义与健康：核写时机(save-only vs 实时)/计数 scope(会话级)/时延(dump 等 idle)/健康(孤儿注册)；活体断言禁直读 save-only；计数会话级；连续动画用 screencap/日志；dump 连败先查工具态。细则 contract §13.5。
- R-1-06 主体与操作定位：探针入口核 installed sha=目标模型（交付件/重编件任一）；布局变化后重定位，禁跨状态缓存 bounds。
- R-1-07 自述≠证据+损坏分支分离：自述不作保留/生效 readout（读业务值前后比对）；损坏分运行中(保留可断言)/冷启动(无备份⇒只断言无效处置，误导文案另计)；模式/动画类断言推断≠观察，须对照连拍/录屏直接观察。contract §13.1–13.2、§13.5。
- R-1-08 开工预检与通道契约：全链/主证据采集前须在已装目标产物上跑 `channel_preflight.py`（或等价实测）落 `channel-contract.json` → [channel-preflight](references/channel-preflight.md)；通道写时机/时延/观察者效应/可达性/日志须实测或 HUMAN_CONFIRMED 人工确认，禁沿用上模型/上批假设；预检/校准产物不得作判档证据；`passed=false` 或必需通道未测无确认禁放全链。预检在官方原样全量装好的官方重编件上做，冻结该产物 sha 为唯一 `eval_artifact_sha`。HarmonyOS 可交等价实测契约，人工确认须有真实授权记录。**v2.15 校准两层**（冻结前置）：① 组件自检——6 类固定词表 `text_input_exact/tap_state_change/scroll_locate/screenshot_container/recording_fresh/timing_window` 全部必测（`passed=true`+`observed` 非空，`applicable=false` 视为未测），落 `preflight/components.json`；② 仅脚本部分逐项最小路径干跑——`plan.probing.smoke` 每个探针跑真实测量函数 rounds/次数降为 1（不另写玩具分支、不缩短真实等待），真实函数自打点 `executed_paths`，探针声明非空 `required_paths`（门校验 required⊆executed 且每条 `ok:true`+`sample`），超时/失败/缺项禁冻结，落 `preflight/calibrate-paths.json`；两件合计硬上限 **1500 秒**（到点硬停=校准失败禁冻结）；校准产物不作证据。

## 门闸 2 · 证据完备与缺口义务
- R-2-01 覆盖矩阵：coverage.py `--rubrics/--checks/--probes`(action-anchors 格式必给)/`[--item]`；冻结前按缺口选手操或探针（未测不得降档）；checker PASS≠锚点全证、FAIL≠缺陷。**屏蔽/过滤类断言须覆盖所有展示入口**（列表/排行/新应用/搜索/详情作者其他/统计），漏任一入口=证据不足不得占 2 档（12-11 R41 排行泄漏事故）。
- R-2-02 双层契约：机器层 record JSON / 人话层四句理由+复核指针；内部标识只进机器层（代码级条目豁免）；逃逸口原则=人读层同受门校验。contract §1–5。
- R-2-03 触发器强制（门按 rubric 文本独立判）：数值→oracle；状态机→对账；负向→negative≥8字；动态→录屏；未测→untested+枚举+处置。contract §3。
- R-2-04 未证枚举处置：evidence-gap 先补否则封顶2；sample-unreachable 封顶2+flag+补法；tool-limit 记边界不扣模型；user-deferred 暂定+仲裁。设计性不可达经用户口径可重分类 tool-limit+override。contract §9。
- R-2-05 便宜三判：冻结前缺证且一次操作即可核实→只补缺项；重装/多轮/新样本/新设备=不便宜→untested+flag；不确定→问用户。contract §6。
- R-2-06 纵深：deep 仅由锚点量词门侧独立推导；rounds 真实轮数+rounds_source 诚实；deep→rounds≥3；shallow/mid/deep 分级与 depth_override 三字段+trivial-tier-delta；冻结 rubric 禁改、flags 送质检。contract §4。
- R-2-07 回归判别力：门改动跑四套（证据/交付/变异全杀/假 hdc）；只测好记录=无判别力=禁交付；--items 须 --allow-partial；--frozen-sha 缺省拒绝；补丁带 assert+回归+变异。
- R-2-08 复跑完整性：部分重跑不覆盖整跑被引产物（合并写入+per-run 副本）；重跑后引用审计（文件存在≠被引内容在册）。
- R-2-09 复跑前置自保证：--only/隔离须自保证前台与状态前置；前置崩溃按复发治理结构性修。
- R-2-10 降档前必答：缺证本轮能否便宜取得？冻结前按缺口补证。冻结后只用计划内复核，仍缺证标未测或暂定，写明边界与补法。评测侧缺口不得变模型扣分。
- R-2-11 点不动诊断环：全图指认遮挡→假设→定向补测→复观→归因后才下≤2；禁脚本静默排除；record 必填 ineffective_diagnosis。contract §8。
- R-2-12 用户手测一等反证：先自审取证/分支/屏幕/时序缺口，复测 reconcile 再改判或维持（维持附反证）；闭环见项目 user-handtest/。
- R-2-13 演绎型三档。已冻结链沿用原口径。新正式验收按本产物和锚点判断，classify_deductive.py 仅筛出有二档依据和源码论证的确定性重复候选。采用演绎时保留原论证、固定种子抽查和报告双清单。实测充分可直接用，未采用演绎的新增提示项不用补表。明确轮次、边界、动态、渲染和系统效果用实测，不可达或已证缺陷不得推断通过。contract §4。
- R-2-14 清单冻结与零重跑：全链前冻结 `plan.json`（rubric 全项→预登记手操或脚本或混合→证据规格＋mp4 mid/window 声明＋探针源码 hash＋计划内重复规则/目录容器），records/报告骨架过 `check_evidence_mobile.py --plan-check` 与 `bind_report.py --plan-check`，计划探针完成短程冒烟（校准模式，输出隔离 `preflight/` 不产证据）并过 `plan_freeze.py freeze`；全链开始后探针源码变更、计划外重跑/补跑/补录、planned 条目超出冻结容器、被引产物落在允许运行目录外均违规；`guard_preflight.py --phase start|deliver` 接 `deliver_mobile.py --preflight-manifest` fail-closed（旧批豁免走 `--guard-exemption` 理由入仲裁）。零重跑=预检/校准与预登记计划内重复不算，其余全链后重跑/补跑计违规。**v2.15**：`plan_freeze freeze` 前置校验 `preflight/components.json`＋`preflight/calibrate-paths.json`（6 类全过/elapsed≤1500s/required 探针全覆盖/路径已执行且 ok+sample）并把两文件 sha 写入 manifest `calibration`，`guard_preflight --phase start|deliver` 复核（违规码 `calibration-missing/calibration-hash-mismatch/calibration-failed`）；链上快停——连续机械失败点击≥3 / 探针显式 `await_state` 预期状态 20s 未达成 / 超单探针预算（声明 `budget_sec`，未声明 max(校准耗时×2,600s)）/ 心跳停顿 → 探针写 `ABORT.json` 并以退出码 42 立即退出，runner（`run-chain`/`run-full`）立即停链不再跑后续、写 `CHAIN-ABORT.json`＋桌面通知，`progress_view` 出 `faststop` 红条告警；只判机械异常（业务断言 false/模型无响应不算）；链中探针坏仍整链作废隔离重开、不做单项补跑。细则 [channel-preflight](references/channel-preflight.md)。

## 门闸 3 · 归因顺序与仲裁
- R-3-01 顺序：任务→素材→环境→Checker→输出完整性→标注合规→模型；检查器口径/查询-语料/系统弹窗等→仲裁提请不自行裁决、不改官方检查器与冻结量表；参考解默认没有（自带仅验题/校准）。
- R-3-02 根因映射：同根因多项记 root_cause_id 只计一次，其余 affected_by 仍列证据注归属；映射表进报告固定节。contract §10。

## 门闸 4 · 交付契约
- R-4-01 档数随冻结 rubric（档位语义以冻结 anchors 为准，不全局固定"2=有缺陷"）；总分=Σ(档/档满) 等权；就近判档注差异；待定仅四因。
- R-4-02 主指标=档位分布+缺陷画像+分歧清单；等权仅辅助+「仅本批内可比禁止跨批排名」；报告固定节清单 contract §11。
- R-4-03 硬门槛打断：hard-gate 项任一模型 0/1→立即停止判档交付通知用户不出报告；2 继续显著标注；证据门 halt_required+exit2=停止点。
- R-4-04 复现抽检：≤2 档与模型差1档项抽样重跑核同档；不一致→待定；比例写进报告。
- R-4-05 ≤2 每项每模型强制证据（截图原图优先/绝对路径/题目录内；无截图 dump/日志指针+说明）；0/1 有截图须内嵌原图，合法无截图（代码级或声明 textual）以原始 dump/日志指针+说明替代，不降证据要求。
- R-4-06 人话理由四句≤40字/句、≤160字、末「复核见 R<n>」；只人眼可见量禁内部标识（代码级豁免）。**人话=自然完整句（主谓+连接词、可读作口头解释），禁电报式名词堆砌**；recipe 与好坏样例见 contract §5（语义由终审核对）。
- R-4-07 多产物一份报告按模型名分列（不用 A/B）；内容全（逐项表/≤2证据/真缺陷/仲裁/未证/坑自纠/评语≥3条100–200字提及模型名/质检提请/分布画像分歧根因）。
- R-4-08 终审 brief：材料含门脚本+契约+回归+变异；审查清单由 promise-ledger 生成；审查者独立重跑不得信 passed 声明；回归含违反新规则必报错反例。
- R-4-09 门修复上限：同门连3次修未过→升级口径提请停止改门。
- R-4-10 正式交付走统一入口 `deliver_mobile.py`（内部串联证据门+交付门+守卫+装订器，fail-closed；缺 guard 输入即失败，豁免须显式原因入仲裁）。旧双门 CLI 仅供单测，不能替代统一入口。硬门槛 halt exit2 透传。
- R-4-11 负范围声明：交付门不查截图内容/评分正确性；证据门不查截图语义/判档正确性/跨模型溯源；超范围不得背书。
- R-4-12 返回骨架：总览表→真缺陷根因→≤2构成(边界封顶明写非模型缺陷)→质量保障→交付物链接→待拍板；修复类=原因→修复→验证→试点击→注意。
- R-4-13 链接可点性：web 渲染器拼 fs 路径必败→本地证据服务 URL/原生预览；反引号指针留供门校验；录屏给下载通道。
- R-4-14 录屏覆盖被证行为：起点在被证行为之前；窗口终点计 --time-limit 自动停 min(stop,start+limit)；链接指向含断言内容的产物（summary 有文件名≠录屏有过程）。contract §13.5 + recording_coverage.py。
- R-4-15 机械守卫+装订器：guard_channel 五查 / guard_identity --platform android|harmonyos --pkg / bind_report --rubric（报告列装订+多模型覆盖清单）；由 deliver_mobile 统一执行，交付前不得跳过；回放 test_replay_v29。
- R-4-16 报告证据格式（recipe，细则 contract §13.4）：逐项表末列「预览」贴该条证据的可点链接（服务 URL 或原生预览，可按证据混用；title=为什么贴｜怎么看）；证据节图/指针=`[预览](链接) \`fs绝对路径\``；0/1 有截图内嵌原图、合法无截图用文本替代。每图必注为什么贴+怎么看（人话禁内部标识）。代码级例外仅由冻结 rubric 判定；其他无截图走声明 textual+dump/日志。禁 fs 嵌 markdown 图、禁 base64 自包含。caption/说明禁竖线｜。代码级证据图须可读或放原文代码块。bind_report 执法 + test_bind_report/test_bind_contract 反例。
- R-4-18 逐证据可见图注：报告证据列与证据节**每个**证据（截屏/关键帧/录屏/TXT/日志/fs 指针）须带可见特异注（hover/record 不算）；图/TXT＝为什么贴＋怎么看＋结论，录屏＝结论一句；一证据一行/编号紧跟链接；缺注/仅指针/跨证据同注/模板注＝FAIL（bind_report 执法）。最小落地已进技能；版本 bump 与补充二合并排队。
- R-4-17 理由须具体（所有档）：写明该档判定的具体观察证据（计数/行为/序列/哈希/缺陷现象/缺控件名）；3 档另须写相对 2 档的额外锚点子句＋观察。机械门只校验结构/证据/记录-报告一致性；「空话黑名单」仅作 advisory lint，不作硬门（换同义句即绕过，不能证明语义）。证据份数按锚点复杂度（量词/对照）要求，不设全局两图下限。

## 执行流程
冻结输入和量表＋启动进度视件（progress_view.py --workspace <eval-runs> > ${TMPDIR:-/tmp}/progress-view.log 2>&1 & 后台起并打开打印的 URL；只读、自动刷新、脚本链崩有红条） → 门1环境校验 → 官方原样全量 → **手操探索与复用检查 → 逐项选方式 → 受监管通道预检（优先采纳已有实测）（官方重编件，落 channel-contract.json/passed）→ 组件自检（6 类固定词表，components.json）→ 仅脚本部分最小路径干跑（`--calibrate`，真实测量函数 rounds=1，REQUIRED_PATHS⊆executed_paths，≤25 分钟到点硬停，calibrate-paths.json，输出隔离 preflight/ 不产证据）→ 清单冻结+格式预演（plan_freeze freeze，校验 calibration 两产物；records/报告骨架 --plan-check）→ 机械门全绿即开全链（guard_preflight --phase start；一次成型，按计划登记手操、脚本用 run-chain 遇快停/非零立即停链，全链后不改探针不补跑）** → 核对已采证据及引用、区分业务失败和测量失败 → 记录缺口与待裁决事项，禁止计划外补跑 → 判档(门1–3) → 硬门槛0/1停止点 → 复现抽检（计划内重复，冻结规则+目录容器） → 报告人话层+固定节 → deliver_mobile 统一交付（证据+交付+守卫+装订+guard_preflight，fail-closed） → 沉淀经验与待验证项。

## 鲁棒性元规则（堵宽不堵窄）
新失败先归类现有门闸+实例进 pitfalls；仅现有门闸覆盖不了的新失败类才加门。SKILL 保持类级不堆具体规则。**同类失败第2次复发必须结构性修复**（补丁带 assert+回归+变异+第二只眼），不接受「再加一条检查」。

## Rationalization 表
| 念头 | 现实 |
|---|---|
| checker FAIL 就是模型缺陷 | R-1-02/R-3-01：分支/前置/环境/口径先核 |
| 点了没反应=控件死 | R-2-11：全图指认遮挡→补测→归因 |
| 0 结果=功能坏 | R-1-03：查询-语料包含性/契约分支？补阳性对照 |
| 未取证就降档省事 | R-2-05/R-2-10：冻结前只补实际缺口，缺证不得扣分 |
| 用户说错了/我没错 | R-2-12：一等反证先自审 reconcile |
| PASS=全证 | R-2-01：覆盖矩阵 |
| 总分一样=能力一样 | R-4-02：分布/画像/分歧；百分比仅本批内可比 |
| 硬门槛差一点先出报告 | R-4-03：0/1 直接打断 |
| 加条具体规则堵坑 | 元规则：归类门闸+实例进 references |
| app 说已保留就是保留了 | R-1-07：自述≠证据；业务值比对+分支分离 |
| 重跑覆盖 summary 但文件还在门能过 | R-2-08：引用内容审计 |
| 链接写上了就能点开 | R-4-13：服务 URL/原生预览 |
| 快照有值=活体状态 | R-1-05：save-only 是上次保存态 |
| 日志有事件=本会话发生 | R-1-05：环缓冲含旧会话；会话级计数 |
| 录屏有画面=覆盖被证行为 | R-4-14：起点在行为后=缺过程；limit 自动停后行为不在录屏内 |
| 标志=false+源码时序=动画继续 | R-1-07：推断≠观察；对照连拍/录屏直接看帧间动静 |
| 边跑边改探针，有回归测试兜底 | R-1-08：预检/干跑/冻结后才放全链；全链后改探针=重跑事故 |
| 冒烟通过=测量路径被验过 | R-1-08 v2.15：冒烟须真实测量函数打点 required⊆executed；只验选择器存在=无效 |
| 链上在滚就是在干活 | R-2-14 v2.15：快停（失败点击≥3/预期状态 20s 未变/超预算）写 ABORT+42 停链，progress_view faststop 告警 |
| 补跑一项不影响结论 | R-2-14：零重跑目标；全链后计划外补跑/补录=门违规 |

## 参考与工具
- 实例：[pitfalls](references/mobile-pitfalls.md)；契约全文：[contract](references/evidence-contract.md)；溯源：[rule-trace](references/rule-trace.md)；叙事：[CHANGELOG](CHANGELOG.md)
- 承诺台账：`references/promise-ledger.json`；Android 适配：[android-adapter](references/android-adapter.md)；开工预检/零重跑：[channel-preflight](references/channel-preflight.md)
- 门脚本：check_delivery_mobile / check_evidence_mobile / evidence_terms；守卫：guard_channel / guard_identity / guard_preflight / bind_report / recording_coverage；预检冻结：channel_preflight / plan_freeze；格式预演：--plan-check
- 进度视件：progress_view.py（只读动态单页，兼证据静态服务 Range；用法/数据契约/alerts 见 [progress-view](references/progress-view.md)）
- 回归/变异/冒烟/回放/同步：test_check_evidence / test_check_delivery / mutation_check / test_hdc_scripts / test_replay_v29 / test_gate_list_sync
- PC/Web 对照 evaluate-ab-schemes；方法论 coding-evaluation-handbook；rubric 消费 rubric-qc-repair
