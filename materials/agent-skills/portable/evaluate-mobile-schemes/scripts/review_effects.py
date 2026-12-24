"""Checks on a fresh, foreground tree. No code, coordinates, grading or device access."""
import re

import mobile_review as m
from review_targets import FIELDS, rect

need = m.need
OPERATORS = {"count", "same", "latest", "equals", "changed", "appears", "gone", "cycle"}
HELP = ("例：count total +1、latest row_0、same book、same total、changed star@checked、"
        "equals status 已保存、appears modal、gone toast、cycle status。往返要逐步注明前提和预期。"
        "对象填精确控件 ID，可加 @字段。")


def parse(expressions, cap=None):
    need(isinstance(expressions, list) and 1 <= len(expressions) <= 16, "需确认至少一项实际变化。" + HELP)
    rules = []
    keys = set()
    for expr in expressions:
        need(isinstance(expr, str) and 1 <= len(expr) <= 400 and expr.isprintable(), HELP)
        parts = expr.split(maxsplit=2)
        need(len(parts) >= 2 and parts[0] in OPERATORS, HELP)
        op, name = parts[:2]
        need(len(parts) == (3 if op in ("count", "equals") else 2), HELP)
        if name.startswith("id:"):
            name = name[3:]
        ident, sep, field = name.partition("@")
        field = field if sep else "text"
        need(re.fullmatch(r"[\w./:-]{1,180}", ident) and field in FIELDS and field not in ("id", "type"),
             "检查对象须有唯一 ID 和可读字段。" + HELP)
        need(op not in ("appears", "gone") or not sep, "出现或消失只核 ID")
        need(op not in ("count", "latest") or field in ("text", "desc"), "计数和输入值核 text 或 desc")
        arg = None
        if op == "count":
            need(parts[2] in ("+1", "-1"), "count 只接受每次 +1 或 -1")
            arg = int(parts[2])
        if op == "equals":
            arg = parts[2]
            if field not in ("text", "desc"):
                need(arg in ("true", "false"), "布尔预期用 true 或 false")
                arg = arg == "true"
        need((ident, field) not in keys, "同一字段有重复或冲突的判据")
        keys.add((ident, field))
        rules.append((op, ident, field, arg))
    need(any(r[0] != "same" for r in rules), "保护字段不能单独证明操作生效")
    if cap is not None:
        counts = [r[3] for r in rules if r[0] == "count"]
        need(type(cap) is int and 1 <= cap <= 10**9 and counts == [1] and
             any(r[0] == "latest" for r in rules), "上限需要一个 +1 计数和 latest 新值对照，另核淘汰顺序")
    return rules


def number(text):
    # Reject multi-number labels, signs and decimals rather than picking a convenient digit.
    need(isinstance(text, str), "计数字段不是文字")
    found = re.fullmatch(r"([^\d+\-]*)([0-9]{1,10})([^\d]*)", text)
    need(found, "计数应为单个非负整数，可有固定前后缀")
    left, digits, right = found.groups()
    return left, int(digits), right


def observe(layout, rules):
    """Require a single ID in the intended foreground. Absence is explicit, never zero."""
    result = {}
    for op, ident, field, _ in rules:
        key = ident + "@" + field
        # Layout.index omits private nodes. A masked/disabled window is not a negative observation.
        matches = [n for n in layout.nodes if n.attrs.get("resource-id", n.attrs.get("id")) == ident]
        if not matches and op in ("appears", "gone", "latest"):
            result[key] = None
            continue
        need(len(matches) == 1, f"{ident} 当前命中 {len(matches)} 个，先核页面、遮挡和对象")
        node = matches[0]
        need(not node.private and rect(node.attrs.get("bounds")) and
             (not layout.require_focus or node.window == layout.focused[0]), f"{ident} 不在可核对的本包前台")
        value = True if op in ("appears", "gone") else node.value(field)
        need(value is not None and (not isinstance(value, str) or len(value) <= 512),
             f"{ident} 的 {field} 不可读或过长")
        if op == "count":
            number(value)
        result[key] = value
    return result


def ready(rules, before, values, cap=None):
    """Stop before sending when the proposed action cannot discriminate a result."""
    for op, ident, field, arg in rules:
        old = before[ident + "@" + field]
        if op == "count":
            n = number(old)[1]
            need(n + len(values)*arg >= 0 and (cap is None or n <= cap), "起始计数和批量或上限不相容")
        elif op == "appears":
            need(old is None, ident + " 已存在，不能以出现为依据")
        elif op == "gone":
            need(old is True, ident + " 原本就不在当前树中")
        elif op == "latest":
            need(all(m.text(x) for x in values), "latest 需要非空的实际输入值")
            if old is None:
                empty = any(k=="count" and delta==1 and number(before[obj+"@"+attr])[1]==0
                            for k,obj,attr,delta in rules)
                need(empty, ident+" 原先不可见，先核首位。只有明确的零计数可作空列表起点")
            need(old != values[0], "目标值已在首位，换可区分输入或单独核实无变化场景")
    need(any(op!="equals" or before[ident+"@"+field] != arg
             for op, ident, field, arg in rules if op!="same"), "期待值原本已满足，不能证明本次变化")


def compare(rules, before, after, values, cap=None, *, verified_steps=False):
    """Return observed differences, without attributing them to an app or a driver."""
    gaps = []
    for op, ident, field, arg in rules:
        key = ident + "@" + field
        old, got = before[key], after[key]
        if op == "count":
            left, n, right = number(old)
            target = n + len(values)*arg
            if cap is not None:
                target = min(cap, target)
            expected = f"{left}{target}{right}"
            ok = number(got) == (left, target, right)
        elif op == "cycle":
            need(verified_steps,"首尾相同不能证明往返。须有已核中间步骤")
            expected, ok = old, got==old
        elif op == "changed":
            expected, ok = "与原值不同", old != got
        else:
            expected = {"same": old, "appears": True, "gone": None, "equals": arg, "latest": values[-1]}[op]
            ok = got == expected
        if not ok:
            gaps.append(dict(field=key, check=op, before=old, expected=expected, actual=got))
    return gaps


def window(rules, before, left, streak, maximum, cap):
    """Only an exact count delta can establish aggregate progress. Sample the boundary singly."""
    counts = [r for r in rules if r[0] == "count"]
    if not counts or any(r[0] not in ("same", "count", "latest") for r in rules):
        return 1
    n = min(left, maximum, (1, 3, 10, maximum)[min(streak, 3)])
    for _, ident, field, delta in counts:
        value = number(before[ident+"@"+field])[1]
        if cap is not None:
            n = min(n, max(1, cap - value - 2))
        if delta < 0:
            n = min(n, max(1, value - 1))
    return n


def input_state(layout, event):
    """Optional context only. Do not surface other contents, passwords or ambiguous values."""
    if not event or event.get("op")!="input" or event.get("outcome")!="observed":
        return None
    by = event.get("by") or ()
    if len(by)!=2 or by[0]!="id":
        return None
    ident = by[1]
    entered = event["observed"][0]
    result = dict(id=ident, entered=entered, entered_tree=event["after"], state="无法核对")
    try:
        text = observe(layout,[("same",ident,"text",None)])[ident+"@text"]
    except ValueError:
        return result
    result["state"] = "已清空" if text=="" else "仍在" if text==entered else "已变化"
    return result


def candidates(before, after):
    """Suggest only simple public, uniquely identified differences. Never auto-select."""
    out = []
    for (kind, ident), hits in before.index.items():
        if kind != "id" or len(hits) != 1 or not re.fullmatch(r"[\w./:-]{1,180}", ident):
            continue
        pair = after.index.get((kind, ident), [])
        if len(pair) != 1:
            continue
        a, b = before.nodes[hits[0]], after.nodes[pair[0]]
        if a.private or b.private or a.value("type") != b.value("type"):
            continue
        if a.text != b.text:
            try:
                l, x, r = number(a.text)
                h, y, t = number(b.text)
                if (l, r) == (h, t) and abs(y-x) == 1:
                    out.append(f"count {ident} {y-x:+d}")
            except ValueError:
                pass
        for field in ("checked", "selected"):
            if {a.value(field), b.value(field)} == {False, True}:
                out.append(f"changed {ident}@{field}")
    return out[:6]


def dynamic_text(before,after):
    """Suggest a whole-line read for id-less counters. Neither numbers nor meaning are inferred."""
    def visible(layout):
        return [n.text for n in layout.nodes if n.text and not n.private and rect(n.attrs.get("bounds"))
                and (not layout.require_focus or n.window==layout.focused[0])]
    old,new=visible(before),visible(after)
    result=[]
    for text in old:
        if len(text)>140 or text in new or not text.isprintable():
            continue
        match=re.match(r"^([^\d]{1,48})\d",text)
        if not match:
            continue
        prefix=match[1].rstrip()
        if not prefix or sum(s.startswith(prefix) for s in old)!=1:
            continue
        current=[s for s in new if s.startswith(prefix)]
        if (len(current)==1 and current[0].isprintable() and
            re.sub(r"\d+","#",text)==re.sub(r"\d+","#",current[0])):
            result.append(dict(field="prefix:"+prefix,before=text,after=current[0]))
    return result[:3]
