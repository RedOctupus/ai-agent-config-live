"""Third-tier review of 0–3 rubrics. Plan and validate attempts, never assign a score."""
from collections import Counter
import hashlib
from itertools import islice
import json
from pathlib import Path
import re
import unicodedata

import review_rounds as rounds_check
from classify_deductive import top_three
from rubric_ids import hard, index_rubrics

# Labels are composable. Only explicit rubric constraints can set a numeric minimum.
STRATEGIES = {
    "增强": ("定位二档之外的入口、控件、内容或反馈，对照触发前后和实际效果。",
             "沿用二档终态，只补新增动作。源码搜到入口仍需核实可见、可用。"),
    "重复": ("保留每轮起点、动作生效、结果和不变量。按原文计轮，不把多个对象算成多轮。",
             "同条件二档实测可作首轮。批量复用动作，逐轮核对，出现有效反例就停该项。"),
    "边界": ("把正常样本换成临界值、非法输入或失败条件，再回到合法样本。查残留和多写。",
             "只改一个变量，复用正常对照。先验证样本确实触发了目标分支。"),
    "组合": ("给对象或状态设置不同标记，按要求交叉切换，核对选中项、未选项和返回来源。",
             "一段操作可支持多项，分别标出定位。量表写明每个或各自时不能抽样替代。"),
    "恢复": ("操作前保存唯一标记与状态快照，确认退出、重进或重启真正发生，再比对还原值。",
             "一次获授权的重启合并检查多个状态，区别页面返回、应用冷启和设备重启。"),
    "时序": ("先录事件或视频，再触发并发、短窗口或迟到响应。按同一时间基准对照动作与实际结果。",
             "只把短窗口交给局部脚本。复用同一时间线的不同片段，延迟配置不能证明实际顺序。"),
    "环境": ("核实系统能力或配置确已改变，再检查界面、真实朗读、通知或网络行为，最后还原。",
             "按相同环境合并取证，先做能力探测。缺权限时保留系统反馈，不擅自扩权。"),
    "复现": ("按原锚点准备独立输入或干净环境，对照版本、操作日志、产物摘要和运行身份。",
             "复用首份清单或日志。复现放在工作区隔离执行，不为加分清除设备数据。"),
}
RULES = {
    "复现": r"干净|重新构建|重新放置|复现构建|构建缓存|全新环境|独立构建",
    "时序": r"竞态|并行|并发|乱序|迟到|延迟|先发后到|逐帧|短暂|连点|快速连续|实时|时间线|窗口内|同时(?!满足)|毫秒|\d+\s*ms",
    "恢复": r"重启|重进|冷启动|恢复快照|进程.{0,6}回收|持久化|后台切换|重新打开|重新进入",
    "环境": r"无外网|断网|飞行模式|权限|有声|无声|读屏|朗读|播报|大字体|字号|字体|横竖屏|横屏|旋转|屏幕|键盘|系统设置|深浅主题",
    "边界": r"超[过限]|上限|下限|临界|边界|无效|非法|异常|失败|错误|特殊字符|空格|保留字符|无可用|最[长短大小]|恢复正常",
    "组合": r"交叉|互不|组合|状态.{0,6}切换|切换|每个|每组|逐一|各自|不同|跨[书页端]|两本|两个|两行|多种|三种|同一.{0,12}不同",
    "重复": r"重复|反复|连续|多[轮次遍]|来回|往返|(?:[2-9]\d*|[二两三四五六七八九十]|\d{2,})\s*[次轮遍]",
    "增强": r"新增|额外提供|还支持|还可|可见|显示|展示|提示|选中态|文案|视觉|新入口|另有|额外.{0,6}功能",
}
DIGITS = {s: i for i, s in enumerate("零一二三四五六七八九")}
DIGITS["两"] = 2
NUMBER = r"(\d+|[一二两三四五六七八九十]{1,3})"
MULTIPLE = r"(?<![第\d])(?:[2-9]|[1-9]\d+|[二两三四五六七八九十][一二三四五六七八九十]*)"
PER_RUN = re.compile(
    r"逐[次轮遍帧]|每(?:一)?[轮次遍步].{0,14}(?:实测|留存|记录|视频|截图|录屏|日志|对照|快照|证据|UI 树)|"
    r"(?:附|提供|给出|实测|跑满|执行满|记录).{0,12}" + MULTIPLE + r"\s*[轮次遍]|"
    + MULTIPLE + r"\s*[轮次遍].{0,8}(?:实测|独立日志|记录|截图|录屏|对照|原件|证据)|"
    r"禁止(?:推测|推断|演绎)|必须实测|全程录像|每轮均需|每次均需")
LIVE = re.compile(r"重启|杀进程|渲染|动画|帧率|延[时迟]|焦点|朗读|播报|权限|通知|掉帧|"
                  r"竞态|先后顺序|时序|耗时|并发|并行|乱序|毫秒|横竖屏|崩溃|闪烁|遮挡|卡顿|换行|点击区|拖动|流畅度|布局")


def may_infer(spec, tags):
    """Eligibility to argue about repetition, never proof that code is deterministic."""
    anchor = spec["anchors"]["3"]
    evidence = spec.get("evidence", [])
    text = anchor + " " + (" ".join(map(str,evidence)) if isinstance(evidence,list) else str(evidence))
    return ("重复" in tags and not hard(spec) and not spec.get("hard_gate")
            and not {"复现","环境","时序","恢复"}.intersection(tags)
            and not PER_RUN.search(text) and not LIVE.search(anchor))


def number(value):
    if value.isdigit():
        return int(value)
    if "十" in value:
        a, _, b = value.partition("十")
        return DIGITS.get(a, 1) * 10 + DIGITS.get(b, 0)
    return DIGITS.get(value, 1)


def minimum(anchor):
    # A round may contain several taps. An ordinal, object count or sample size
    # is not itself a required number of repeated runs.
    for unit in ("轮|遍", "次"):
        matches = re.findall(r"(?<![第\d])" + NUMBER + r"\s*(?:" + unit + ")", anchor)
        if matches:
            return max([1] + [number(n) for n in matches])
    return 1


# Release copies of vetted profiles. Lookup by frozen rubric, never by product name.
PROFILES = {
    "25f24cf2e798955b02e61ab82550ab77abaf22f21e69b626ab19f76a26c786aa":
        ("kiwix","c3945c30305a2babe0ff22c09a19728e0bedd9924ba65160043a408a54f41db1"),
    "b9a997b5775f20677fd3e60a1594f8674be861f48702ce079aba580ff880bce6":
        ("offline-navigation-rubric","51f8cedf8ae0f694bcc5590c21eb86a2b1a428cb7cbec74a3ede09d81f3968c9"),
}


def fingerprint(plan):
    data = json.dumps(plan,sort_keys=True,separators=(",",":"),ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def hints(plan, timed=()):
    groups = {}
    for rid,p in plan.items():
        if rid not in timed:
            mode = "核实可否推断" if p["infer"] else "实测"
            groups.setdefault("若补三档·"+mode,[]).append(rid)
    return groups


def load_plan(specs, path=None, digest=None):
    side = {}
    if path and not digest:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    companion = Path(path).with_suffix(".tier3.json") if path else None
    known = PROFILES.get(digest)
    source = dict(source="量表锚点和内置规则")
    if companion and companion.is_symlink():
        raise ValueError("三档策略文件不能是符号链接")
    if companion and companion.is_file():
        source.update(source="同名策略",file=companion.name)
    elif known:
        companion = Path(__file__).resolve().parent/"profiles"/(known[0]+".tier3.json")
        source.update(source="技能内置配套策略",file=companion.name,
                      warning="缺少同名策略，已按冻结量表摘要恢复经核对的配套策略。")
    elif companion and companion.exists():
        raise ValueError("三档策略路径异常")
    else:
        companion = None
    if companion:
        if companion.is_symlink() or not companion.is_file():
            raise ValueError("缺少已知配套策略，请恢复 " + str(companion))
        raw = companion.read_bytes()
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("rubric_sha256") != digest:
            raise ValueError("三档策略与本次量表摘要不符，请核对 " + str(companion))
        side = doc.get("items")
        if not isinstance(side, dict) or set(side) != {rid for rid, sp in specs.items() if top_three(sp)}:
            raise ValueError("三档策略与量表题号不对应")
        source["sha256"] = hashlib.sha256(raw).hexdigest()
        if known and source["sha256"] != known[1]:
            raise ValueError("配套策略与已核定版本摘要不符，请核实版本后重试 " + str(companion))
    plan = {}
    for rid, spec in specs.items():
        if not top_three(spec):
            continue
        anchor = spec["anchors"]["3"]
        if not isinstance(anchor, str) or not anchor.strip():
            raise ValueError(rid + " 三档锚点缺失")
        meta = side.get(rid, spec.get("tier3_strategy", {}))
        if not isinstance(meta, dict):
            raise ValueError(rid + " 三档策略格式错误")
        auto = [tag for tag, pattern in RULES.items() if re.search(pattern, anchor, re.I)]
        tags = meta.get("types", auto or ["增强"])
        rounds = meta.get("rounds", 1)
        targets = meta.get("targets", [])
        method = meta.get("method", "")
        if (not isinstance(tags, list) or not tags or not all(isinstance(t,str) and t in STRATEGIES for t in tags)
                or not isinstance(targets, list) or not all(isinstance(t,str) and t.strip() for t in targets)
                or len(targets) != len(set(targets)) or not isinstance(method, str)
                or type(rounds) is not int or rounds < 1):
            raise ValueError(rid + " 三档策略、轮次或对象无效")
        race = bool(re.search(r"旧(?:请求|查询|响应|结果).{0,20}(?:延迟|迟到|晚于|后到|乱序)", anchor))
        plan[rid] = dict(types=list(dict.fromkeys(tags)), rounds=max(rounds, minimum(anchor)),
                         targets=targets, method=method, race=race, infer=may_infer(spec,tags))
        if "min_targets" in meta:
            n = meta["min_targets"]
            if type(n) is not int or not 1<=n<=len(targets):
                raise ValueError(rid+" 最少不同对象数无效")
            plan[rid]["min_targets"] = n
    source["plan_sha256"] = fingerprint(plan)
    source.setdefault("sha256",source["plan_sha256"])
    return plan,source


def make_plan(specs, path=None, digest=None):
    return load_plan(specs,path,digest)[0]


def plan_text(specs, plan, sha, policy=None):
    def escape(s):
        return " ".join(s.split()).replace("|", "／")
    lines = ["# 三档复查操作表", "",
             "先验证二档前提，复用同轮原件。按下表逐项核新增条件，实际锚点优先。"
             "数字表示声明完整实测时至少需要的有效对照次数。未写数字时看完整动作序列，不能省去组合条件。", "",
             "## 先找反例，再补完整对照", "",
             "优先试最能区分二档和三档的条件。实际反例足以否定三档时就停该项。"
             "若一次动作能核对多个条目，共用原件并逐题定位，失败的脚本不算产品反例。", "",
             "| 类型 | 最短验证路径 | 如何节省操作 |", "|---|---|---|"]
    if policy:
        provenance = ["策略来源　" + policy["source"] + " " + policy.get("file",""),
                      "策略 SHA-256　" + policy["sha256"],"生效计划 SHA-256　" + policy["plan_sha256"]]
        if policy.get("warning"):
            provenance.append("注意　" + policy["warning"])
        lines[2:2] = [entry for value in provenance for entry in (value.strip(),"")]
    for tag, (method, reuse) in STRATEGIES.items():
        lines.append(f"| {tag} | {method} | {reuse} |")
    candidates = [rid for rid,p in plan.items() if p.get("infer")]
    lines += ["", "## 哪些重复可以抽测", "",
              ("可先查源码的题目有 " + "、".join(candidates) + "。" if candidates else "这份量表没有筛出可用抽测替代重复的题目。"),
              "只有量表没要求逐轮实测，且同一确定性规则覆盖剩余重复时，才能用本包源码证明加少量实测。"
              "要真实测到不同输入、失败分支或对象。没有完整因果链就继续实测。报告中单列推断和反证动作。", "",
              "## 逐题复查", "", "| 项目 | 策略 | 对象与轮次 | 取证动作 | 三档原文 |", "|---|---|---|---|"]
    for rid, p in plan.items():
        targets = "、".join(p["targets"])
        qty = (targets + " 各 " if targets else "") + (str(p["rounds"]) if targets or p["rounds"] > 1 else "按原文")
        if p.get("min_targets"):
            qty = f"{targets} 中至少 {p['min_targets']} 类，各 {p['rounds']} 轮"
        method = p["method"] or STRATEGIES[p["types"][0]][0]
        if p.get("infer"):
            method += " 可评估确定性重复部分能否推断。"
        lines.append(f"| {rid} | {'、'.join(p['types'])} | {escape(qty)} | {escape(method)} | "
                     f"{escape(specs[rid]['anchors']['3'])} |")
    lines += ["", "## 提前交稿前", "", instructions(), "",
              "已经挂在本项的同轮原件可以直接引用。以下示例只展示格式，按实测替换题号、定位和结果。",
              "", "```json",
              '{"R8":{"tier3":{"outcome":"反例","action":"切换后返回","checks":[{"file":"evidence/clip.mp4","at":"4–8 秒","result":"返回后仍在当前页"}]}}}',
              "```", "", "通过要有完整对照，反例对应二档，前提失败对应零或一档，受阻要有实际反馈。"
              "推断还要挂源码，在 proof 填 file、lines 起止行和 rule 确定性依据，分写 observed、inferred 和 review。"
              "单独编辑 review 或仅改分不能通过。到点交未完稿，禁止自行延时。",
              "", "原量表 SHA-256　`" + sha + "`"]
    return "\n".join(lines) + "\n"


OUTCOMES = ("通过", "反例", "前提失败", "受阻", "推断", "进行中")
SYSTEM = {"com.ohos.sceneboard", "com.ohos.systemui", "com.android.launcher",
          "com.android.launcher3", "com.android.systemui", "com.huawei.android.launcher"}
EMPTY = re.compile(r"^(?:待测|未测|没测|未执行|没时间|来不及|未尝试|待补|略|无|同上|空跑|跳过|todo|n/?a|ok|pass|fail|true|false|[-—.]+)[。！! ]*$",re.I)


def require(condition, message):
    if not condition:
        raise ValueError("三档复查 · " + message)


def detail(value):
    return isinstance(value,str) and value.strip() and not EMPTY.fullmatch(value.strip())


# Reject explicit non-attempts without guessing whether a genuine runtime obstacle is valid.
NOT_TRIED = re.compile(
    r"^(?:本轮|本次|当前|该项|此项)?(?:待测|待补|跳过|尚未尝试|时间不足|时间不够|没(?:有)?时间|来不及|赶不上截止|超出时限|(?:工具|脚本|命令)?空跑|"
    r"未(?:实际)?(?:发出|发送|触发)(?:动作|请求|操作)?|(?:尚未|暂未|还未|未|没有|没)(?:实际)?(?:尝试|实测|执行|操作|测试|测)|"
    r"仅(?:有)?(?:桌面|计划)|没有尝试|no\s*time|not\s*(?:tested|attempted|run))"
    r"(?:[\W_]|未触发|未执行|$)",re.I)


def attempted(value):
    if not detail(value):
        return False
    s = re.sub(r"^[\W_]+","",unicodedata.normalize("NFKC",value))
    return not NOT_TRIED.search(s) and not NOT_TRIED.search(re.sub(r"\s+","",s))


def desktop_only(path):
    """Reject recognisable launcher-only UI dumps, not mixed application/system trees."""
    from review_origin import packages
    names = packages(path)
    return bool(names and names <= SYSTEM)


def deduction(source, plan, row, claim):
    require(plan.get("infer"), "该项不能用推断替代实测。逐轮要求、时序、设备、恢复、渲染及硬门槛须直接核实")
    require(row.get("tier")==3 and detail(row.get("observed")) and detail(row.get("inferred")),
            "推断须分写抽测观察 observed 和未实测部分的 inferred")
    require(isinstance(claim,dict), "推断须提供 proof 源码定位及确定性依据")
    sources = [k for k in row["hashes"] if k.startswith("source/")]
    name = claim.get("file",sources[0] if len(sources)==1 else None)
    require(isinstance(name,str) and name in sources and source, "proof.file 须为本项挂载的本包源码")
    span = claim.get("lines")
    require(isinstance(span,list) and len(span)==2 and all(type(n) is int for n in span)
            and 0 < span[0] <= span[1], "proof.lines 须给出正整数起止行")
    require(detail(claim.get("rule")) and detail(row.get("review")), "须写确定性规则 proof.rule 和反证方法 review")
    return dict(file=name, lines=span, rule=claim["rule"])


def validate_claim(row, record, plan=None):
    """Keep the read-only status consistent with finish without opening evidence files."""
    require(isinstance(record,dict), "tier3 须记录 outcome、action 和 checks")
    outcome = record.get("outcome")
    require(outcome in OUTCOMES, "outcome 只能为 " + "、".join(OUTCOMES))
    require(detail(record.get("action")), "action 要写实际尝试的动作")
    tier = row.get("tier")
    if outcome in ("通过","反例","前提失败"):
        require({"通过":tier == 3, "反例":tier == 2, "前提失败":tier in (0,1)}[outcome],
                "结论与档位不符。通过对应 3，反例对应 2，二档前提失败对应 0 或 1")
        require(detail(row.get("observed")), "须在 observed 中写实测结果，纯推测不能证明尝试成功或失败")
    if outcome == "通过":
        require(not row.get("inferred"), "仍有推测时不能登记完整通过，请区分实测、推断和待补项")
    if outcome == "受阻":
        require(detail(record.get("reason")) and detail(record.get("next")), "受阻须有客观原因 reason 和解除后最短复核动作 next")
        require(tier != 3, "受阻不能证明三档。三档须有完整实测或符合条件的抽测与推断")
    if outcome == "推断":
        require(record.get("proof") and detail(row.get("inferred")), "推断缺少证明或推断范围")
    require(isinstance(record.get("checks"),list) and record["checks"], "checks 至少附一次真实操作及定位")
    if plan is not None:
        require(attempted(record["action"]),"须写已生效的实际尝试，不能用空跑或时间不足交稿")
        if outcome=="受阻":
            require(attempted(record["reason"]),"时间不足、命令未发出或工具空跑不属于客观受阻")
        for trial in record["checks"]:
            require(isinstance(trial,dict) and attempted(trial.get("result")),
                    "未执行、空跑或仅有计划不算实际尝试。请补本轮客观反馈")
        rounds_check.count(plan,outcome,record["checks"])
    return outcome


def validate(root, plan, row, record, aliases=None, identity_files=(), source=None, *, strict=True):
    """Validate a claim against the current row. Capture and verify use identical rules."""
    outcome = validate_claim(row,record,plan if strict else None)
    result = dict(outcome=outcome, action=record["action"], checks=[])
    if outcome == "推断":
        proof = result["proof"] = deduction(source,plan,row,record.get("proof"))
        start, end = proof["lines"]
        src = Path(source)/proof["file"][len("source/"):]
        require(src.suffix.lower() not in {".md",".txt",".json",".xml",".log",".png",".mp4"},
                "推断定位须为实际执行代码")
        with src.open(encoding="utf-8") as f:
            lines = list(islice(f,start-1,end))
        require(len(lines)==end-start+1 and any(s.strip() for s in lines), "证明行号越界或没有代码")
    if outcome == "受阻":
        result.update(reason=record["reason"], next=record["next"])
    checks = record["checks"]
    files = row.get("hashes", {})
    blocked = set(identity_files.values()) if strict and isinstance(identity_files,dict) else set()
    raw = [k for k in files if k.startswith("evidence/") and k not in identity_files and files[k] not in blocked]
    # Resolve the cited material before classifying it. Removing a receipt here
    # could silently reassign a new check to the retained evidence of a prior grade.
    seen, counts, stills = set(), Counter(), set()
    for trial in checks:
        require(isinstance(trial,dict) and detail(trial.get("at")) and detail(trial.get("result")),
                "每次须有原件位置 at 和实际结果 result")
        name = trial.get("file",raw[0] if len(raw)==1 else None)
        require(isinstance(name,str), "多份原件要用 file 指定对应证据")
        name = (aliases or {}).get(name,name)
        require(name in raw, "须引用本项挂载的本轮运行证据，不能只用源码、安装身份或补测建议")
        if strict and outcome!="受阻":
            from review_origin import capture_receipt
            require(not capture_receipt(root,row,name),"采集回执仅可定位受阻，业务结论须指向实际动作和结果")
        path = root/name
        ext = path.suffix.lower()
        require(ext not in {".py",".ets",".ts",".js",".kt",".java",".sh",".swift",".cpp",".c",".bat",".hap",".apk"},
                "脚本或安装件不能代替运行结果")
        require(not desktop_only(path), "仅系统桌面或系统栏，先确认前台与目标动作")
        at, actual = trial["at"].strip(), trial["result"].strip()
        require(not re.search(r"^(?:计划|准备|建议|打算|有空再|尚未尝试|未实际执行|未发出动作|仅有桌面|仅桌面)", actual),
                "计划、空跑或仅捕获桌面不算实际结果")
        # One clip or append-only log may support several runs, one still frame cannot.
        locator = re.sub(r"\s+","",at).lower()
        if ext in {".png",".jpg",".jpeg",".webp",".bmp",".xml",".uitree"}:
            locator = ""
        elif ext == ".json":
            with path.open("rb") as f:
                head = f.read(8192)
            if b'"attributes"' in head and b'"children"' in head:
                locator = ""
        if not locator:
            stills.add(name)
        if not strict:
            key = (files[name],locator)
            require(key not in seen, "相同内容和位置不能重复计轮")
            seen.add(key)
        check = dict(file=name,at=at,result=actual)
        if strict and "round" in trial:
            require(type(trial["round"]) is int and trial["round"]>0,"round 须为正整数")
            check["round"] = trial["round"]
        target = trial.get("target","")
        require(isinstance(target,str), "target 应为对象名称")
        if plan["targets"] and outcome in ("通过","反例","推断"):
            require(target in plan["targets"], "target 需指定 " + "、".join(plan["targets"]))
        if target:
            check["target"] = target
        counts[target] += 1
        if outcome in ("通过","反例") and ("时序" in plan["types"] or plan["race"]):
            # Common-clock event indexes are also valid when timestamps have low precision.
            order = trial.get("order")
            size = 4 if plan["race"] else 2
            require(isinstance(order,list) and (len(order)==4 if plan["race"] else len(order)>=size)
                    and all(type(v) in (int,float) and 0 <= v < float("inf") for v in order)
                    and all(a < b for a,b in zip(order,order[1:])),
                    "order 须按旧发、新发、新回、旧回提供 4 个递增时点或事件序号" if plan["race"]
                    else "order 须给出触发与实际生效的递增时点或事件序号")
            check["order"] = order
        result["checks"].append(check)
    if strict:
        rounds_check.validate(root,plan,outcome,result["checks"],files,stills)
    elif outcome in ("通过","推断"):
        minimum_count = plan["rounds"] if outcome=="通过" else 1
        for target in plan["targets"] or [""]:
            n = counts[target] if target else len(checks)
            require(n >= minimum_count, f"{target}有效轮次不足 {n}/{minimum_count}。可先记进行中，确认反例无需凑轮")
    return result


def summary(state):
    """Only validated records stored with an item count. A scope or a revision does not."""
    plan = state.get("tier3_plan", {})
    missing, results, review_order = [], {}, []
    for rid in plan:
        row = state["items"].get(rid,{})
        if row.get("facts"):
            outcome=row["assessment"]
            if outcome=="待补":
                missing.append(rid)
            else:
                results.setdefault(outcome,[]).append(rid)
            continue
        try:
            rule = plan[rid] if state.get("audit_version") else None
            outcome = validate_claim(row,row["tier3"],rule) if row.get("tier3") else None
            if rule and outcome and rounds_check.repeated_order(row["tier3"]):
                review_order.append(rid)
        except ValueError:
            outcome = None
        if outcome not in OUTCOMES[:-1]:
            missing.append(rid)
        else:
            results.setdefault(outcome,[]).append(rid)
    return dict(total=len(plan), done=len(plan)-len(missing), pending=missing, results=results,
                complete=not missing, **({"review_order":review_order} if review_order else {}))


def status_text(state, audit):
    pending = audit["pending"]
    if state.get("user_stop"):
        label = "用户叫停，交当版"
    elif state.get("expired"):
        label = "到点交稿"
    elif pending:
        label = "暂不能提前交稿"
    else:
        label = "逐项记录齐备，仍须核实原件"
    counters = "，".join(f"{status} {len(ids)}" for status,ids in audit["results"].items())
    return (f"三档复查 {audit['done']}/{audit['total']} · {label}" +
            ("。" + counters if counters else "") +
            ("。未完成 " + "、".join(pending) if pending else "") +
            ("。跨轮事件序号相同，核对独立动作 " + "、".join(audit["review_order"]) if audit.get("review_order") else ""))


def instructions():
    return ("沿用已有原件可只 put 该项 tier3。填写 outcome（通过、反例、前提失败、受阻、推断或进行中）、"
            "action 和 checks 数组。每次给出本项原件 file、位置 at、实际结果 result。"
            "多轮通过按独立动作写正整数 round，同轮多证用同一编号。共用日志用 L1-L3 等真实行号，"
            "视频用 1–3 秒或 00:01 --> 00:03 等起止区间。不同轮或不同失败出口不得重叠，具体经过另写 result。"
            "时序加 order，对象分组加 target，受阻加 reason 和 next。时间不足、未发出请求或空跑不能交作受阻。")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="只读量表，生成三档复查操作表")
    parser.add_argument("--rubric", required=True, type=Path)
    a = parser.parse_args()
    raw = a.rubric.read_bytes()
    specs, _, err = index_rubrics(json.loads(raw))
    if err:
        parser.error(err)
    digest = hashlib.sha256(raw).hexdigest()
    plan, policy = load_plan(specs,a.rubric,digest)
    print(plan_text(specs,plan,digest,policy),end="")
