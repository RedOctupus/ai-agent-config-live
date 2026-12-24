#!/usr/bin/env python3
"""Report/record binder: structural evidence, preview links and recording coverage.

Does not judge screenshot semantics or scoring correctness.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from evidence_rules import (can_use_text_evidence, caption_spec_ok, caption_norm, artifact_plan_errors,
                            caption_ok, has_text_evidence, preview_mode)
from rubric_ids import canonical_id, index_rubrics
from classify_deductive import LEGACY_LIST
import recording_coverage as rc


def sentences(reason):
    return [s for s in reason.split("。") if s.strip() and not s.strip().startswith("复核见")]



# R-4-18 逐证据可见图注（规则函数在 evidence_rules.caption_spec_ok）


def _assets(cell):
    urls = [h.split(" ")[0] for h in re.findall(r"\]\(([^)]+)\)", cell) if h.split(" ")[0].startswith("http")]
    fs = re.findall(r"`([^`]+\.(?:json|jpeg|jpg|png|log|txt|xml|mp4))`", cell)
    def akey(pth):
        pth = pth.replace("\\", "/")
        return pth.split("eval-runs/")[-1] if "eval-runs/" in pth else pth.lstrip("/")
    seen, out = set(), []
    for u in urls:
        key = akey(urlparse(u).path)
        if key not in seen:
            seen.add(key); out.append(("mp4" if u.endswith(".mp4") else "img", key))
    for f in fs:
        key = akey(f)
        if key in seen or any(key.endswith(k) or k.endswith(key) for k in seen):
            continue
        seen.add(key); out.append(("mp4" if f.endswith(".mp4") else "txt", key))
    return out


def _captions(cell, n_items):
    marks = list(re.finditer(r"(图|TXT|录屏|帧)(\d+)", cell))
    if marks:
        caps = []
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(cell)
            caps.append(cell[m.end():end].strip(" ／:："))
        return caps
    return [cell.strip()] if n_items == 1 else []


def _cap_ok(cap, kind):
    return caption_spec_ok(cap, kind)


def _norm(cap):
    return caption_norm(cap)


def visible_caption_errors(rep):
    errs, allcaps = [], []
    sec = rep[rep.index("## 逐项分数"):] if "## 逐项分数" in rep else ""
    sec = sec.split("\n## ")[0]
    for ln in sec.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 7 or not re.match(r"^R\d+$", cells[0]):
            continue
        rid, ev, prev = cells[0], cells[4], cells[6]
        items = _assets(prev)
        if not items:
            continue
        caps = _captions(ev, len(items))
        if not caps or ev.startswith("见"):
            errs.append(f"{rid}: 证据列仅指针/缺可见图注（R-4-18）")
            continue
        if len(caps) < len(items):
            errs.append(f"{rid}: 图注数{len(caps)}<证据数{len(items)}（R-4-18 逐证据）")
        for (kind, key), cap in zip(items, caps):
            allcaps.append((key, rid, cap))
            if not _cap_ok(cap, kind):
                errs.append(f"{rid}: 图注缺要素或笼统（{kind}）：{cap[:40]}")
    evsec = rep[rep.index("## 证据"):] if "## 证据" in rep else ""
    evsec = evsec.split("\n## ")[0]
    for ln in evsec.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 4 or not re.match(r"^R\d+$", cells[0]):
            continue
        rid, ev, note = cells[0], cells[2], cells[3]
        items = _assets(ev)
        if not items:
            continue
        if len(items) > 1:
            errs.append(f"{rid}: 证据节一行打包多证据（R-4-18 一证据一行）")
        for kind, key in items:
            allcaps.append((key, rid, note))
            if not _cap_ok(note, kind):
                errs.append(f"{rid}: 证据节说明缺要素或笼统（{kind}）：{note[:40]}")
    seen_exact, seen_norm = {}, {}
    for key, rid, cap in allcaps:
        if cap in seen_exact and seen_exact[cap][0] != key:
            errs.append(f"{rid}: 图注与 {seen_exact[cap][1]} 全等（R-4-18 跨证据同注）")
        seen_exact.setdefault(cap, (key, rid))
        n = _norm(cap)
        if n in seen_norm and seen_norm[n][0] != key:
            errs.append(f"{rid}: 图注与 {seen_norm[n][1]} 骨架同（R-4-18 模板注）")
        seen_norm.setdefault(n, (key, rid))
    return errs


def plan_check_main(a, models):
    """R-2-14 格式预演：无真实证据文件，只查报告骨架结构/理由/可见图注。"""
    raw_rub = json.loads(Path(a.rubric).read_text())
    rmap, ids, rub_err = index_rubrics(raw_rub)
    errors = []
    if rub_err:
        errors.append("rubric 无效: " + rub_err)
    rep = Path(a.report).read_text()
    lines = [ln.strip() for ln in rep.splitlines()]
    if not any(ln.startswith("## 逐项分数") for ln in lines):
        errors.append("缺节名 ## 逐项分数")
    if "## 证据" not in lines:
        errors.append("缺节名 ## 证据")
    sec_lines = rep.splitlines()
    try:
        start = next(i for i, ln in enumerate(sec_lines) if ln.strip().startswith("## 逐项分数"))
    except StopIteration:
        start = None
    sec = ""
    if start is not None:
        chunk = []
        for ln in sec_lines[start + 1:]:
            if ln.strip().startswith("## "):
                break
            chunk.append(ln)
        sec = "\n".join(chunk)
    errors += visible_caption_errors(rep)
    for model in models:
        for rid in ids:
            rec_path = Path(a.records) / model / f"{rid}.json"
            if not rec_path.is_file():
                errors.append(f"{rid} {model}: 缺 record")
                continue
            rec = json.loads(rec_path.read_text())
            if rec.get("model") != model or rec.get("claim_id") != rid:
                errors.append(f"{rid} {model}: record 身份不符")
                continue
            reason = (rec.get("verdict") or {}).get("reason_human", "")
            if len(sentences(reason)) < 4 or len(reason) > 160 or f"复核见 {rid}" not in reason:
                errors.append(f"{rid} {model}: 理由列模板不符")
            row = next((ln for ln in sec.splitlines() if ln.strip().startswith(f"| {rid} |")), "")
            if not row:
                errors.append(f"{rid} {model}: 逐项表缺行")
                continue
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            if len(cells) < 6:
                errors.append(f"{rid} {model}: 列数不足")
                continue
            mi = models.index(model)
            rcol = 3 + len(models) + 1 + mi
            if len(cells) <= rcol:
                errors.append(f"{rid} {model}: 报告缺该模型理由列")
                continue
            rcell = cells[rcol]
            if rcell != reason:
                errors.append(f"{rid} {model}: 报告理由列与 record.reason_human 不一致")
    print(json.dumps({"passed": not errors, "plan_check": True, "errors": errors}, ensure_ascii=False, indent=1))
    return 1 if errors else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", required=True)
    ap.add_argument("--model")
    ap.add_argument("--models")
    ap.add_argument("--report", required=True)
    ap.add_argument("--eval-root", required=True)
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--http-check", action="store_true")
    ap.add_argument("--plan-check", action="store_true")
    ap.add_argument("--ledger", help="classify_deductive 产出的分类台账；存在演绎型记录时必传")
    a = ap.parse_args()
    models = a.models.split(",") if a.models else ([a.model] if a.model else [])
    if not models:
        ap.error("须传 --model 或 --models")
    if a.plan_check:
        raise SystemExit(plan_check_main(a, models))

    # v2.11.0 R-2-13：演绎型双清单门（台账完整性＋报告标记＋专节）
    ledger = json.loads(Path(a.ledger).read_text()) if a.ledger else None
    recs_all = {}
    for m in models:
        for f in Path(a.records).joinpath(m).glob("R*.json"):
            recs_all[(m, f.stem)] = json.loads(f.read_text())
    has_ded = any(r.get("tier3_class") == "deductive" for r in recs_all.values())
    if has_ded and ledger is None:
        raise SystemExit("存在演绎型三档记录但未传 --ledger（分类台账门）")
    if ledger is not None:
        rep_text = Path(a.report).read_text()
        if "演绎型三档清单" not in rep_text or "不可演绎清单" not in rep_text:
            raise SystemExit("报告缺演绎型三档清单/不可演绎清单专节（R-2-13 双清单）")
        raw0 = json.loads(Path(a.rubric).read_text())
        items0 = raw0 if isinstance(raw0, list) else raw0["items"]

        for r0 in items0:
            rid0 = canonical_id(r0.get("rubric-id", r0.get("id")))
            a3 = (r0.get("anchors") or {}).get("3", "")
            for m in models:
                ent = ledger.get(rid0) or ledger.get(rid0.lstrip("R")) or {}
                rec0 = recs_all.get((m, rid0)) or {}
                claimed = rec0.get("tier3_class") == "deductive"
                if not claimed and not LEGACY_LIST.search(a3):
                    continue
                if not ent.get("class"):
                    raise SystemExit(f"台账漏标重复型三档锚点 {rid0}（R-2-13 完整性）")

                if not claimed and ent["class"] == "deductive":
                    # 候选采用实测时无需伪造演绎记录。
                    continue
                if claimed and ent["class"] == "deductive":
                    if f"| {rid0} |" not in rep_text.split("演绎型三档清单")[-1].split("\n## ")[0]:
                        raise SystemExit(f"{rid0} {m}: 演绎型专节缺行")
                else:
                    if claimed:
                        raise SystemExit(f"{rid0} {m}: 台账不可演绎但 record 标 deductive")
                    if f"| {rid0} |" not in rep_text.split("不可演绎清单")[-1].split("\n## ")[0]:
                        raise SystemExit(f"{rid0} {m}: 不可演绎专节缺行")
    raw_rub = json.loads(Path(a.rubric).read_text())
    rmap, ids, rub_err = index_rubrics(raw_rub)
    if rub_err:
        raise SystemExit("rubric 无效: " + rub_err)
    raw_items = raw_rub if isinstance(raw_rub, list) else raw_rub["items"]
    hard = {canonical_id(r.get("rubric-id", r.get("id"))) for r in raw_items
            if r.get("type") == "hard-gate" or "硬门槛" in str(r.get("dimension", ""))}
    rep = Path(a.report).read_text()
    errors, coverage, advisories = [], [], []
    errors += visible_caption_errors(rep)

    for model in models:
        for rid in ids:
            rec_path = Path(a.records) / model / f"{rid}.json"
            if not rec_path.is_file():
                errors.append(f"{rid} {model}: 缺 record")
                continue
            rec = json.loads(rec_path.read_text())
            if rec.get("model") != model or rec.get("claim_id") != rid:
                errors.append(f"{rid} {model}: record 身份不符")
                continue
            reason = rec["verdict"]["reason_human"]
            if len(sentences(reason)) < 4 or len(reason) > 160 or f"复核见 {rid}" not in reason:
                errors.append(f"{rid} {model}: 理由列模板不符")
            if any(b in reason for b in ("二档功能全部通过", "二档核心功能已证", "核心功能已证",
                                         "压力轮全过", "逐轮留证齐全", "证据不足不占该档", "二档已过")):
                advisories.append(f"{rid} {model}: 理由疑似空话（advisory，不硬红；须人工核对具体观察）")

            tier = rec["verdict"].get("tier")
            rubric = rmap.get(rid, {})
            arts = rec.get("artifacts", [])
            has_media = any(x.get("kind") in {"png", "jpeg", "mp4"} for x in arts)
            text_ok = (can_use_text_evidence(rec, rubric) and has_text_evidence(rec)
                       and bool(str(rec.get("report_evidence", "")).strip()))
            if rid not in hard and not has_media and not text_ok:
                errors.append(f"{rid} {model}: 设备操作项缺截图/录屏证据或合法文本替代")

            sec = rep[rep.index("## 逐项分数"):] if "## 逐项分数" in rep else rep
            sec = sec.split("\n## ")[0]
            row = next((l for l in sec.splitlines() if l.startswith(f"| {rid} |")), "")
            if not row:
                errors.append(f"{rid} {model}: 逐项表缺行")
            evsec = rep[rep.index("## 证据"):] if "## 证据" in rep else ""
            evsec = evsec.split("\n## ")[0]
            evrow = next((l for l in evsec.splitlines() if l.startswith(f"| {rid} |")), "")

            for art in arts:
                kind = art.get("kind")
                if not caption_ok(art):
                    errors.append(f"{rid} {model}: {kind} 缺 caption（为什么贴/怎么看）")
                path = art.get("path", "")
                if preview_mode(art) == "native":
                    if not Path(path).is_file():
                        errors.append(f"{rid} {model}: 原生预览资产不存在 {path}")
                    continue
                expected = "/" + os.path.relpath(Path(path).resolve(), Path(a.eval_root).resolve().parent)
                href = next((h.split(" ")[0] for h in re.findall(r"\]\(([^)]+)\)", row)
                             if h.split(" ")[0].startswith("http://127.0.0.1")
                             and urlparse(h.split(" ")[0]).path == expected), None)
                if href is None:
                    errors.append(f"{rid} {model}: 预览链接与 record 证据不对账 {expected}")
                for raw_href in re.findall(r"\]\(([^)]+)\)", row):
                    h = raw_href.split(" ")[0]
                    if h.startswith("http://127.0.0.1"):
                        cand = Path(a.eval_root).resolve().parent / urlparse(h).path.lstrip("/")
                        if not cand.is_file():
                            errors.append(f"{rid} {model}: 服务URL指向文件不存在 {h}")
                        elif a.http_check:
                            try:
                                with urlopen(h, timeout=3) as response:
                                    if response.status != 200:
                                        errors.append(f"{rid} {model}: 服务URL HTTP {response.status}")
                            except Exception as exc:
                                errors.append(f"{rid} {model}: 服务URL不可取 {type(exc).__name__}")
                    elif not Path(h).exists() and not h.startswith(("workspace:", "data:")):
                        errors.append(f"{rid} {model}: 链接不可点 {h}")

            if evrow:
                if len(evrow.strip().strip("|").split("|")) != 4:
                    errors.append(f"{rid} {model}: 证据节列数≠4")
                if "data:" in evrow:
                    errors.append(f"{rid} {model}: 禁 base64 自包含内嵌")
                if re.search(r"!\[[^\]]*\]\((/|file:)", evrow) and not all(preview_mode(x) == "native" for x in arts):
                    errors.append(f"{rid} {model}: 证据节 fs 路径禁嵌 markdown 图片")
                if any(preview_mode(x) == "service" for x in arts):
                    if not re.search(r"\]\(http://127\.0\.0\.1[^)]*\)", evrow):
                        errors.append(f"{rid} {model}: 证据节缺可点预览链接")
                    if not re.search(r"`/[^`]+`", evrow):
                        errors.append(f"{rid} {model}: 证据节缺反引号 fs 指针")

            if tier is not None and tier <= 1 and has_media:
                embsec = rep[rep.index("0/1 档原图"):] if "0/1 档原图" in rep else ""
                embsec = embsec.split("\n## ")[0]
                matching = [l for l in embsec.splitlines()
                            if l.startswith("![") and re.search(r"!\[[^\]]*(?<![A-Z0-9])" + re.escape(rid) + r"(?![0-9])", l)]
                if not matching:
                    errors.append(f"{rid} {model}: 0/1 档缺对应内嵌原图")
                elif any("data:" in l for l in matching):
                    errors.append(f"{rid} {model}: 0/1 禁 base64 自包含内嵌")
                elif any(re.search(r"!\[[^\]]*\]\((/|file:)", l) for l in matching) and not all(preview_mode(x) == "native" for x in arts):
                    errors.append(f"{rid} {model}: 0/1 内嵌须服务URL或原生预览而非 fs 路径")

            for art in arts:
                if art.get("kind") != "mp4":
                    continue
                rs, fb, cov = rc.coverage(Path(art["path"]).parent, Path(art["path"]).name)
                if cov == "no-start":
                    errors.append(f"{rid} {model}: 录屏 {Path(art['path']).name} 无 record_start 记录")
                elif cov is False:
                    errors.append(f"{rid} {model}: 录屏未覆盖被证行为")
                coverage.append({"item": rid, "model": model, "mp4": Path(art["path"]).name,
                                 "record_start": rs, "first_behavior_shot": fb,
                                 "covered": cov if cov is not None else "n/a"})

    app = ["# 录屏覆盖清单（装订器）", "", "| 项 | 模型 | 录屏 | record_start | 首个行为连拍 | 覆盖 |",
           "| --- | --- | --- | --- | --- | --- |"]
    for c in coverage:
        mark = "✓" if c["covered"] is True else ("✗" if c["covered"] is False else "n/a")
        app.append(f"| {c['item']} | {c['model']} | {c['mp4']} | {c['record_start']} | {c['first_behavior_shot']} | {mark} |")
    frozen = Path(a.eval_root) / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)
    (frozen / "coverage-appendix.md").write_text("\n".join(app) + "\n")
    print(json.dumps({"passed": not errors, "errors": errors, "advisories": advisories, "coverage": coverage}, ensure_ascii=False, indent=1))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
