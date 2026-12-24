#!/usr/bin/env python3
"""门清单单一权威同步测试。
contract §7 为唯一全文（24 项）；check_evidence docstring 只留指针。
另核对：rule-trace ID 唯一、R-4-17 有溯源、ledger 的 replay case 真实存在、
正式交付流指向 deliver_mobile（而非手工双门）。漂移即红。
"""
import json
import re
import sys
from pathlib import Path
S = Path(__file__).resolve().parent
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳㉑㉒㉓㉔"


def main():
    contract = (S.parent / "references" / "evidence-contract.md").read_text()
    sec = contract[contract.index("## 7."):contract.index("## 8.")]
    n = sum(sec.count(c) for c in CIRCLED)
    code = (S / "check_evidence_mobile.py").read_text()
    doc = code[:code.index("import argparse")]
    errs = []
    if n != 24:
        errs.append(f"contract §7 门清单数={n}≠24")
    if "§7" not in doc:
        errs.append("docstring 缺 §7 指针")
    if "- tier 权威源" in doc or "①" in doc:
        errs.append("docstring 仍复述门清单（漂移风险）")

    trace = (S.parent / "references" / "rule-trace.md").read_text()
    ids = re.findall(r"^\|\s*(R-\d-\d+)\s*\|", trace, re.M)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errs.append(f"rule-trace 重复 ID: {dup}")
    if "R-4-17" not in ids:
        errs.append("rule-trace 缺 R-4-17 溯源")

    replay = (S / "test_replay_v29.py").read_text()
    ledger = json.loads((S.parent / "references" / "promise-ledger.json").read_text())
    entries = ledger if isinstance(ledger, list) else ledger.get("entries", [])
    for e in entries:
        reg = e.get("regression") or ""
        if re.fullmatch(r"c\d+[a-z]?", reg) and f'"{reg} ' not in replay and f"('{reg} " not in replay:
            if not re.search(re.escape(reg) + r"[ '\"]", replay):
                errs.append(f"ledger {e.get('id')} 回归 {reg} 在 replay 中不存在")

    skill = (S.parent / "SKILL.md").read_text()
    if "deliver_mobile" not in skill:
        errs.append("SKILL 正式交付流未指向 deliver_mobile")
    print("SYNC", "OK" if not errs else errs)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
