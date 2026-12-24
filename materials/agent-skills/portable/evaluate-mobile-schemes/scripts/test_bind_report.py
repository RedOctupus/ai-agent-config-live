#!/usr/bin/env python3
"""R-4-16 报告链接格式回归：good=预览/证据节服务URL+反引号fs+0/1服务URL图 必过；
bad=fs 嵌图/无服务URL预览 必报 R-4-16（RED 反例，防漏检复发）。"""
import json, os, subprocess, sys, tempfile
from pathlib import Path
S = Path(__file__).resolve().parent

def run(records, report, rubric, root, ledger=None):
    cmd = [sys.executable, str(S / "bind_report.py"), "--records", str(records),
           "--model", "m", "--report", str(report), "--eval-root", str(root),
           "--rubric", str(rubric)]
    if ledger:
        cmd += ["--ledger", str(ledger)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except Exception:
        return {"passed": False, "errors": [p.stdout.strip() + p.stderr.strip()]}

def main():
    errs = []
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "eval-runs" / "env").mkdir(parents=True); (td / "eval-runs" / "frozen").mkdir()
        png = td / "eval-runs" / "env" / "x.png"; png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        txt = td / "eval-runs" / "env" / "h.txt"; txt.write_text("hash")
        rub = td / "rub.json"; rub.write_text(json.dumps([
            {"rubric-id": 1, "type": "hard-gate", "dimension": "硬门槛"},
            {"rubric-id": 2, "type": "prompt", "dimension": "G1"}]))
        rec = td / "rec" / "m"; rec.mkdir(parents=True)
        (rec / "R1.json").write_text(json.dumps({"claim_id": "R1", "model": "m",
            "verdict": {"tier": 2, "reason_human": "甲。乙。丙。丁。复核见 R1"},
            "artifacts": [{"kind": "txt", "path": str(txt), "step": 1}], "steps": [{"op": "o", "rounds": 1}]}))
        (rec / "R2.json").write_text(json.dumps({"claim_id": "R2", "model": "m",
            "verdict": {"tier": 1, "reason_human": "甲。乙。丙。丁。复核见 R2"},
            "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}],
            "steps": [{"op": "o", "rounds": 1}]}))
        U = "http://127.0.0.1:8799/eval-runs/env/"
        good = td / "good.md"
        good.write_text(
            "## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
            f"| R1 | 硬 | 等权 | 2 | TXT1 核 h.txt 哈希行：为什么贴证交付完整，看哈希逐位相同，结论完整成立。 | 甲。乙。丙。丁。复核见 R1 | [TXT1]({U}h.txt) |\n"
            f"| R2 | G1 | 等权 | 1 | 图1 为什么贴证缺陷现场：看红框处计数偏差，结论缺陷成立。 | 甲。乙。丙。丁。复核见 R2 | [图1]({U}x.png \"为什么｜看：什么\") |\n"
            "## 证据\n### m（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
            f"| R2 | 1 | [预览]({U}x.png) `{png}` | 图1 为什么贴证缺陷现场：看红框处计数偏差，结论缺陷成立。 |\n"
            "## 0/1 档原图\n### m 0/1 档原图\n"
            f"![R2 缺陷现场]({U}x.png)\n")
        bad = td / "bad.md"
        bad.write_text(
            "## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
            f"| R1 | 硬 | 等权 | 2 | e | 甲。乙。丙。丁。复核见 R1 | [TXT]({txt}) |\n"
            f"| R2 | G1 | 等权 | 1 | e | 甲。乙。丙。丁。复核见 R2 | ![图]({png}) [坏]({U}missing.png) |\n"
            "## 证据\n### m（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
            f"| R2 | 1 | ![R2]({png}) | 说明 |\n"
            "## 0/1 档原图\n### m 0/1 档原图\n"
            f"![R2]({png})\n")
        g = run(rec.parent, good, rub, td / "eval-runs")
        if not g["passed"]:
            errs.append(f"good 应过却报: {g['errors'][:3]}")
        b = run(rec.parent, bad, rub, td / "eval-runs")
        if b["passed"] or not any("嵌" in e or "预览" in e for e in b["errors"]) or not any("指向文件不存在" in e for e in b["errors"]):
            errs.append("bad(fs嵌图/无服务URL) 未被链接格式检查抓住（漏检复发）")
        # R-4-17：3档空话理由须红
        (rec / "R3.json").write_text(json.dumps({"claim_id": "R3", "model": "m",
            "verdict": {"tier": 3, "reason_human": "二档功能全部通过。压力轮20轮全过符合锚点。逐轮留证齐全。所以 3 档。复核见 R3"},
            "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}],
            "steps": [{"op": "o", "rounds": 20}]}))
        rub3 = td / "rub3.json"; rub3.write_text(json.dumps([{"rubric-id": 3, "type": "prompt", "dimension": "G"}]))
        rep3 = td / "rep3.md"
        rep3.write_text("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                        f"| R3 | G | 等权 | 3 | e | 二档功能全部通过。压力轮20轮全过符合锚点。逐轮留证齐全。所以 3 档。复核见 R3 | [图1]({U}x.png) |\n")
        b3 = run(rec.parent, rep3, rub3, td / "eval-runs")
        if any("R-4-17" in e for e in b3["errors"]):
            errs.append("措辞黑名单仍在作为硬门（R-4-17 应只作 advisory lint）")
        # R-4-17 扩所有档：2档空话亦须红
        (rec / "R4.json").write_text(json.dumps({"claim_id": "R4", "model": "m",
            "verdict": {"tier": 2, "reason_human": "二档核心功能已证。3档子句未证。证据不足不占该档。所以 2 档。复核见 R4"},
            "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}],
            "steps": [{"op": "o", "rounds": 1}]}))
        rub4 = td / "rub4.json"; rub4.write_text(json.dumps([{"rubric-id": 4, "type": "prompt", "dimension": "G"}]))
        rep4 = td / "rep4.md"
        rep4.write_text("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                        f"| R4 | G | 等权 | 2 | e | 二档核心功能已证。3档子句未证。证据不足不占该档。所以 2 档。复核见 R4 | [图1]({U}x.png) |\n")
        b4 = run(rec.parent, rep4, rub4, td / "eval-runs")
        if any("R-4-17" in e for e in b4["errors"]):
            errs.append("2档措辞黑名单仍在作为硬门（应只作 advisory lint）")
        # v2.11.0 R-2-13 双清单门红绿
        rubL = td / "rubL.json"; rubL.write_text(json.dumps([
            {"rubric-id": 1, "type": "prompt", "dimension": "G", "anchors": {"3": "另连续往返二十轮集合不变"}},
            {"rubric-id": 2, "type": "prompt", "dimension": "G", "anchors": {"3": "另反复切换十轮颜色可辨"}}]))
        (rec / "R1.json").write_text(json.dumps({"claim_id": "R1", "model": "m", "tier3_class": "deductive",
            "deduction": {"code_pointer": "Q.ets:1", "argument": "纯重算"}, "spot_check": {"round": 7, "source": "log", "evidence": "ok"},
            "verdict": {"tier": 3, "reason_human": "甲。乙。丙。丁。复核见 R1"},
            "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}],
            "steps": [{"op": "o", "rounds": 1}]}))
        (rec / "R2.json").write_text(json.dumps({"claim_id": "R2", "model": "m", "tier3_class": "not-deducible-render",
            "verdict": {"tier": 2, "reason_human": "甲。乙。丙。丁。复核见 R2"},
            "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}],
            "steps": [{"op": "o", "rounds": 1}]}))
        led = td / "ledger.json"; led.write_text(json.dumps({
            "1": {"class": "deductive", "reason": "确定函数", "code_pointer": "Q.ets:1", "argument": "纯重算"},
            "2": {"class": "not-deducible-render", "reason": "渲染依赖", "code_pointer": "V.ets:2", "argument": ""}}))
        repL = td / "repL.md"
        head = ("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                f"| R1 | G | 等权 | 3（演绎） | 图1 为什么贴证演绎抽查帧：看抽中轮集合不变，结论演绎成立。 | 甲。乙。丙。丁。复核见 R1 | [图1]({U}x.png) |\n"
                f"| R2 | G | 等权 | 2 | 图1 为什么贴证渲染分支：看两主题对比度，结论须实证。 | 甲。乙。丙。丁。复核见 R2 | [图1]({U}x.png) |\n")
        secs = ("## 演绎型三档清单\n| 项 | 论证 | 抽查 | 补充 |\n| --- | --- | --- | --- |\n| R1 | 纯重算 Q.ets:1 | round7 ok | log |\n"
                "## 不可演绎清单\n| 项 | 标签 | 理由 | 指针 |\n| --- | --- | --- | --- |\n| R2 | 不可演绎-渲染 | 颜色可辨依赖渲染 | V.ets:2 |\n")
        repL.write_text(head + secs)
        gL = run(rec.parent, repL, rubL, td / "eval-runs", ledger=led)
        if not gL["passed"]:
            errs.append(f"ledger-green 应过却报: {gL['errors'][:3]}")
        repL2 = td / "repL2.md"; repL2.write_text(head + secs.split("## 不可演绎清单")[0])
        bL = run(rec.parent, repL2, rubL, td / "eval-runs", ledger=led)
        if bL["passed"] or not any("不可演绎清单" in e for e in bL["errors"]):
            errs.append("缺不可演绎清单专节未被抓（漏检复发）")
        led2 = td / "ledger2.json"; led2.write_text(json.dumps({"1": {"class": "deductive", "reason": "x", "code_pointer": "Q.ets:1", "argument": "y"}}))
        bL2 = run(rec.parent, repL, rubL, td / "eval-runs", ledger=led2)
        if bL2["passed"] or not any("台账漏标" in e for e in bL2["errors"]):
            errs.append("台账漏标重复锚点未被抓（漏检复发）")
        bL3 = run(rec.parent, repL, rubL, td / "eval-runs")
        if bL3["passed"] or not any("台账" in e for e in bL3["errors"]):
            errs.append("有演绎记录却无台账未被抓（漏检复发）")
        rub_more = json.loads(rubL.read_text())
        rub_more[1]["anchors"]["3"] = "切换两轮附截图"
        rubL.write_text(json.dumps(rub_more))
        if not run(rec.parent, repL, rubL, td / "eval-runs", ledger=led2)["passed"]:
            errs.append("新增轮次提示要求实测项补台账")
        rub_more[0]["anchors"]["3"] = "重复筛选"
        rubL.write_text(json.dumps(rub_more))
        led2.write_text("{}")
        if run(rec.parent, repL, rubL, td / "eval-runs", ledger=led2)["passed"]:
            errs.append("实际采用演绎的记录没有核对台账")
    print("BIND-FORMAT", "OK" if not errs else errs)
    return 1 if errs else 0

if __name__ == "__main__":
    sys.exit(main())
