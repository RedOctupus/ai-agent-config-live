#!/usr/bin/env python3
"""check_delivery_mobile 回归（v2.6，C3：交付门此前零覆盖）。反例覆盖：0/1 内嵌/列结构拒绝/禁词/绝对路径/
评语条数与字数/证据节缺行/≤2 无指针/存在性。用法: python3 test_check_delivery.py"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE = HERE / "check_delivery_mobile.py"
IMG = "![x]({root}/a.png)"
HEAD = "| 编号 | 维度 | 权重 | mA | mB | 证据 | mA 理由 | mB 理由 |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
ROW = "| R1 | G | 等权 | 1 | 2 | 截图见现象做了甲看到乙 | 做了甲。看到乙。没丙。所以 1 档。复核见 R1 | 做了甲。看到乙。没丙。所以 2 档。复核见 R1 |\n"
EV = "## 证据\n\n### mA（模型A）\n\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n| R1 | 1 | `{root}/a.png` | 做了甲看到乙 |\n\n### mB（模型B）\n\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n| R1 | 2 | `{root}/a.png` | 做了甲看到乙 |\n"
EMB = "## 0/1 档原图\n\n### mA 0/1 档原图（R1）\n\nR1：\n\n![mA R1]({root}/a.png)\n"
COM = "## 维度评语\n\n1. **功能**：mA 与 mB 都完成了主闭环，取值断言全等命中，迁移保真度高；差异在细节规则与交付一致性，消息语义仍是迁移易错点，须逐条对照锚点复核并补负向与边界探针、未测子项显式封顶注记与复核指针齐备后才能定档交付给负责人拍板。\n2. **状态**：mA 与 mB 的草稿与偏好恢复都扎实，多轮强停等于最后提交；但瞬态表单恢复覆盖面不足，安全确认步骤被迁丢，须补确认分支与取消分支的复核证据、并把瞬态表单恢复纳入多轮强停对照与复核指针齐备后才能定档交付给负责人拍板。\n3. **手势**：mA 与 mB 长按菜单与收藏同步可用，但行级滑动手势退化为无操作或误触，录音链路一方缺失，是复杂交互最重的洞，直接压档并须补手势与录音的定向复测证据、区分可关闭遮罩与设计性遮挡归因后才能定档交付给负责人拍板。\n"


def build(td, row=ROW, ev=EV, emb=EMB, com=COM, head=HEAD):
    root = str(td)
    (td / "a.png").write_bytes(b"x")
    (td / "d.xml").write_bytes(b"<x/>")
    txt = "## 逐项分数与证据\n\n" + head + row + "\n" + ev.format(root=root) + "\n" + emb.format(root=root) + "\n" + com
    (td / "r.md").write_text(txt)
    return txt


def run(td, extra=("--models", "mA,mB")):
    p = subprocess.run([sys.executable, str(GATE), str(td / "r.md"), "--task-root", str(td), *extra],
                       capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"passed": False, "errors": ["CRASH: " + p.stderr[-200:]]}


CASES = []


def case(name, fn, expect_err=(), expect_passed=False, extra=("--models", "mA,mB")):
    CASES.append((name, fn, expect_err, expect_passed, extra))


case("baseline", lambda td: build(td), expect_passed=True)
case("embed-missing", lambda td: build(td, emb=""), expect_err=["0/1 档须"])
case("cols-no-models", lambda td: build(td), expect_err=["列结构不明确"], extra=())
case("jargon-evidence", lambda td: build(td, row=ROW.replace("截图见现象做了甲看到乙", "截图见 btn:send 无回显")), expect_err=["内部术语"])
case("relative-path", lambda td: build(td, ev=EV.replace("{root}/a.png", "a.png")), expect_err=["绝对路径"])
case("missing-file", lambda td: build(td, ev=EV.replace("{root}/a.png", "{root}/nope.png")), expect_err=["不存在"])
case("comments-few", lambda td: build(td, com="## 维度评语\n\n1. **功能**：mA 与 mB 都完成了主闭环，取值断言全等命中，迁移保真度高；差异在细节规则与交付一致性，消息语义仍是迁移易错点，须逐条对照锚点复核并补负向与边界探针、未测子项显式封顶注记与复核指针齐备后才能定档交付给负责人拍板。\n"), expect_err=["评语少于3条"])
case("comment-short", lambda td: build(td, com=COM.replace("1. **功能**：mA 与 mB 都完成了主闭环，取值断言全等命中，迁移保真度高；差异在细节规则与交付一致性，消息语义仍是迁移易错点，须逐条对照锚点复核并补负向与边界探针、未测子项显式封顶注记与复核指针齐备后才能定档交付给负责人拍板。", "1. **功能**：mA 与 mB 都好。")), expect_err=["须100–200字"])
case("evidence-row-missing", lambda td: build(td, ev=EV.replace("| R1 | 1 | `{root}/a.png` | 做了甲看到乙 |\n", "")), expect_err=["证据节缺该行"])
case("le2-no-pointer", lambda td: build(td, ev=EV.replace("| R1 | 1 | `{root}/a.png` | 做了甲看到乙 |", "| R1 | 1 | 无 | 做了甲看到乙 |")), expect_err=["截图或文件指针"])


case("xml-pointer-ok", lambda td: build(td, ev=EV.replace("`{root}/a.png`", "`{root}/d.xml`")), expect_passed=True)
case("under-root", lambda td: ((td.parent / "outside.png").write_bytes(b"x"), build(td, ev=EV.replace("{root}/a.png", str(td.parent / "outside.png"))))[1], expect_err=["题目录内"])
case("comment-models", lambda td: build(td, com=COM.replace("mA 与 mB 都完成了主闭环", "两个模型都完成了主闭环").replace("mA 与 mB 的草稿", "两模型的草稿").replace("mA 与 mB 长按菜单", "两模型长按菜单")), expect_err=["两个模型名"])
case("evidence-len", lambda td: build(td, row=ROW.replace("截图见现象做了甲看到乙", "短")), expect_err=["证据列缺失或过短"])
case("desc-len", lambda td: build(td, ev=EV.replace("| 做了甲看到乙 |", "| 短 |")), expect_err=["证据说明过短"])
case("desc-jargon", lambda td: build(td, ev=EV.replace("| 做了甲看到乙 |", "| 见 btn:send 无回显 |")), expect_err=["证据说明含内部标识"])
case("table-cols", lambda td: build(td, head=HEAD.replace("| mA 理由 | mB 理由 |", "| mA 理由 |")), expect_err=["列不一致"])


def main():
    fails = []
    for name, fn, expect_err, expect_passed, extra in CASES:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fn(td)
            out = run(td, extra)
        errs = " ".join(out["errors"])
        for e in expect_err:
            if e not in errs:
                fails.append(f"{name}: 期望含 {e}，实际 {errs[:120]}")
        if expect_passed and not out["passed"]:
            fails.append(f"{name}: 期望 passed，实际 {errs[:120]}")
    if fails:
        print("FAIL:\n" + "\n".join(fails))
        sys.exit(1)
    print(f"GREEN: {len(CASES)}/{len(CASES)} delivery cases passed")


if __name__ == "__main__":
    main()
