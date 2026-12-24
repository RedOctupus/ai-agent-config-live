#!/usr/bin/env python3
"""硬门闸·覆盖矩阵（替代思考门闸2的覆盖盘点）：rubric 目标节点 × checks.py 各 check 引用 → 未覆盖节点=探针缺口清单。
用法: python3 coverage.py --rubrics <rubrics.json> --checks <checks.py> [--item VIS1]
输出 JSON：每项目标节点中未被任何 check 引用的列表（=必须探针补证的节点），以及已覆盖映射。"""
import argparse
import json
import re
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rubrics", required=True)
    ap.add_argument("--checks", default=None)
    ap.add_argument("--item", default=None)
    ap.add_argument("--probes", default=None, help="action-anchors 格式必给：probes 目录")
    args = ap.parse_args()
    rub = json.load(open(args.rubrics))
    if isinstance(rub, list):
        args.item = args.item[1:] if args.item and args.item.startswith("R") else args.item
        # action-anchors 格式（rocketchat 类）：id 清单 × probes dump 双载体匹配
        import xml.etree.ElementTree as ET
        ids = set()
        for r in rub:
            if args.item and r["rubric-id"] != args.item:
                continue
            text = r.get("action", "") + " " + json.dumps(r.get("anchors", {}), ensure_ascii=False)
            ids |= {i for i in re.findall(r"[a-z_]+:[a-z0-9_<>*-]+", text) if i.split(":")[0] in {x.split(":")[0] for x in ids}}
        seen = set()
        if args.probes:
            for f in Path(args.probes).glob("*.xml"):
                try:
                    t = ET.parse(f)
                except ET.ParseError:
                    continue
                for nd in t.iter("node"):
                    rid = (nd.get("resource-id") or "").split("/")[-1]
                    if rid:
                        seen.add(rid)
                    if nd.get("content-desc"):
                        seen.add(nd.get("content-desc"))
        missing = sorted(i for i in ids if "<" not in i and i not in seen)
        conditional = []
        for r in rub:
            text = r.get("action", "") + " " + json.dumps(r.get("anchors", {}), ensure_ascii=False)
            if re.search(r"只有|才显示|触发态|无更多|没有更多", text):
                conditional += [i for i in missing if i in text]
        gaps = [i for i in missing if i not in conditional]
        print(json.dumps({"format": "action-anchors", "ids": len(ids), "gaps": gaps, "conditional_unreachable": sorted(set(conditional))}, ensure_ascii=False))
        return
    if not args.checks:
        raise SystemExit("kiwix 格式须 --checks")
    src = Path(args.checks).read_text(encoding="utf-8")
    bodies = {}
    for m in re.finditer(r"def (check_r\d+)\(.*?(?=\ndef |\Z)", src, re.S):
        bodies[m.group(1)] = m.group(0)
    out = {}
    for item in rub.get("items", []):
        if args.item and item["id"] != args.item:
            continue
        targets = [t.strip() for t in re.split(r"[,/]", item.get("target", "")) if t.strip()]
        static = [t for t in targets if "<" not in t]
        covered, gaps = {}, []
        for t in static:
            hits = [fn for fn, body in bodies.items() if re.search(r'["\']' + re.escape(t) + r'["\']', body)]
            if hits:
                covered[t] = hits
            else:
                gaps.append(t)
        dyn = [t for t in targets if "<" in t]
        out[item["id"]] = {"weight": item.get("weight"), "covered": covered,
                           "probe_gaps_static": gaps, "dynamic_ids_need_probe": dyn}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())