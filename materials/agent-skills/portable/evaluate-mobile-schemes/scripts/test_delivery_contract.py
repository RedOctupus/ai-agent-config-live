#!/usr/bin/env python3
"""Delivery contract: single model, textual alternative, native preview."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def fixture(root, *, mode="image", code=False):
    root = Path(root)
    model = "solo"
    (root / "records" / model).mkdir(parents=True)
    rubric = {"rubric-id": "R1", "type": "prompt", "action": "源码与工程结构" if code else "首屏展示", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}}
    (root / "rub.json").write_text(json.dumps([rubric]))
    if mode == "text":
        art = root / "evidence.txt"
        art.write_text("原始 dump 与日志内容")
        kind = "txt"
    else:
        art = root / "x.png"
        art.write_bytes(b"\x89PNG\r\n\x1a\n")
        kind = "png"
    artifact = {"kind": kind, "path": str(art), "step": 1, "caption": "证首屏｜看：首屏内容"}
    if mode == "native":
        artifact["preview"] = "native"
    rec = {"claim_id": "R1", "model": model, "artifacts": [artifact],
           "report_evidence": "原始 dump 与日志内容",
           "steps": [{"op": "o", "rounds": 1}],
           "verdict": {"tier": 1, "reason_human": "首屏可进入。首屏有渲染。证据已保存。所以 1 档。复核见 R1"}}
    if code:
        rec["evidence_mode"] = "textual"
    (root / "records" / model / "R1.json").write_text(json.dumps(rec))
    link = str(art) if mode == "image" else f"workspace:{art.name}"
    reason = "首屏可进入。首屏有渲染。证据已保存。所以 1 档。复核见 R1"
    comment = ("solo 的数据契约与查询语义在本批表现稳定，重复观察和前后读回一致；"
               "报告记录了可复核的原始证据，不把界面自述当成业务生效，"
               "也不过度推断未测场景。这个判断有明确输入和输出，适用于当前冻结要求。证据链完整。")
    assert 100 <= len(comment) <= 200, len(comment)
    report = (
        "## 逐项分数与证据\n| 编号 | 维度 | 权重 | solo | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
        f"| R1 | 首屏 | 等权 | 1 | TXT1 核 dump 首屏行：为什么贴证首屏渲染，看状态标识，结论首屏成立。 | {reason} | [预览]({link}) |\n"
        "## 证据\n### solo（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
        f"| R1 | 1 | [预览]({link}) `{art}` | TXT1 核 dump 首屏行：为什么贴证首屏渲染，看状态标识，结论首屏成立。 |\n"
        "### solo 0/1 档原图\n" + (f"![R1 缺陷现场]({link})\n" if mode != "text" else "") +
        "## 评语\n" + "\n".join(f"{i}. {comment}" for i in range(1, 4)) + "\n")
    (root / "report.md").write_text(report)


def run(root):
    p = subprocess.run([sys.executable, str(S / "check_delivery_mobile.py"), str(Path(root) / "report.md"),
                        "--models", "solo", "--task-root", str(root),
                        "--records", str(Path(root) / "records"), "--rubric", str(Path(root) / "rub.json")],
                       capture_output=True, text=True)
    if not p.stdout.strip():
        raise AssertionError("delivery no JSON: " + p.stderr)
    return json.loads(p.stdout)


def main():
    for mode, code in (("image", False), ("text", True), ("native", False)):
        with tempfile.TemporaryDirectory() as td:
            fixture(td, mode=mode, code=code)
            out = run(td)
            expect(out["passed"], f"legal {mode} single-model rejected: {out['errors']}")
    print("DELIVERY-CONTRACT OK")


if __name__ == "__main__":
    main()
