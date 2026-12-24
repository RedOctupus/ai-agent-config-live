#!/usr/bin/env python3
"""Canonical rubric IDs shared by evidence and report gates."""
import re

_ID = re.compile(r"^(R|VIS|SEM|INT|ADP)-?(\d+)$")


def canonical_id(value):
    text = "" if value is None else str(value).strip()
    m = _ID.fullmatch(text)
    if m:
        return m.group(1) + m.group(2)
    if text.isdigit():
        return "R" + text
    return text


def index_rubrics(raw):
    """Return (canonical_rubric_map, canonical_ids, error_or_none).

    Supports both the list format (`rubric-id`) and dict/items format (`id`).
    Empty items, missing IDs and canonical duplicates never silently pass.
    """
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict):
        if "items" not in raw:
            return {}, [], "dict rubric 缺 items 键（真空通过禁止）"
        entries = raw["items"]
    else:
        return {}, [], "rubric 顶层须为 list 或含 items 的 dict"
    if not isinstance(entries, list) or not entries:
        return {}, [], "rubric items 为空（真空通过禁止）"

    rubrics, ids = {}, []
    for pos, r in enumerate(entries, 1):
        if not isinstance(r, dict):
            return {}, [], f"rubric 第 {pos} 项不是对象"
        raw_id = r.get("rubric-id", r.get("id"))
        if raw_id is None or not str(raw_id).strip():
            return {}, [], f"rubric 第 {pos} 项缺 id"
        item_id = canonical_id(raw_id)
        if not _ID.fullmatch(item_id):
            return {}, [], f"rubric 第 {pos} 项 id 非法: {raw_id}"
        if item_id in rubrics:
            return {}, [], f"rubric 重复 ID（规范化后）: {item_id}"
        rubrics[item_id] = r
        ids.append(item_id)
    return rubrics, ids, None


def hard(spec):
    return (spec.get("type") == "hard-gate" or spec.get("dimension") == "硬门槛"
            or "硬门槛" in (spec.get("action") or ""))


def coverage(specs, judged):
    """Count actual tiers, independently of file presence and validation status."""
    scored = set(specs).intersection(judged)
    business = {rid for rid, spec in specs.items() if not hard(spec) and not spec.get("hard_gate")}
    done = len(business & scored)
    label = ("无判档" if not scored else "业务项未判档" if business and not done
             else "部分判档" if len(scored) < len(specs) else "全部已判档")
    return dict(assessment=label, judged=len(scored), total=len(specs),
                business_judged=done, business_total=len(business))
