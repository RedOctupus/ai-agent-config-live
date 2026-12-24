#!/usr/bin/env python3
"""承诺台账自检（v2.5）：每条"声明强制"必须能在代码里指到、且有反例与变异。
用法: python3 promise_ledger_check.py  → passed + weak（缺反例/变异的条目=终审必查项）
类级规则：文档承诺必须有代码强制或显式"不强制"标注；台账即该标注的机器可读形式。"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SK = HERE.parent
LEDGER = SK / "references" / "promise-ledger.json"


def main():
    led = json.loads(LEDGER.read_text())
    errors, weak, explained = [], [], []
    tests = {p.name: p.read_text() for p in HERE.glob("test_*.py")}
    mut = (HERE / "mutation_check.py").read_text()
    for e in led["entries"]:
        f = SK / e["file"]
        if not f.exists():
            errors.append(f"{e['id']}: 文件不存在 {e['file']}")
            continue
        if e["token"] not in f.read_text():
            errors.append(f"{e['id']}: 代码里找不到强制点 token={e['token']}")
        reg = e.get("regression")
        if reg and not any(reg in t for t in tests.values()):
            errors.append(f"{e['id']}: 回归用例 {reg} 不存在")
        note = e.get("note")
        if not reg and not e.get("mutation"):
            (explained if note else weak).append(
                f"{e['id']}: " + (f"已说明（{note}）" if note else f"无回归反例且无变异（真缺口：{e['promise']}）"))
        mu = e.get("mutation")
        if mu and mu not in mut:
            errors.append(f"{e['id']}: 变异 {mu} 不在 mutation_check")
        if not mu and not reg and not e.get("note"):
            weak.append(f"{e['id']}: 无变异（{e['promise']}）")
        elif not mu and e.get("note"):
            explained.append(f"{e['id']}: 无变异（{e['note']}）")
    print(json.dumps({"passed": not errors, "entries": len(led["entries"]), "errors": errors, "weak": weak, "explained": explained},
                     ensure_ascii=False, indent=1))
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()
