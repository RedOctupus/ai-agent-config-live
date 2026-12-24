#!/usr/bin/env python3
"""Small shared evidence predicates. No project-specific IDs or paths."""
import json
import re

_CODE = re.compile(r"源码|配置|工程结构")
_TEXT_KINDS = {"txt", "log", "json", "xml"}
CAP_WHY = ("为什么", "证", "证明")
CAP_HOW = ("看", "对照", "核")
CAP_CONCL = ("结论", "所以", "表明", "说明")
CAP_BLACK = ("机器层读回", "对照理由数值", "该条判档的直接观察面", "动态行为过程证据", "见预览列", "见证据节")
KINDS = {"png", "jpeg", "jpg", "mp4", "txt", "log", "xml", "json"}


def caption_spec_ok(cap, kind):
    if not cap or any(b in cap for b in CAP_BLACK):
        return False
    if kind == "mp4":
        return any(c in cap for c in CAP_CONCL)
    return (any(w in cap for w in CAP_WHY) and any(h in cap for h in CAP_HOW)
            and any(c in cap for c in CAP_CONCL))


def caption_norm(cap):
    return re.sub(r"\d+|https?://\S+|/[^ )\]]+", "", cap)


def artifact_plan_errors(rec, rid, model):
    errs = []
    arts = rec.get("artifacts", [])
    steps = rec.get("steps", [])
    for art in arts:
        kind = art.get("kind")
        if kind not in KINDS:
            errs.append(f"{rid} {model}: artifacts.kind 非法 {kind}")
        if not isinstance(art.get("step"), int) or art["step"] < 1 or art["step"] > len(steps):
            errs.append(f"{rid} {model}: artifacts.step 非法（须为 1..len(steps) 的整数）")
        cap = str(art.get("caption", "")).strip()
        cap_kind = "mp4" if kind == "mp4" else "img"
        if not cap:
            errs.append(f"{rid} {model}: {kind} 缺 caption（为什么贴/怎么看）")
        elif not caption_spec_ok(cap, cap_kind):
            errs.append(f"{rid} {model}: 图注缺要素或笼统（{kind}）：{cap[:40]}")
        if kind == "mp4" and not str(art.get("path", "")).endswith(".mp4"):
            errs.append(f"{rid} {model}: mp4 产物扩展名不符")
    return errs


def rubric_text(rubric):
    if not isinstance(rubric, dict):
        return ""
    return " ".join(str(rubric.get(k, "")) for k in ("action", "rubric", "requirement")) + " " + json.dumps(rubric.get("anchors", {}), ensure_ascii=False)


def code_level(rubric):
    return bool(_CODE.search(rubric_text(rubric)))


def can_use_text_evidence(rec, rubric):
    return code_level(rubric) or rec.get("evidence_mode") == "textual"


def has_text_evidence(rec):
    return any(a.get("kind") in _TEXT_KINDS and a.get("path") for a in rec.get("artifacts", []))


def caption_ok(artifact):
    if artifact.get("kind") not in {"png", "jpeg", "mp4"}:
        return True
    return bool(str(artifact.get("caption", "")).strip())


def preview_mode(artifact):
    return artifact.get("preview") or "service"
