#!/usr/bin/env python3
"""evaluate-mobile-schemes 评测进度视件（动态单页 + 证据静态服务 + 崩溃反馈）。

用法: python3 progress_view.py --workspace <eval-runs> [--port 0] [--no-open] ...
数据以落盘产物为准（rubric/records/official/checks/gates/report/PLAN/log/ps），
默认只读。日常复核本机会话可单独收取逐题反证，不能写判档或操作设备。
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import mimetypes
import signal
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from rubric_ids import coverage, hard, index_rubrics

RESERVED_DIRS = {"frozen", "env-check", "records", "tools", "__pycache__", "workspace"}
DEFAULT_STALL_SEC = 120


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_relative_to(path, base):
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def find_rubric(workspace, explicit=None):
    workspace = Path(workspace)
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = workspace / p
        return p if p.is_file() else None
    frozen = workspace / "frozen"
    if not frozen.is_dir():
        return None

    def usable(p):
        name = p.name.lower()
        return "rubric" in name and not re.search(r"draft|not-used|bundled", name)

    cands = [p for p in sorted(frozen.glob("*.json")) if usable(p)]
    if not cands:
        cands = [p for p in sorted(frozen.rglob("*rubric*.json")) if usable(p)]
    return cands[0] if cands else None


def _load_rubric(workspace, explicit=None):
    out = {"path": None, "sha256": None, "count": 0, "scale": [0, 1, 2, 3], "error": None, "items": []}
    p = find_rubric(workspace, explicit)
    if p is None:
        return out, None
    out["path"] = str(p.relative_to(workspace)) if _is_relative_to(p, workspace) else str(p)
    try:
        raw_bytes = p.read_bytes()
        out["sha256"] = hashlib.sha256(raw_bytes).hexdigest()
        raw = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out, None
    rmap, ids, err = index_rubrics(raw)
    if err:
        out["error"] = err
        return out, None
    items = []
    max_anchor = None
    for rid in ids:
        r = rmap[rid]
        anchors = r.get("anchors") if isinstance(r.get("anchors"), dict) else {}
        for key in anchors:
            try:
                num = int(str(key))
                max_anchor = num if max_anchor is None else max(max_anchor, num)
            except ValueError:
                pass
        items.append({
            "id": rid,
            "dimension": r.get("dimension", ""),
            "type": r.get("type", ""),
            "hard_gate": hard(r) or "hard-gate" in str(r.get("type", "")).lower(),
            "title": r.get("rubric") or r.get("action") or r.get("requirement") or r.get("title") or "",
            "anchors": anchors,
        })
    if max_anchor is not None:
        out["scale"] = list(range(max_anchor + 1))
    out["count"] = len(items)
    out["items"] = items
    return out, rmap


def discover_models(workspace, records_base, model=None):
    if model:
        vals = model if isinstance(model, (list, tuple)) else str(model).split(",")
        return [m.strip() for m in vals if m.strip()]
    names = set()
    if Path(records_base).is_dir():
        for d in Path(records_base).iterdir():
            if d.is_dir() and not d.name.startswith("."):
                names.add(d.name)
    if Path(workspace).is_dir():
        for d in Path(workspace).iterdir():
            if (not d.is_dir() or d.name in RESERVED_DIRS or d.name.startswith(".")
                    or d.name.startswith(("clean", "probe"))):
                continue
            try:
                child_dirs = {c.name for c in d.iterdir() if c.is_dir()}
            except OSError:
                continue
            if any(cd in ("official", "deliverable", "workspace") or cd.startswith(("probe", "clean"))
                   for cd in child_dirs):
                names.add(d.name)
    return sorted(names)


def artifact_url(path, workspace):
    """记录内 artifact 路径 → 静态服务 URL；仅 workspace 内（可被 /<ws.name>/ 路由服务）返回 URL。"""
    workspace = Path(workspace).resolve()
    if not path:
        return None, False
    p = Path(str(path))
    if not p.is_absolute():
        p = workspace / p
    exists = p.is_file()
    try:
        rel = p.resolve().relative_to(workspace)
    except ValueError:
        return None, exists
    return "/" + workspace.name + "/" + rel.as_posix(), exists


def _str_list(val):
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x) for x in val if x is not None]
    if isinstance(val, str):
        return [val] if val.strip() else []
    return [str(val)]


def _as_text(val):
    if val is None:
        return ""
    return val if isinstance(val, str) else str(val)


def _add_item_error(item, msg):
    item["error"] = (item["error"] + "; " + msg) if item["error"] else msg


def _empty_item():
    return {
        "present": False, "tier": None, "reason_human": "", "pointer": "",
        "flags": [], "untested": [], "untested_reason": None,
        "root_cause_id": None, "affected_by": None,
        "depth_class": None, "rounds_source": None,
        "artifacts": [], "error": None,
        "probe_state": None, "probe_done": 0, "probe_total": 0,
        "probes": [], "planned_evidence": [],
    }


def _load_records(workspace, records_base, models, rubric_state):
    items_meta = rubric_state["items"]
    scale = rubric_state["scale"]
    out = {}
    for model in models:
        items = {}
        tier_dist = {str(t): 0 for t in scale}
        missing = []
        flags = set()
        untested_count = 0
        evidence_count = 0
        with_record = 0
        for meta in items_meta:
            rid = meta["id"]
            item = _empty_item()
            path = Path(records_base) / model / f"{rid}.json"
            if not path.is_file():
                items[rid] = item
                missing.append(rid)
                continue
            with_record += 1
            item["present"] = True
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(rec, dict):
                    raise ValueError("record_json_not_object")
            except Exception as exc:  # noqa: BLE001
                item["error"] = f"{type(exc).__name__}: {exc}"
                items[rid] = item
                continue
            verdict = rec.get("verdict") if isinstance(rec.get("verdict"), dict) else {}
            tier = verdict.get("tier")
            if tier is not None and not isinstance(tier, bool) and isinstance(tier, int):
                item["tier"] = tier
            elif tier is not None:
                _add_item_error(item, f"invalid tier: {tier!r}")
            item["reason_human"] = _as_text(verdict.get("reason_human"))
            item["pointer"] = _as_text(verdict.get("pointer"))
            item["flags"] = _str_list(rec.get("rubric_flags"))
            item["untested"] = _str_list(rec.get("untested"))
            item["untested_reason"] = rec.get("untested_reason")
            item["root_cause_id"] = rec.get("root_cause_id")
            item["affected_by"] = rec.get("affected_by")
            item["depth_class"] = rec.get("depth_class")
            item["rounds_source"] = rec.get("rounds_source")
            arts = []
            raw_arts = rec.get("artifacts")
            if raw_arts is None:
                raw_arts = []
            if not isinstance(raw_arts, list):
                _add_item_error(item, f"invalid artifacts type: {type(raw_arts).__name__}")
                raw_arts = []
            for a in raw_arts:
                if not isinstance(a, dict):
                    _add_item_error(item, "invalid artifact entry")
                    continue
                apath = a.get("path") or ""
                url, exists = artifact_url(apath, workspace)
                arts.append({
                    "kind": a.get("kind") or Path(str(apath)).suffix.lstrip("."),
                    "path": apath,
                    "url": url,
                    "exists": exists,
                    "step": a.get("step", 1),
                })
                if exists:
                    evidence_count += 1
            item["artifacts"] = arts
            item["artifact_count"] = len(arts)
            if item["tier"] in scale:
                tier_dist[str(item["tier"])] += 1
            for f in item["flags"]:
                flags.add(str(f))
            if item["untested"]:
                untested_count += 1
            items[rid] = item
        out[model] = {
            "summary": {
                **coverage({m["id"]: m for m in items_meta},
                           (rid for rid, row in items.items() if row["tier"] in scale)),
                "with_record": with_record,
                "tier_distribution": tier_dist,
                "missing": missing,
                "flags": sorted(flags),
                "untested_count": untested_count,
                "evidence_count": evidence_count,
            },
            "items": items,
        }
    return out


def _discover_official(workspace, models):
    out = {}
    for model in models:
        base = workspace / model
        info = {"groups": None, "reward": None, "failures": [], "failure": "", "sources": [], "error": None}
        if base.is_dir():
            files = []
            for root, dirs, names in os.walk(base):
                dirs[:] = [d for d in dirs if d not in PRUNE_DIR_NAMES and not d.startswith(".")]
                for fn in names:
                    if fn in ("check-summary.json", "reward.txt", "failure.txt"):
                        files.append(Path(root) / fn)
            files.sort(key=lambda p: (0 if "official" in p.relative_to(base).parts else 1, str(p)))
            for p in files:
                info["sources"].append(str(p.relative_to(workspace)))
                if p.name == "check-summary.json":
                    try:
                        d = json.loads(p.read_text(encoding="utf-8"))
                        if not isinstance(d, dict):
                            raise ValueError("check-summary.json 顶层不是对象")
                        if isinstance(d.get("groups"), dict):
                            info["groups"] = d["groups"]
                        if "reward" in d and info["reward"] is None:
                            info["reward"] = d["reward"]
                        if isinstance(d.get("failures"), list):
                            info["failures"] = [str(x) for x in d["failures"]]
                    except Exception as exc:  # noqa: BLE001
                        if not info["error"]:
                            info["error"] = f"{type(exc).__name__}: {exc}"
                elif p.name == "reward.txt" and info["reward"] is None:
                    try:
                        txt = p.read_text(encoding="utf-8", errors="replace").strip()
                        try:
                            info["reward"] = float(txt.splitlines()[0]) if txt else None
                        except ValueError:
                            info["reward"] = txt
                    except OSError as exc:
                        if not info["error"]:
                            info["error"] = f"{type(exc).__name__}: {exc}"
                elif p.name == "failure.txt":
                    try:
                        txt = p.read_text(encoding="utf-8", errors="replace").strip()
                        if txt and not info["failure"]:
                            info["failure"] = txt
                    except OSError as exc:
                        if not info["error"]:
                            info["error"] = f"{type(exc).__name__}: {exc}"
        out[model] = info
    return out


def _discover_clean(workspace):
    clean = []
    for d in sorted(workspace.glob("clean*")):
        if not d.is_dir():
            continue
        exit_code = None
        sha = None
        ec = d / "exit-code.txt"
        if ec.is_file():
            m = re.search(r"exit_code\s*=\s*(-?\d+)", ec.read_text(encoding="utf-8", errors="replace"))
            if m:
                exit_code = m.group(1)
        if exit_code is None:
            bl = d / "build.log"
            if bl.is_file():
                tail = bl.read_text(encoding="utf-8", errors="replace")[-4000:]
                if "BUILD SUCCESSFUL" in tail:
                    exit_code = "0"
                elif "BUILD FAILED" in tail or "FAILURE:" in tail:
                    exit_code = "1"
        sh = d / "apk-sha256.txt"
        if sh.is_file():
            parts = sh.read_text(encoding="utf-8", errors="replace").split()
            if parts:
                sha = parts[0]
        clean.append({"name": d.name, "exit": exit_code, "sha": sha})
    return clean


def _discover_coverage(workspace):
    out = {"json": False, "md": False, "items": None, "tie_scan": None}
    cj = workspace / "coverage.json"
    if cj.is_file():
        out["json"] = True
        try:
            d = json.loads(cj.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                if isinstance(d.get("matrix"), dict):
                    out["items"] = len(d["matrix"])
                if isinstance(d.get("tie_scan_public_fixture"), list):
                    out["tie_scan"] = d["tie_scan_public_fixture"]
        except Exception:  # noqa: BLE001
            pass
    out["md"] = (workspace / "coverage-matrix.md").is_file()
    return out


def _discover_gates(workspace):
    files = []
    for p in sorted(workspace.glob("gate-*.json")):
        entry = {"file": p.name, "passed": None, "errors_count": 0, "errors": [], "checks": []}
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            entry["passed"] = False
            entry["errors_count"] = 1
            entry["errors"] = [f"json_error: {exc}"]
            files.append(entry)
            continue
        if isinstance(d, dict):
            if "passed" in d:
                entry["passed"] = bool(d.get("passed"))
            errs = d.get("errors") or []
            if isinstance(errs, list):
                entry["errors_count"] = len(errs)
                entry["errors"] = [str(e)[:200] for e in errs[:3]]
            for c in d.get("checks") or []:
                if isinstance(c, dict):
                    out = c.get("output") if isinstance(c.get("output"), dict) else {}
                    ok = (c.get("exit") == 0) and (out.get("passed") is True)
                    entry["checks"].append({"name": c.get("name", ""), "passed": ok})
        files.append(entry)
    return files


def _discover_report(workspace, explicit=None):
    out = {"path": None, "name": None, "mtime": None, "url": None}
    p = None
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = workspace / p
    else:
        cands = [x for x in workspace.glob("REPORT*.md") if x.is_file()]
        cands.sort(key=lambda x: x.stat().st_mtime)
        p = cands[-1] if cands else None
    if p is None or not p.is_file():
        return out
    url, _ = artifact_url(str(p), workspace)
    out.update({
        "path": str(p.relative_to(workspace)) if _is_relative_to(p, workspace) else str(p),
        "name": p.name,
        "mtime": p.stat().st_mtime,
        "url": url,
    })
    return out


PRUNE_DIR_NAMES = {"workspace", "__pycache__", ".git", "build", ".gradle", "node_modules"}
_PLAN_RE = re.compile(r"^\s*[-*]\s*\[([ xX])\]\s*(.+?)\s*$")
_EXIT_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*_EXIT|exit_code|exit)\s*[=:]\s*([1-9]\d*)")
_RUNNER_RE = re.compile(r"(probe[\w.-]*\.(?:py|sh)|run_chain[\w.-]*\.sh|chain[\w.-]*\.sh)", re.I)


def _iso(mtime):
    if mtime is None:
        return None
    return datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")


def _read_tail_text(path, max_bytes=262144):
    try:
        size = Path(path).stat().st_size
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            data = fh.read()
        return data.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _scan_logs(workspace, max_depth=2):
    workspace = Path(workspace)
    logs = []
    for root, dirs, files in os.walk(workspace):
        depth = len(Path(root).relative_to(workspace).parts)
        dirs[:] = [d for d in dirs if d not in PRUNE_DIR_NAMES and not d.startswith(".")
                   and depth < max_depth]
        for fn in files:
            if fn.endswith(".log"):
                p = Path(root) / fn
                try:
                    logs.append((p.stat().st_mtime, p))
                except OSError:
                    pass
    logs.sort(key=lambda t: t[0], reverse=True)
    return [p for _, p in logs]


def parse_plan_stages(text):
    out = []
    for line in text.splitlines():
        m = _PLAN_RE.match(line)
        if m:
            out.append({"name": m.group(2), "status": "done" if m.group(1).lower() == "x" else "todo", "note": ""})
    return out


def _load_json_file(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def _load_plan(workspace):
    workspace = Path(workspace)
    plan_p = workspace / "plan.json"
    man_p = workspace / "preflight-manifest.json"
    runs_p = workspace / "runs.jsonl"
    plan_doc = {}
    manifest = {}
    source = None
    if plan_p.is_file():
        doc, _err = _load_json_file(plan_p)
        if isinstance(doc, dict):
            plan_doc = doc
            source = "plan.json"
    if man_p.is_file():
        doc, _err = _load_json_file(man_p)
        if isinstance(doc, dict):
            manifest = doc
            if source is None:
                source = "preflight-manifest.json"
    items_raw = plan_doc.get("items") if isinstance(plan_doc.get("items"), dict) else manifest.get("items")
    if not isinstance(items_raw, dict):
        items_raw = {}
    items = {}
    for rid, raw in items_raw.items():
        if not isinstance(raw, dict):
            continue
        probes = [str(x) for x in raw.get("probes")] if isinstance(raw.get("probes"), list) else []
        ev = []
        if isinstance(raw.get("evidence"), list):
            for e in raw["evidence"]:
                if isinstance(e, dict) and e.get("path"):
                    ev.append({"kind": str(e.get("kind") or ""), "path": str(e["path"])})
        items[str(rid)] = {"probes": probes, "evidence": ev}
    planned_kinds = []
    reps = plan_doc.get("planned_repeats") if isinstance(plan_doc.get("planned_repeats"), list) else manifest.get("planned_repeats")
    if isinstance(reps, list):
        for rep in reps:
            if isinstance(rep, dict) and rep.get("kind"):
                k = str(rep["kind"])
                if k not in planned_kinds:
                    planned_kinds.append(k)
    model = plan_doc.get("model") or manifest.get("model")
    derived = plan_p.is_file() or man_p.is_file() or runs_p.is_file()
    return {"present": bool(plan_p.is_file() or man_p.is_file()), "derived": bool(derived),
            "source": source, "model": str(model) if model else None, "items": items,
            "planned_kinds": planned_kinds, "manifest": manifest, "plan": plan_doc}


def _runs_rows(workspace):
    rows = []
    path = Path(workspace) / "runs.jsonl"
    if not path.is_file():
        return rows
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(obj, dict):
            if obj.get("stage") == "full" and isinstance(obj.get("step"), str) and obj["step"].strip():
                obj = dict(obj, run_group=obj.get("chain"), chain=obj["step"].strip())
            rows.append(obj)
    group = next((r["run_group"] for r in reversed(rows) if r.get("run_group")), None)
    return [r for r in rows if not group or r.get("stage") != "full" or r.get("run_group") == group]


def _parse_iso_sec(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


def _parse_ps_etime(value):
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        try:
            days = int(d)
        except ValueError:
            return None
    parts = s.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return days * 86400 + nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return days * 86400 + nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def _fmt_elapsed(seconds):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _current_running(activity):
    for r in (activity or {}).get("running") or []:
        cmd = str(r.get("command") or "")
        chain = None
        m = re.search(r"--chain\s+([A-Za-z0-9_.-]+)", cmd)
        if m and re.match(r"^[PpMm]\d+$", m.group(1)):
            chain = m.group(1).upper()
        if not chain:
            m2 = re.search(r"probe_([pm])(\d+)\.py", cmd, re.I)
            if m2:
                chain = f"P{int(m2.group(2)):02d}" if m2.group(1).lower() == "p" else "M"+m2.group(2)
        if not chain:
            continue
        sec = _parse_ps_etime(r.get("etime"))
        ms = re.search(r"(probe_[\w.-]+\.py)", cmd)
        return {"chain": chain, "script": ms.group(1) if ms else "",
                "pid": str(r.get("pid") or ""),
                "elapsed": _fmt_elapsed(sec) if sec is not None else str(r.get("etime") or ""),
                "elapsed_sec": sec}
    return None


def _official_fail_count(o):
    fails = o.get("failures") or []
    if isinstance(fails, list) and fails:
        return len(fails)
    failure = o.get("failure")
    if failure:
        s = str(failure)
        if s.startswith("CHECK_FAILED_"):
            parts = [p for p in s[len("CHECK_FAILED_"):].split("_") if p]
            if parts:
                return len(parts)
        return 1
    return 0


def _official_detail(o):
    parts = []
    rw = o.get("reward")
    if rw is not None:
        parts.append(f"reward {rw}")
    n = _official_fail_count(o)
    if n:
        parts.append(f"{n} 项未过（待探针定档）")
    elif isinstance(o.get("groups"), dict) and o["groups"]:
        g = o["groups"]
        parts.append(f"{sum(1 for v in g.values() if v)}/{len(g)} 通过")
    return " · ".join(parts)


def _short_time(value):
    if not isinstance(value, str) or not value:
        return ""
    return value.split("T", 1)[-1] if "T" in value else value


def _evidence_service_seen(workspace, activity, ps_text=None):
    workspace = Path(workspace)
    try:
        for p in workspace.iterdir():
            n = p.name.lower()
            if not (p.is_file() and (n.endswith(".log") or n.endswith(".pid"))):
                continue
            if any(k in n for k in ("progress-view", "progress_view", "serve-evidence", "serve_evidence")):
                return True
    except OSError:
        pass
    for r in (activity or {}).get("running") or []:
        cmd = str(r.get("command") or "")
        if ("progress_view.py" in cmd or "serve_evidence.py" in cmd) and str(workspace) in cmd:
            return True
    for line in str(ps_text or "").splitlines():
        if "progress_view.py" not in line and "serve_evidence.py" not in line:
            continue
        if str(workspace) in line or str(workspace.resolve()) in line:
            return True
        m = re.search(r"--workspace\s+(\S+)", line)
        if m:
            try:
                if Path(m.group(1)).expanduser().resolve() == workspace.resolve():
                    return True
            except OSError:
                pass
    return False


def _plan_item_satisfied(name, done_keys, planned_done_kinds, evidence_seen):
    text = str(name or "")
    low = text.lower()
    if any(k in low for k in ("verify", "handover", "index-", "记忆同步")):
        return False
    if any(k in text for k in ("证据服务", "视件")) or any(k in low for k in ("progress_view", "serve_evidence", "serve-evidence")):
        return evidence_seen
    if any(k in low for k in ("plan_freeze", "plan-freeze")) or any(k in text for k in ("清单冻结", "预演")):
        return "plan-freeze" in done_keys
    if "start-gate" in low:
        return "start-gate" in done_keys
    if any(k in low for k in ("run-full", "clean-rebuild")) or any(k in text for k in ("全链", "重编")):
        if "clean-rebuild" in low or "重编" in text:
            return "clean-rebuild" in planned_done_kinds
        return "full-chain" in done_keys
    if any(k in low for k in ("record", "records", "report", "smoke", "official", "channel_preflight", "deliver", "guard")):
        if "record" in low or "判档" in text or "记录产出" in text:
            return "records" in done_keys
        if "report" in low or "报告" in text:
            return "report" in done_keys
        if "smoke" in low or "冒烟" in text:
            return "smoke" in done_keys
        if "official" in low or "官方" in text:
            return "official" in done_keys
        if "channel" in low or "通道" in text:
            return "channel" in done_keys
        return ("gates" in done_keys) or ("delivery" in done_keys)
    if any(k in text for k in ("记录判档", "判档", "记录产出")):
        return "records" in done_keys
    if any(k in text for k in ("报告",)):
        return "report" in done_keys
    if any(k in text for k in ("门闸", "交付")):
        return ("gates" in done_keys) or ("delivery" in done_keys)
    if any(k in text for k in ("冒烟",)):
        return "smoke" in done_keys
    if any(k in text for k in ("通道",)):
        return "channel" in done_keys
    if any(k in text for k in ("官方",)):
        return "official" in done_keys
    if any(k in text for k in ("环境", "模拟器")):
        return "env" in done_keys
    if "冻结" in text:
        return "freeze" in done_keys
    return False


def _derive_pipeline(workspace, *, plan_state, runs, records_state, official_state, gate_files,
                     report_state, activity, models, ps_text=None):
    workspace = Path(workspace)
    p = plan_state or {}
    manifest = p.get("manifest") or {}
    runs = runs or []

    plan_aux = {"present": False, "done": 0, "total": 0, "unchecked_satisfied": [], "items": []}
    plan_items = []
    plan_path = workspace / "PLAN.md"
    if plan_path.is_file():
        try:
            plan_text = plan_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            plan_text = ""
        plan_items = parse_plan_stages(plan_text)
        if plan_items:
            plan_aux["present"] = True
            plan_aux["done"] = sum(1 for i in plan_items if i.get("status") == "done")
            plan_aux["total"] = len(plan_items)
            plan_aux["items"] = [{"name": i.get("name", ""), "status": i.get("status", "todo")} for i in plan_items]
    if not p.get("derived"):
        return {"source": "legacy", "items": [], "done": 0, "total": 0, "current_stage": None,
                "chain": None, "plan": plan_aux}

    def has_files(d):
        return d.is_dir() and any(x.is_file() for x in d.rglob("*"))

    # official
    off_model, off_entry = None, None
    for m in (models or list((official_state or {}).keys())):
        o = (official_state or {}).get(m) or {}
        found = bool(o.get("groups")) or o.get("reward") is not None or bool(o.get("failures")) or bool(o.get("failure"))
        if found:
            off_model, off_entry = m, o
            break
    if off_entry is not None:
        off_detail = _official_detail(off_entry)
        official_item = {"key": "official", "name": "官方全量", "status": "done", "detail": off_detail}
    else:
        official_item = {"key": "official", "name": "官方全量", "status": "todo", "detail": ""}
    items = []

    # channel
    cpath = workspace / str(manifest.get("contract_path") or "preflight/channel-contract.json")
    channel_status, channel_detail = "todo", ""
    if cpath.is_file():
        doc, _err = _load_json_file(cpath)
        if isinstance(doc, dict):
            if doc.get("passed") is False:
                channel_status, channel_detail = "blocked", "未通过"
            elif doc.get("passed") is True:
                channel_status, channel_detail = "done", "passed"
            else:
                channel_status, channel_detail = "done", "已生成（未声明 passed）"
        else:
            channel_status, channel_detail = "todo", "解析失败"

    # smoke
    smoke_status, smoke_detail = "todo", ""
    smoke_manifest = manifest.get("smoke") if isinstance(manifest.get("smoke"), dict) else None
    smoke_runs = [r for r in runs if r.get("stage") == "smoke"]
    if smoke_manifest and smoke_manifest.get("passed") is True:
        smoke_status, smoke_detail = "done", "passed"
    elif smoke_manifest and smoke_manifest.get("passed") is False:
        smoke_status, smoke_detail = "blocked", "未通过"
    elif smoke_runs:
        bad = [r for r in smoke_runs if isinstance(r.get("exit"), int) and r.get("exit") != 0]
        if bad:
            smoke_status, smoke_detail = "blocked", f"失败 {len(bad)}"
        else:
            smoke_status = "done"
            smoke_detail = f"{len({str(r.get('script') or '') for r in smoke_runs})} 项"

    # plan-freeze
    pf_status, pf_detail = "todo", ""
    frozen_at = manifest.get("frozen_at") if isinstance(manifest.get("frozen_at"), str) else ""
    rehearsal = manifest.get("rehearsal") if isinstance(manifest.get("rehearsal"), dict) else None
    if manifest and frozen_at:
        if rehearsal and (rehearsal.get("evidence") is False or rehearsal.get("binder") is False):
            pf_status, pf_detail = "blocked", "预演未通过"
        else:
            pf_status, pf_detail = "done", "frozen " + str(_short_time(frozen_at))

    # start-gate
    sg_status, sg_detail = "todo", ""
    started_at = manifest.get("full_chain_started_at") if isinstance(manifest.get("full_chain_started_at"), str) else ""
    reset_ok = any(r.get("stage") == "reset" and r.get("exit") == 0 for r in runs)
    if started_at:
        sg_status, sg_detail = "done", _short_time(started_at)
    elif reset_ok:
        sg_status, sg_detail = "done", "reset ✓"

    # full chain
    planned_kinds = p.get("planned_kinds") or []
    planned_lower = {k.lower() for k in planned_kinds}
    chain_tokens = []
    for info in (p.get("items") or {}).values():
        for tok in info.get("probes") or []:
            if re.match(r"^[Pp]\d+$", tok):
                t = tok.upper()
                if t.lower() in planned_lower or t in chain_tokens:
                    continue
                chain_tokens.append(t)
    chain_tokens.sort(key=lambda x: int(x[1:]) if x[1:].isdigit() else 0)
    total = len(chain_tokens) if chain_tokens else None
    full_rows = [r for r in runs if r.get("stage") == "full"]
    if any(r.get("step") for r in full_rows):
        recipe, _ = _load_json_file(workspace/"chain.json")
        steps = recipe.get("steps") if isinstance(recipe,dict) else recipe
        names = [s.get("name") for s in steps if isinstance(s,dict)] if isinstance(steps,list) else []
        valid = names and len(names) == len(steps) and all(isinstance(n,str) and n.strip() for n in names)
        known = {n.strip().upper() for n in names} if valid else set()
        observed = {r["step"].strip().upper() for r in full_rows if isinstance(r.get("step"),str)}
        total = len(known) if len(known) == len(names) and observed <= known else None
    latest_by_chain = {}
    durations = []
    for r in full_rows:
        ch = r.get("chain")
        if not isinstance(ch, str) or not ch.strip():
            continue
        key = ch.strip().upper()
        latest_by_chain[key] = r
        if r.get("exit") == 0:
            s0, s1 = _parse_iso_sec(r.get("start")), _parse_iso_sec(r.get("end"))
            if s0 is not None and s1 is not None and s1 > s0:
                durations.append(s1 - s0)
    completed = sum(row.get("exit") == 0 for row in latest_by_chain.values())
    failed_chains = [k for k, r in latest_by_chain.items() if isinstance(r.get("exit"), int) and r.get("exit") != 0]
    running = _current_running(activity)
    avg_chain_sec = int(round(sum(durations) / len(durations))) if durations else None
    eta_sec = None
    if not failed_chains and total is not None and completed >= 1 and total > completed and avg_chain_sec is not None:
        eta_sec = int(round(avg_chain_sec * (total - completed)))
    downstream = bool([r for r in runs if r.get("stage") == "planned"]) or any(
        (s or {}).get("summary", {}).get("with_record", 0) > 0 for s in (records_state or {}).values()
    ) or bool((report_state or {}).get("path")) or bool(gate_files)
    if failed_chains:
        fc_status = "blocked"
    elif total is not None:
        if total > 0 and completed >= total:
            fc_status = "done"
        elif running or completed > 0:
            fc_status = "active"
        else:
            fc_status = "todo"
    else:
        if running or completed > 0:
            fc_status = "done" if (not running and completed > 0 and downstream) else "active"
        else:
            fc_status = "todo"
    if total is not None:
        fc_detail = f"{completed}/{total} 完成"
    else:
        fc_detail = f"已完成 {completed} 条（无计划清单，无法判断是否还有下一链）"
    if failed_chains:
        fc_detail += f" · 失败 {len(failed_chains)}（{', '.join(failed_chains)}）"
    if running:
        fc_detail += f" · 当前 {running['chain']} 运行中（已 {running['elapsed']}）"

    # planned repeats
    planned_done_kinds = set()
    planned_row = None
    if planned_kinds:
        chips = []
        any_done, any_failed = False, False
        for kind in planned_kinds:
            latest = None
            for r in runs:
                if r.get("stage") != "planned":
                    continue
                purpose = str(r.get("purpose") or "")
                k = purpose[len("planned:"):] if purpose.startswith("planned:") else ""
                try:
                    dirname = Path(str(r.get("dir") or "")).name
                except Exception:  # noqa: BLE001
                    dirname = ""
                if k.lower() == kind.lower() or dirname.lower() == kind.lower():
                    latest = r
            if latest is not None and isinstance(latest.get("exit"), int) and latest.get("exit") == 0:
                planned_done_kinds.add(kind)
                any_done = True
                chips.append(kind + " ✓")
            elif latest is not None and isinstance(latest.get("exit"), int) and latest.get("exit") != 0:
                any_failed = True
                chips.append(kind + " ✗")
            else:
                chips.append(kind + " —")
        pst = "blocked" if any_failed else ("done" if len(planned_done_kinds) == len(planned_kinds) else ("active" if any_done else "todo"))
        planned_row = {"key": "planned", "name": "计划内重复", "status": pst, "detail": " · ".join(chips)}

    # records
    rec_parts = []
    all_done, any_rec = True, False
    for m in (models or []):
        sm = ((records_state or {}).get(m) or {}).get("summary") or {}
        w, tot = sm.get("judged", 0), sm.get("total", 0)
        rec_parts.append(f"{m} 已判 {w}/{tot}")
        if sm.get("with_record", 0) > 0:
            any_rec = True
        if tot <= 0 or w != tot:
            all_done = False
    if not models:
        all_done = False
    rec_status = "done" if (models and all_done) else ("active" if any_rec else "todo")

    items.extend([
        {"key": "freeze", "name": "开工冻结", "status": "done" if has_files(workspace / "frozen") else "todo", "detail": ""},
        {"key": "env", "name": "环境校验", "status": "done" if has_files(workspace / "env-check") else "todo", "detail": ""},
        official_item,
        {"key": "channel", "name": "通道预检", "status": channel_status, "detail": channel_detail},
        {"key": "smoke", "name": "探针冒烟", "status": smoke_status, "detail": smoke_detail},
        {"key": "plan-freeze", "name": "清单冻结+预演", "status": pf_status, "detail": pf_detail},
        {"key": "start-gate", "name": "start-gate", "status": sg_status, "detail": sg_detail},
        {"key": "full-chain", "name": "全链 P01→P20" if (total and total == 20) else "全链", "status": fc_status, "detail": fc_detail},
    ])
    if planned_row:
        items.append(planned_row)
    items.extend([
        {"key": "records", "name": "记录判档", "status": rec_status, "detail": " · ".join(rec_parts)},
        {"key": "report", "name": "报告", "status": "done" if (report_state or {}).get("path") else "todo",
         "detail": str((report_state or {}).get("name") or "")},
    ])
    gate_files = gate_files or []
    gate_bad = any(g.get("passed") is False for g in gate_files if isinstance(g, dict))
    gates_status = "blocked" if gate_bad else ("done" if gate_files else "todo")
    gates_detail = " · ".join(
        str(g.get("file", "")).replace("gate-", "").replace(".json", "") + ("✓" if g.get("passed") is True else ("✗" if g.get("passed") is False else "?"))
        for g in gate_files if isinstance(g, dict)
    )
    items.append({"key": "gates", "name": "门闸", "status": gates_status, "detail": gates_detail})
    deliv = None
    for g in gate_files:
        if isinstance(g, dict) and "deliver" in str(g.get("file", "")).lower():
            deliv = g
    if deliv is not None and deliv.get("passed") is True:
        dv_status, dv_detail = "done", str(deliv.get("file")) + " ✓"
    elif deliv is not None and deliv.get("passed") is False:
        dv_status, dv_detail = "blocked", str(deliv.get("file")) + " ✗"
    else:
        dv_status, dv_detail = "todo", ""
    items.append({"key": "delivery", "name": "交付", "status": dv_status, "detail": dv_detail})

    done_keys = {it["key"] for it in items if it["status"] == "done"}
    evidence_seen = _evidence_service_seen(workspace, activity, ps_text)
    for it in plan_items:
        if it.get("status") != "done" and _plan_item_satisfied(it.get("name"), done_keys, planned_done_kinds, evidence_seen):
            plan_aux["unchecked_satisfied"].append(it.get("name"))

    current = None
    for st in ("blocked", "active", "todo"):
        hit = next((it for it in items if it["status"] == st), None)
        if hit:
            current = {"key": hit["key"], "name": hit["name"], "detail": hit["detail"]}
            break
    if current is None:
        done_items = [it for it in items if it["status"] == "done"]
        if done_items:
            last = done_items[-1]
            current = {"key": last["key"], "name": last["name"], "detail": last["detail"]}

    return {
        "source": "derived", "items": items,
        "done": sum(1 for it in items if it["status"] == "done"), "total": len(items),
        "current_stage": current,
        "chain": {"total": total, "completed": completed, "failed": len(failed_chains),
                  "running": running, "avg_chain_sec": avg_chain_sec, "eta_sec": eta_sec},
        "plan": plan_aux,
    }


def _probe_dirs(workspace, token):
    workspace = Path(workspace)
    tok = str(token or "").strip().lower()
    if not tok:
        return []
    out = []
    seen = set()
    for base in (workspace / "probes", workspace):
        if not base.is_dir():
            continue
        try:
            children = sorted(base.iterdir(), key=lambda x: x.name)
        except OSError:
            continue
        for d in children:
            if not d.is_dir() or d.name.startswith("."):
                continue
            n = d.name.lower()
            if n == tok or n.startswith(tok + "-") or n.startswith(tok + "_"):
                rp = d.resolve()
                if rp not in seen:
                    seen.add(rp)
                    out.append(d)
    return out


def _probe_info(workspace, token, rid, *, runs, running_tokens):
    workspace = Path(workspace)
    token_s = str(token)
    dirs = _probe_dirs(workspace, token_s)
    summary = {"tier2_ok": None, "tier3_ok": None, "note": "", "tier3_note": ""}
    result_available = False
    result_url = None
    chosen_dir = None
    for d in dirs:
        if chosen_dir is None:
            chosen_dir = d
        rp = d / "results.json"
        if not rp.is_file():
            continue
        url, _exists = artifact_url(str(rp), workspace)
        if result_url is None:
            result_url = url
        doc, _err = _load_json_file(rp)
        if isinstance(doc, dict) and rid in doc:
            chosen_dir = d
            obj = doc.get(rid)
            if isinstance(obj, dict):
                for k in ("tier2_ok", "tier3_ok"):
                    v = obj.get(k)
                    summary[k] = v if isinstance(v, bool) else None
                summary["note"] = _as_text(obj.get("note"))
                summary["tier3_note"] = _as_text(obj.get("tier3_note"))
            result_available = True
            if url is not None:
                result_url = url
            break

    def token_matches(row):
        stage = row.get("stage")
        if stage == "full":
            ch = row.get("chain")
            return isinstance(ch, str) and ch.strip().lower() == token_s.lower()
        if stage == "planned":
            purpose = str(row.get("purpose") or "")
            if purpose.startswith("planned:") and purpose[len("planned:"):].lower() == token_s.lower():
                return True
            try:
                dn = Path(str(row.get("dir") or "")).name.lower()
            except Exception:  # noqa: BLE001
                dn = ""
            return dn == token_s.lower()
        return False

    latest = None
    for r in runs or []:
        if token_matches(r):
            latest = r
    rel_dir = None
    if chosen_dir is not None:
        try:
            rel_dir = chosen_dir.resolve().relative_to(workspace.resolve()).as_posix()
        except ValueError:
            rel_dir = str(chosen_dir)
    ru = token_s.upper()
    if ru in {str(t).upper() for t in (running_tokens or set())}:
        status = "running"
    elif result_available or (latest is not None and latest.get("exit") == 0):
        status = "done"
    elif latest is not None and isinstance(latest.get("exit"), int) and latest.get("exit") != 0:
        status = "failed"
    else:
        status = "pending"
    return {"token": token_s, "status": status, "result_available": result_available,
            "dir": rel_dir, "result_url": result_url, "summary": summary}


def _apply_item_progress(workspace, *, rubric_state, records_state, models, plan_state, runs, activity):
    workspace = Path(workspace)
    plan_state = plan_state or {}
    derived = bool(plan_state.get("derived"))
    plan_items = plan_state.get("items") if isinstance(plan_state.get("items"), dict) else {}
    plan_model = plan_state.get("model")
    current = _current_running(activity) if derived else None
    running_tokens = {current["chain"].upper()} if current else set()
    rubric_ids = [it.get("id") for it in (rubric_state or {}).get("items", []) if isinstance(it, dict)]
    out = {}
    for m in models or []:
        items = ((records_state or {}).get(m) or {}).get("items")
        if not isinstance(items, dict):
            continue
        is_target = bool(derived and plan_items and (not plan_model or plan_model == m))
        counts = {k: 0 for k in ("pending", "probing", "partial", "probe_ready", "judged")}
        has_probe_result = 0
        for rid, item in items.items():
            if not isinstance(item, dict):
                continue
            judged = item.get("tier") is not None
            if is_target:
                info = plan_items.get(rid) if isinstance(plan_items.get(rid), dict) else {}
                probes_plan = info.get("probes") if isinstance(info.get("probes"), list) else []
                probes = [_probe_info(workspace, tok, rid, runs=runs or [], running_tokens=running_tokens)
                          for tok in probes_plan]
                probe_done = sum(1 for p in probes if p.get("result_available"))
                probe_total = len(probes)
                ev = []
                for e in info.get("evidence") or []:
                    if not isinstance(e, dict):
                        continue
                    apath = e.get("path") or ""
                    url, exists = artifact_url(apath, workspace)
                    ev.append({"kind": e.get("kind") or "", "path": apath, "url": url, "exists": exists})
                if judged:
                    state = "judged"
                elif any(p.get("status") == "running" for p in probes):
                    state = "probing"
                elif probe_total > 0 and probe_done == probe_total:
                    state = "probe_ready"
                elif 0 < probe_done < probe_total:
                    state = "partial"
                else:
                    state = "pending"
                item["probe_state"] = state
                item["probe_done"] = probe_done
                item["probe_total"] = probe_total
                item["probes"] = probes
                item["planned_evidence"] = ev
                if probe_done > 0:
                    has_probe_result += 1
            else:
                state = "judged" if judged else "pending"
                item["probe_state"] = state
                item["probe_done"] = 0
                item["probe_total"] = 0
                item["probes"] = []
                item["planned_evidence"] = []
            counts[state] += 1
        out[m] = {"total": len(rubric_ids) if rubric_ids else len(items),
                  "counts": counts, "has_probe_result": has_probe_result,
                  "partial_count": counts["partial"], "plan_mapped": is_target}
    return out


def _load_progress(workspace, explicit=None):
    p = Path(explicit) if explicit else Path(workspace) / "progress.json"
    if not p.is_absolute():
        p = Path(workspace) / p
    if not p.is_file():
        return None, (f"progress 文件不存在：{p}" if explicit else None)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"
    if not isinstance(d, dict):
        return None, "progress.json 顶层不是对象"
    return d, None


def _build_stages(workspace, progress_state, records_state, official_state, clean_state,
                  coverage_state, gate_files, report_state, progress_error=None):
    workspace = Path(workspace)
    p = progress_state or {}

    def done_count(items):
        return sum(1 for i in items if i.get("status") == "done")

    if isinstance(p.get("stages"), list) and p["stages"]:
        items = []
        for raw in p["stages"]:
            if isinstance(raw, dict):
                st = str(raw.get("status", "todo"))
                if st not in ("done", "active", "todo", "blocked"):
                    st = "todo"
                items.append({"name": str(raw.get("name", "")), "status": st,
                              "note": str(raw.get("note", "") or "")})
            elif raw is not None:
                items.append({"name": str(raw), "status": "todo", "note": ""})
        return {"source": "progress.json", "items": items, "done": done_count(items), "total": len(items),
                "current": p.get("current"), "notes": p.get("notes"), "error": progress_error}
    plan = workspace / "PLAN.md"
    if plan.is_file():
        try:
            plan_text = plan.read_text(encoding="utf-8", errors="replace")
        except OSError:
            plan_text = ""
        items = parse_plan_stages(plan_text)
        if items:
            return {"source": "PLAN.md", "items": items, "done": done_count(items), "total": len(items),
                    "current": p.get("current"), "notes": p.get("notes"), "error": progress_error}

    def has_files(d):
        return d.is_dir() and any(x.is_file() for x in d.rglob("*"))

    has_official = any(
        bool(o.get("groups")) or (o.get("reward") is not None) or bool(o.get("failures")) or bool(o.get("failure"))
        for o in official_state.values()
    )
    probe_found = False
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in PRUNE_DIR_NAMES and not d.startswith(".")
                   and d not in ("frozen", "env-check", "records")]
        for d in dirs:
            if "probe" in d.lower():
                probe_found = True
        for fn in files:
            if "probe" in fn.lower() and fn.endswith(".json"):
                probe_found = True
    milestones = [
        ("开工冻结", has_files(workspace / "frozen")),
        ("环境校验", has_files(workspace / "env-check")),
        ("官方全量", has_official),
        ("重编·覆盖", bool(clean_state) or bool(coverage_state.get("json")) or bool(coverage_state.get("md"))),
        ("探针补证", probe_found),
        ("记录判档", bool(records_state) and all(r["summary"]["judged"] == r["summary"]["total"] > 0 for r in records_state.values())),
        ("门闸交付", bool(gate_files)),
        ("报告", bool(report_state.get("path"))),
    ]
    items = [{"name": n, "status": "done" if ok else "todo", "note": ""} for n, ok in milestones]
    return {"source": "artifacts", "items": items, "done": done_count(items), "total": len(items),
            "current": p.get("current"), "notes": p.get("notes"), "error": progress_error}


def _ps_text():
    try:
        p = subprocess.run(["ps", "-eo", "pid=,ppid=,etime=,command="], capture_output=True, text=True, timeout=5)
        return p.stdout if p.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def _filter_ps(workspace, text):
    # Match an absolute workspace or its runner's descendants, never a sibling's bare script.
    paths = [str(workspace)]
    if paths[0].startswith(("/private/var/", "/private/tmp/")) and Path(paths[0][8:]).resolve() == workspace:
        paths.append(paths[0][8:])
    owner = re.compile(r"""(?:^|[\s='"])(?:""" + "|".join(map(re.escape, paths)) + r""")(?=/|\s|['"]|$)""")
    processes = {}
    for line in (text or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or "progress_view.py" in line:
            continue
        pid, etime, cmd = parts
        parent = None
        if etime.isdigit():
            extra = cmd.split(None, 1)
            if len(extra) < 2:
                continue
            parent, (etime, cmd) = etime, extra
        processes[pid] = parent, etime, cmd
    owned = {pid for pid, (_, _, cmd) in processes.items() if owner.search(cmd)}
    running = []
    for pid, (parent, etime, cmd) in processes.items():
        match = pid in owned
        if not match and _RUNNER_RE.search(cmd):
            # Three-column snapshots were already scoped by older callers.
            match = parent is None and not re.search(r"/[^ ]+/probe_[^ ]+\.py", cmd)
            seen = {pid}
            while parent in processes and parent not in seen:
                if parent in owned:
                    match = True
                    break
                seen.add(parent)
                parent = processes[parent][0]
        if match:
            running.append({"pid": pid, "etime": etime, "command": cmd[:200]})
    return running


def discover_activity(workspace, *, ps_text=None):
    workspace = Path(workspace).resolve()
    running = _filter_ps(workspace, _ps_text() if ps_text is None else ps_text)
    recent = []
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in PRUNE_DIR_NAMES and not d.startswith(".")]
        for fn in files:
            p = Path(root) / fn
            try:
                st = p.stat()
            except OSError:
                continue
            url, _ = artifact_url(str(p), workspace)
            recent.append({
                "path": p.relative_to(workspace).as_posix(),
                "mtime": st.st_mtime,
                "mtime_iso": _iso(st.st_mtime),
                "size": st.st_size,
                "url": url,
            })
    recent.sort(key=lambda f: f["mtime"], reverse=True)
    logs = _scan_logs(workspace)
    log_tail = None
    if logs:
        lp = logs[0]
        try:
            st = lp.stat()
            lines = _read_tail_text(lp).splitlines()[-12:]
            log_tail = {"path": lp.relative_to(workspace).as_posix(), "mtime": st.st_mtime,
                        "mtime_iso": _iso(st.st_mtime), "lines": lines}
        except OSError:
            log_tail = None
    return {"running": running, "recent_files": recent[:15], "log_tail": log_tail}


def detect_alerts(workspace, *, activity, progress, official, gates, stall_sec=DEFAULT_STALL_SEC, now=None,
                  progress_error=None, runs=None):
    workspace = Path(workspace)
    now = time.time() if now is None else now
    alerts = []
    ledger = workspace / "preflight/attempts.jsonl"
    if ledger.exists() and not (workspace / "preflight-manifest.json").exists():
        try:
            rows = [json.loads(line) for line in ledger.read_text().splitlines()]
            last = rows[-1]
            start = rows[-1] if last["event"] == "start" else rows[-2]
            stage = [r for r in rows if r["stage"] == last["stage"]]
            successes = [r["at"] for r in stage if r.get("ok")]
            idle = max(0, now - (successes or [stage[0]["at"]])[-1])
            consecutive = 0
            for r in reversed(stage):
                if r["key"] != last["key"] or r["event"] != "end":
                    continue
                if r["ok"]:
                    break
                consecutive += 1
            left = max(0, start["remaining"] - (now-start["at"]))
            blocked = consecutive >= 3 or left <= 0 or sum(r.get("ok") is False for r in stage) >= 4
            if not last.get("ok"):
                action = "执行中" if last["event"] == "start" else ("停手复核" if blocked else "待最小验证")
                msg = (f'{last["key"]} · {action} · 连败 {consecutive} · 总计 {now-rows[0]["at"]:.0f}s'
                       f' · 阶段 {now-stage[0]["at"]:.0f}s · 距上次通过 {idle:.0f}s'
                       f' · 本次剩余上限 {left:.0f}s · {last.get("reason", "")}')
                alerts.append(dict(kind="preflight", severity="error" if blocked else "warn",
                                   message=msg, file="preflight/attempts.jsonl", mtime=last["at"]))
        except (ValueError, TypeError, OSError, KeyError, IndexError):
            alerts.append(dict(kind="preflight", severity="error", message="预检台账异常，暂停核对",
                               file="preflight/attempts.jsonl", mtime=now))
    seen = set()
    for lp in _scan_logs(workspace)[:8]:
        rel = lp.relative_to(workspace).as_posix()
        try:
            mtime = lp.stat().st_mtime
        except OSError:
            mtime = None
        text = _read_tail_text(lp)
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("HARBOR_FAIL"):
                key = ("exit", rel, s[:80])
                if key not in seen:
                    seen.add(key)
                    alerts.append({"severity": "error", "kind": "exit", "message": f"{rel}: {s[:160]}",
                                   "file": rel, "mtime": mtime})
                continue
            m = _EXIT_RE.search(s)
            if m:
                key = ("exit", rel, m.group(0))
                if key not in seen:
                    seen.add(key)
                    alerts.append({"severity": "error", "kind": "exit",
                                   "message": f"{rel}: {m.group(0)}（{s[:120]}）",
                                   "file": rel, "mtime": mtime})
        if "Traceback (most recent call last)" in text:
            key = ("traceback", rel)
            if key not in seen:
                seen.add(key)
                alerts.append({"severity": "error", "kind": "traceback",
                               "message": f"{rel} 出现 Traceback（最近修改 {_iso(mtime) if mtime else '?'}）",
                               "file": rel, "mtime": mtime})
    p = progress or {}
    if progress_error:
        alerts.append({"severity": "error", "kind": "explicit",
                       "message": f"progress.json 解析失败：{progress_error}", "file": "progress.json", "mtime": None})
    if str(p.get("error") or "").strip():
        alerts.append({"severity": "error", "kind": "explicit",
                       "message": f"progress.json.error：{p['error']}", "file": "progress.json", "mtime": None})
    if isinstance(p.get("stages"), list):
        for raw in p["stages"]:
            if isinstance(raw, dict) and raw.get("status") == "blocked":
                alerts.append({"severity": "error", "kind": "explicit",
                               "message": f"阶段 blocked：{raw.get('name', '')}", "file": "progress.json",
                               "mtime": None})
    for model, o in (official or {}).items():
        fails = o.get("failures") or []
        if fails or o.get("failure"):
            msg = "; ".join([str(x) for x in fails]) if fails else str(o.get("failure"))
            alerts.append({"severity": "warn", "kind": "official",
                           "message": f"官方全量未过（评测结果，待探针定档）：{model}: {msg[:180]}",
                           "file": None, "mtime": None})
    latest_runs = {}
    for row in (runs or []):
        if not isinstance(row, dict):
            continue
        stage = row.get("stage")
        if stage == "full":
            ch = row.get("chain")
            if not isinstance(ch, str) or not ch.strip():
                continue
            key = ("full", ch.strip().upper())
        elif stage == "planned":
            purpose = str(row.get("purpose") or "")
            if purpose.startswith("planned:"):
                k = purpose[len("planned:"):]
            else:
                try:
                    k = Path(str(row.get("dir") or "")).name
                except Exception:  # noqa: BLE001
                    k = ""
            if not k:
                continue
            key = ("planned", k)
        else:
            continue
        latest_runs[key] = row
    runs_mtime = None
    try:
        runs_mtime = (Path(workspace) / "runs.jsonl").stat().st_mtime
    except OSError:
        runs_mtime = None
    for (kind, key), row in latest_runs.items():
        ex = row.get("exit")
        if isinstance(ex, int) and not isinstance(ex, bool) and ex != 0:
            label = f"full:{key}" if kind == "full" else f"planned:{key}"
            alerts.append({"severity": "error", "kind": "exit",
                           "message": f"runs.jsonl 失败记录：{label} exit={ex}",
                           "file": "runs.jsonl", "mtime": runs_mtime})
    gate_list = gates.get("files", []) if isinstance(gates, dict) else []
    for g in gate_list:
        if g.get("passed") is False:
            alerts.append({"severity": "error", "kind": "gate",
                           "message": f"门闸未通过：{g.get('file')}（errors={g.get('errors_count', 0)}）",
                           "file": g.get("file"), "mtime": None})
    running = (activity or {}).get("running") or []
    lt = (activity or {}).get("log_tail")
    if running and lt and lt.get("mtime") is not None and (now - lt["mtime"]) > stall_sec:
        silence = int(now - lt["mtime"])
        alerts.append({"severity": "warn", "kind": "stall",
                       "message": f"运行中但日志 {lt.get('path')} 已 {silence}s 未更新（阈值 {stall_sec}s），可能卡住",
                       "file": lt.get("path"), "mtime": lt.get("mtime")})
    # v2.15 faststop：链中止标记文件（runner 写 CHAIN-ABORT.json；探针写 probes/*/ABORT.json）
    markers = []
    if (workspace / "CHAIN-ABORT.json").is_file():
        markers.append(workspace / "CHAIN-ABORT.json")
    pdir = workspace / "probes"
    if pdir.is_dir():
        markers.extend(sorted(pdir.glob("*/ABORT.json"))[:5])
    for mp in markers:
        rel = mp.relative_to(workspace).as_posix()
        try:
            info = json.loads(mp.read_text() or "{}")
            mtime = mp.stat().st_mtime
        except Exception:
            info, mtime = {}, None
        if not isinstance(info, dict):
            info = {}
        parts = []
        if info.get("chain"):
            parts.append(f"chain={info.get('chain')}")
        if info.get("script"):
            parts.append(f"script={info.get('script')}")
        if info.get("reason"):
            parts.append(str(info.get("reason"))[:120])
        msg = f"链中止标记 {rel}" + ("：" + " ".join(parts) if parts else "")
        alerts.append({"severity": "error", "kind": "faststop", "message": msg,
                       "file": rel, "mtime": mtime})
    alerts.sort(key=lambda a: 0 if a.get("severity") == "error" else 1)
    return alerts


def _review_retest(state, specs, budget, entries):
    """Project saved decisions into the view. Never infer a gate result from an edit."""
    from mobile_review import tier3_scope

    first = state.get("first_pass")
    gate = budget.get("tier3_gate")
    if state.get("halt") or (not gate and first is None):
        return

    # Each change holds the *previous* row. Walking backwards gives both sides
    # of every edit, including items which no longer appear in tier3_scope.
    rows = dict(state["items"])
    times = {}
    for rid, old, at in reversed(state.get("changes", [])):
        if gate:
            changed = (old.get("tier3"),old.get("assessment")) != (rows[rid].get("tier3"),rows[rid].get("assessment"))
        else:
            # The old format only timestamped changes to the second. Do not
            # attribute ambiguous edits during initial coverage to a retest.
            if (_parse_iso_sec(at) or 0) < first:
                break
            changed = (old.get("observed"), old.get("hashes")) != (
                rows[rid].get("observed"), rows[rid].get("hashes"))
        if changed:
            times.setdefault(rid, at)
        rows[rid] = old

    if gate:
        from tier3_review import validate_claim
        scope = state["tier3_plan"]
        pending = set(gate["pending"])
        accepted = {rid: result for result, ids in gate["results"].items() for rid in ids}
        done = gate["done"]
    else:
        # Use the same eligibility rules (including human overrides) for the
        # first and current snapshots. A change of grade must not erase work.
        scope = set(tier3_scope(dict(state, items=rows), specs)) | set(budget.get("tier3_scope", []))
        done = 0
    if not scope:
        return

    latest = state.get("latest") or {}
    counts, recent = {}, []
    for rid, item in entries.items():
        if rid not in scope:
            continue
        row = state["items"].get(rid, {})
        if gate:
            trial = row.get("tier3") or {}
            info = dict(pending=rid in pending)
            if row.get("assessment") in ("推断","高档未知","未判"):
                info["reason"]=row.get("inferred") or row.get("gap") or " · ".join(dict.fromkeys(
                    c["record"]["limit"] for c in row["facts"].values() if c["record"].get("limit")))
            status = accepted.get(rid, "待复测")
            if info["pending"] and trial:
                # Older records may claim a pass that the current audit rejects.
                status = "待核实"
                try:
                    if validate_claim(row,trial,scope[rid] if state.get("audit_version") else None) == "进行中":
                        status = "进行中"
                except ValueError as exc:
                    info["reason"] = str(exc).removeprefix("三档复查 · ")
            if rid in gate.get("review_order",[]):
                info["reason"] = "跨轮事件序号相同，请核对每轮的独立动作与原件。"
            info["status"] = status
            if (trial or row.get("assessment")) and latest.get("id") == rid and latest.get("kind") != "人工复核" and rid not in times:
                # A record submitted with the very first judgement has no previous row.
                if not any(change[0] == rid for change in state.get("changes", [])):
                    times[rid] = latest.get("at")
        else:
            before = rows.get(rid, {})
            old_hashes = set(before.get("hashes", {}).values()) | {None}
            new_files = [a["path"] for a in item["artifacts"]
                         if a["exists"] and a["path"].startswith("evidence/")
                         and a["path"] not in (state.get("identity") or {}).get("files", {})
                         and row.get("hashes", {}).get(a["path"]) not in old_hashes]
            added = bool(new_files and before.get("tier") is not None and row.get("observed")
                         and row.get("observed") != before.get("observed"))
            status = "已补证" if added else "未见补证"
            info = dict(status=status, pending=not added, previous=before.get("tier"),
                        added=new_files if added else [])
            done += int(added)
        if times.get(rid) and ((row.get("tier3") or row.get("assessment")) if gate else not info["pending"]):
            info["at"] = times[rid]
            recent.append(dict(id=rid, at=times[rid]))
        item["retest"] = info
        counts[status] = counts.get(status, 0) + 1
    recent.sort(key=lambda event: (_parse_iso_sec(event["at"]) or 0, event["id"] == latest.get("id")),
                reverse=True)
    budget["retest"] = dict(mode="recorded" if gate else "history",
                            total=len(scope), counted=done, counts=counts, recent=recent[:3])


def _review_state(workspace, discussion=None):
    """Read local state and verify published material. Unchanged file digests are cached."""
    import review_visual as visual
    from review_report import basis, extra_clips, highlights, human_scores, issues, media_label, original, selection
    from mobile_review import hard, progress, snapshot, stamp, user_controls
    import review_publication as publication
    raw, specs = snapshot(workspace)
    from review_verification import enabled, project
    if enabled(raw) and not (raw.get("closed") or raw.get("halt")):
        project(workspace,raw)
    state = publication.published_view(workspace,raw)
    budget = progress(state, specs)
    if state.get("verification"):
        budget["verification"]=state["verification"]
    budget["issues"] = issues(state, specs)
    model = state["model"]
    rb, _ = _load_rubric(workspace, "review/rubric.json")
    if rb["error"] or rb["sha256"] != state["rubric_sha"]:
        raise ValueError("复核量表变化")
    entries, hard_items, alerts = {}, [], []
    budget["user_control"] = user_controls(workspace)
    if state.get("workflow_release")=="3.3.1":
        from review_progress import compact
        v=budget.setdefault("verification",{})
        v["progress"]=compact(v)
        if not v["progress"]["known"]:
            alerts.append(dict(kind="核证待核",severity="warn",message=v["progress"]["warning"]+" · "+v["progress"]["entry"]))
        if v.get("support_warning"):
            alerts.append(dict(kind="回执待核",severity="warn",message=v["support_warning"]))
        for ref,ticket in (v.get("support") or {}).items():
            if not ticket["verified"] and not (state.get("closed") or state.get("halt")):
                alerts.append(dict(kind="技术支持",severity="warn" if not ticket["delivered"] else "info",
                   message=" · ".join((ticket["id"],ref[:8],ticket["stage"],ticket["owner"],ticket["impact"],ticket["next"]))))
    if state.get("task_clock"):
        from review_task_time import snapshot as task_snapshot
        budget["task_time"] = task_snapshot(workspace,state,specs)
    budget["first_pass"] = "first_pass" in state
    if budget["user_control"]:
        budget["hint"] = "用户正在手测。所有会话停止设备操作。"
        alerts.append(dict(kind="手测", severity="warn", message=budget["hint"]))
    human = human_scores(state)
    if state.get("_unavailable"):
        missing = any(name in raw["items"].get(rid,{}).get("hashes",{}) and
                      name.startswith("evidence/") and not (workspace/name).is_file()
                      for rid,names in state["_unavailable"].items() for name in names)
        alerts.append(dict(kind="原件缺失" if missing else "原件待核",severity="warn",
                           message="已撤下失效引用　"+"、".join(state["_unavailable"])))
    if state.get("gate_pending"):
        alerts.append(dict(kind="门槛待核",severity="warn",message="先核实更正和实测原件　"+"、".join(state["gate_pending"])))
    if state.get("tier3_policy",{}).get("warning"):
        alerts.append(dict(kind="三档策略",severity="warn",message=state["tier3_policy"]["warning"]))
    clips = {} if state.get("publication_version") else extra_clips(workspace)
    if state.get("closed") or state.get("halt"):
        budget.update(publication.entry_points(workspace,state))
    supplements = state.get("_extras")
    if supplements is None:
        supplements = {} if state.get("halt") else visual.supplemental(workspace,raw)
    for rid, pictures in supplements.items():
        clips.setdefault(rid,{}).update(pictures)
    budget["visual"] = visual.summary(state,specs)
    picks, reasons = highlights(workspace, state)
    for meta in rb["items"]:
        rid = meta["id"]
        meta["hard_gate"] = hard(specs[rid])
        if meta["hard_gate"]:
            hard_items.append(rid)
        item = entries[rid] = _empty_item()
        if state.get("verification"):
            v=state["verification"]
            item["condition_gaps"]={k:reason for k,reason in v.get("open",{}).items() if k.split(".")[0]==rid}
            if v.get("progress",{}).get("known"):
                item["evidence_state"]=v.get("items",{}).get(rid)
        if budget.get("depth_pilot"):
            plan = budget["depth_pilot"]
            item.update(script_first=rid in plan["script_first"], revisit=rid in plan["candidates"])
        row = state["items"].get(rid)
        if rid in state.get("tier3_plan",{}):
            item.update(tier3_plan=state["tier3_plan"][rid],tier3=(row or {}).get("tier3"))
        notes = [v for v in state.get("feedback", []) if v["id"] == rid]
        item.update(human_tier=human.get(rid), feedback=[v["note"] for v in notes],
                    feedback_paths=[v.get("file") for v in notes])
        if not row and not clips.get(rid):
            item["probe_state"] = "unrecorded"
            continue
        row = row or {"tier": None, "gap": "未判，仅供回看", "follow": ""}
        judged = row["tier"] is not None
        item.update(present=True, tier=row["tier"], probe_state="judged" if judged else "gap",
                    reason_human=reasons.get(rid, row.get("why")) if judged else row["gap"],
                    basis=basis(row), observed=row.get("observed"), inferred=row.get("inferred"),
                    follow=row.get("review") if judged else row["follow"],
                    root_cause_id=row.get("cause"))
        focus, rest = selection(row, clips.get(rid), picks.get(rid, ()), pictures=True)
        item["visual_gap"] = row.get("visual_gap","")
        item["unchecked_media"] = rid in budget["visual"]["unchecked"]
        item["screenshot_requirements"] = [] if row.get("facts") else visual.picture_requirements(specs[rid])
        item["assessment"]=row.get("assessment")
        item["stand"]=row.get("stand")
        locations={}
        for key,fact in row.get("facts",{}).items():
            for ref in fact["record"].get("refs",[]):
                if "interval" in ref:
                    place=(tuple(ref["interval"]),ref["at"])
                    locations.setdefault(ref["file"],{}).setdefault(place,[]).append(key)
        item["missing_screenshot"] = rid in budget["visual"]["no_screenshot"]
        item["lacks_movie"] = rid in budget["visual"]["no_recording"]
        item["lacks_image"] = (not row.get("facts") and rid in budget["visual"]["no_visual"] and not any(visual.still(n) for n,_ in focus))
        positions = {name:i for i,name in enumerate(raw["items"].get(rid,{}).get("evidence",{}))}
        for order, (name, caption) in enumerate(focus + rest):
            path = original(workspace, state, name)
            if name.startswith("source/") and state.get("source"):
                url = f"/api/review-source/{rid}/{positions[name]}"
                ok = path.is_file() and path.resolve() == path and path.is_relative_to(state["source"])
            else:
                staged = publication.staged(workspace,state,rid,name)
                url, exists = artifact_url(staged, workspace)
                ok = bool(exists and url and name.startswith("evidence/") and path.resolve() == path)
            if not ok:
                alerts.append(dict(kind="原件缺失", severity="warn", message=rid+" · "+name))
            ranges=[dict(interval=list(i),at=a,tasks=keys) for (i,a),keys in locations.get(name,{}).items()]
            item["artifacts"].append(dict(path=name, exists=ok, caption=caption, locations=ranges,
                                          featured=order < len(focus), media=media_label(name),
                                          local_path=str(path) if ok else None,
                                          url=quote(url) if ok else None, kind=path.suffix[1:].lower()))
    _review_retest(state, specs, budget, entries)
    if state.get("expired"):
        alerts.append(dict(kind="到点交稿", severity="warn", message="取证已暂停。请查看当版报告，再决定是否继续。"))
    elif budget["phase"] == "已到期":
        alerts.append(dict(kind="已到期", severity="warn", message="已停止取证，请查看最后保存的滚动稿。"))
    halt = state.get("halt")
    gates = dict(items=hard_items, halt=bool(halt), halt_items=[halt] if halt else [],
                 by_model={model:{rid:human.get(rid,entries[rid]["tier"]) for rid in hard_items}})
    last = state["runs"][-1] if state["runs"] else None
    budget.update(updated=stamp(state["updated"]), identity=bool(state.get("identity")), serial=state["serial"],
                  last=last, note=state.get("note",""), closed=bool(state.get("closed")))
    first = budget.get("read_first") if (state.get("closed") or halt) else "review/review.md"
    report, exists = artifact_url(first,workspace) if first else (None,False)
    if not exists or not report:
        alerts.append(dict(kind="复核稿", severity="warn", message=budget.get("gallery_warning","未找到复核稿")))
    result = dict(generated_at=_now_iso(), read_only=True, review=budget,
                workspace=dict(name=workspace.name, path=str(workspace),
                               static_root=str(workspace.parent), url_prefix="/"+workspace.name+"/"),
                batch=workspace.parent.name+" · 限时复核", models=[model], rubric=rb,
                records={model:dict(items=entries, summary=dict(total=len(specs),
                         with_record=len(state["items"]), judged=budget["judged"]))},
                report=dict(name=Path(first).name if first else "待核", url=quote(report) if exists and report else None),
                gates=dict(files=[],hard_gate=gates), pipeline=dict(source="review"),
                items_progress={}, official={}, checks={}, stages={}, activity={}, alerts=alerts)
    if discussion:
        import review_objections as notes
        try:
            notes.check(notes.scope(raw) == discussion["objection_scope"], "本轮已更换")
            result["discussion"] = dict(entries=notes.inbox(workspace,raw),
                token=discussion["objection_token"] if not halt else None,
                revisions={rid:notes.revision(raw,rid) for rid in specs})
        except (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError):
            alerts.append(dict(kind="反证", severity="warn",message="反证记录待核，暂时无法提交。"))
    return result


def build_state(workspace, *, rubric=None, records=None, model=None, report=None, progress=None,
                stall_sec=DEFAULT_STALL_SEC, ps_text=None):
    workspace = Path(workspace).resolve()
    if (workspace/"review/state.sha256").exists() or (workspace/"review/state.json").exists():
        try:
            return _review_state(workspace)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            return _internal_error_state(workspace, exc)
    rubric_state, _rmap = _load_rubric(workspace, rubric)
    records_base = Path(records) if records else workspace / "records"
    if not records_base.is_absolute():
        records_base = workspace / records_base
    models = discover_models(workspace, records_base, model)
    records_state = _load_records(workspace, records_base, models, rubric_state)
    official_state = _discover_official(workspace, models)
    clean_state = _discover_clean(workspace)
    coverage_state = _discover_coverage(workspace)
    gate_files = _discover_gates(workspace)
    report_state = _discover_report(workspace, report)
    hard_items = [it["id"] for it in rubric_state["items"] if it["hard_gate"]]
    by_model = {}
    halt_items = []
    for m in models:
        m_items = records_state.get(m, {}).get("items", {})
        by_model[m] = {}
        for hid in hard_items:
            tier = m_items.get(hid, {}).get("tier")
            by_model[m][hid] = tier
            if tier is not None and tier <= 1 and hid not in halt_items:
                halt_items.append(hid)
    progress_state, progress_error = _load_progress(workspace, progress)
    gates_state = {"files": gate_files, "hard_gate": {"items": hard_items, "halt": bool(halt_items),
                                                      "halt_items": halt_items, "by_model": by_model}}
    stages_state = _build_stages(workspace, progress_state, records_state, official_state,
                                 clean_state, coverage_state, gate_files, report_state,
                                 progress_error=progress_error)
    raw_ps = ps_text if ps_text is not None else _ps_text()
    activity_state = discover_activity(workspace, ps_text=raw_ps)
    plan_state = _load_plan(workspace)
    runs_rows = _runs_rows(workspace)
    pipeline_state = _derive_pipeline(
        workspace, plan_state=plan_state, runs=runs_rows, records_state=records_state,
        official_state=official_state, gate_files=gate_files, report_state=report_state,
        activity=activity_state, models=models, ps_text=raw_ps)
    items_progress_state = _apply_item_progress(
        workspace, rubric_state=rubric_state, records_state=records_state, models=models,
        plan_state=plan_state, runs=runs_rows, activity=activity_state)
    alerts_state = detect_alerts(workspace, activity=activity_state, progress=progress_state,
                                 official=official_state, gates=gates_state, stall_sec=stall_sec,
                                 progress_error=progress_error, runs=runs_rows)
    batch_name = f"{workspace.parent.parent.name} {workspace.parent.name}"
    if progress_state and progress_state.get("batch"):
        batch_name = str(progress_state["batch"])
    return {
        "generated_at": _now_iso(),
        "read_only": True,
        "workspace": {
            "name": workspace.name,
            "path": str(workspace),
            "static_root": str(workspace.parent),
            "url_prefix": "/" + workspace.name + "/",
        },
        "batch": batch_name,
        "models": models,
        "rubric": rubric_state,
        "records": records_state,
        "official": official_state,
        "checks": {"clean": clean_state, "coverage": coverage_state},
        "gates": gates_state,
        "report": report_state,
        "stages": stages_state,
        "pipeline": pipeline_state,
        "items_progress": items_progress_state,
        "activity": activity_state,
        "alerts": alerts_state,
    }


def _internal_error_state(workspace, exc):
    workspace = Path(workspace).resolve()
    ns = workspace.name
    return {
        "generated_at": _now_iso(),
        "read_only": True,
        "fatal_error": f"{type(exc).__name__}: {exc}",
        "workspace": {"name": ns, "path": str(workspace), "static_root": str(workspace.parent),
                      "url_prefix": "/" + ns + "/"},
        "batch": f"{workspace.parent.parent.name} {workspace.parent.name}",
        "models": [],
        "rubric": {"path": None, "sha256": None, "count": 0, "scale": [0, 1, 2, 3], "error": None, "items": []},
        "records": {},
        "official": {},
        "checks": {"clean": [], "coverage": {"json": False, "md": False, "items": None, "tie_scan": None}},
        "gates": {"files": [], "hard_gate": {"items": [], "halt": False, "halt_items": [], "by_model": {}}},
        "report": {"path": None, "name": None, "mtime": None, "url": None},
        "stages": {"source": "artifacts", "items": [], "done": 0, "total": 0, "current": None, "notes": None,
                   "error": None},
        "pipeline": {"source": "legacy", "items": [], "done": 0, "total": 0, "current_stage": None,
                     "chain": None, "plan": {"present": False, "done": 0, "total": 0, "unchecked_satisfied": []}},
        "items_progress": {},
        "activity": {"running": [], "recent_files": [], "log_tail": None},
        "alerts": [{"severity": "error", "kind": "internal",
                    "message": f"状态汇总失败：{type(exc).__name__}: {exc}", "file": None, "mtime": None}],
    }


HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>评测进度视件</title>
<style>
:root{
  --bg:#f5f7fa;--card:#fff;--ink:#182437;--body:#37455a;--muted:#617087;--line:#e1e6ee;--faint:#f7f9fc;
  --accent:#315fc6;--tint:#edf3ff;--good:#107663;--good-bg:#e9f6f1;--mid:#955914;--mid-bg:#fff5e4;
  --bad:#ad433d;--bad-bg:#fff0ed;--miss:#647288;--miss-bg:#f0f3f7;--shadow:0 2px 4px #1d335004;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei UI","Noto Sans CJK SC",sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
h1,h2,h3,h4,p{margin:0}
h1,h2,h3,h4,strong{font-weight:600}
button,a,select,summary{font:inherit;color:inherit;cursor:pointer;touch-action:manipulation}
button,select{background:none;border:0;padding:0}
button,a,select{transition:background-color .12s,color .12s}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:3px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
::selection{background:#d6e6ff;color:#142e5b}
.container{width:min(1344px,94%);margin-inline:auto}
.nav,.brand,.top-right,.title-line,.context,.page-head,.card-head,.detail-head,.updates,#activity-strip,.metric-top,.stat-line,.legend,.detail-title,.detail-status,.case-meta{display:flex;align-items:center;gap:10px}
.nav,.page-head,.card-head,.updates,.metric-top,.detail-title{justify-content:space-between}
#topbar{position:sticky;top:0;z-index:5;background:#fff;border-bottom:1px solid var(--line)}
.nav{height:60px}
.brand{font-size:16px;font-weight:600;letter-spacing:.02em;flex-shrink:0}
.brand svg{color:var(--accent)}
#readonly-badge,#item-count,.badge{display:inline-block;color:var(--muted);background:var(--miss-bg);font-size:12px;font-weight:500;line-height:1.65;padding:1px 7px;border-radius:5px}
#item-count:empty{display:none}
#last-updated{font-size:13px;color:var(--muted);margin-right:8px}
#last-updated::before,.state::before,#phase::before{content:"";display:inline-block;width:6px;height:6px;background:currentColor;border-radius:50%;vertical-align:middle;margin:-2px 7px 0 0}
#last-updated::before{background:var(--good)}
.paused #last-updated::before{background:var(--mid)}
.offline #last-updated::before{background:var(--bad)}
#pause-btn,.primary,#more-filter,.tab,.chip,#issues button,.ev-copy{font-size:13px;font-weight:500;border:1px solid var(--line);border-radius:7px;background:white;padding:5px 12px}
#pause-btn::before{content:"";display:inline-block;border-inline:2px solid;width:3px;height:10px;margin-right:7px}
.paused #pause-btn::before{height:0;width:0;border:5px solid transparent;border-left:8px solid;border-right:0}
.primary,.tab.active{background:var(--accent);color:white;border-color:var(--accent)}
.primary:hover{background:#244fae;text-decoration:none}
#pause-btn:hover,#more-filter:hover,.tab:not(.active):hover,.chip:hover,#issues button:hover,.ev-copy:hover{color:var(--accent);background:var(--faint)}
main{padding-block:24px 64px;display:grid;grid-template-columns:minmax(0,1fr);gap:16px;overflow-wrap:anywhere}
#alerts{display:grid;gap:7px}
.alert{border-radius:8px;font-size:14px;padding:10px 14px}
.alert-error,.t-bad{background:var(--bad-bg);color:var(--bad)}
.alert-warn,.t-mid,.t-ready{background:var(--mid-bg);color:var(--mid)}
.t-miss{background:var(--miss-bg);color:var(--miss)}
.t-good{background:var(--good-bg);color:var(--good)}
.t-wait,.t-partial,.t-probing{background:var(--tint);color:var(--accent)}
.alert a{color:inherit;text-decoration:underline;margin-left:6px}
.page-head{padding:0 2px 2px}
.title-line,.context,.card-head,.detail-head,.stat-line,.legend,.case-meta{flex-wrap:wrap}
.title-line{gap:13px}
h1{font-size:27px;font-weight:650;letter-spacing:-.025em;line-height:1.35}
#phase{font-size:13px;line-height:1.8;color:var(--accent);background:#e6efff;border-radius:6px;padding:1px 9px;font-weight:500}
#phase[data-tone=idle]{background:#e8edf3;color:#4a586d}
#phase[data-tone=warn]{background:var(--mid-bg);color:var(--mid)}
.context,#time-label,.muted,.case-meta,.glance-eta{font-size:13px;color:var(--muted)}
.context{margin-top:5px;gap:6px 18px}
#task-info:empty,.context:empty{display:none}
#clock{text-align:right;flex:none}
#time-value{font-size:21px;font-weight:550;letter-spacing:.01em;line-height:1.45}
#clock.urgent #time-value{color:var(--mid)}
.card{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:20px 22px;box-shadow:var(--shadow);min-width:0}
h2,.detail-title{font-size:17px;line-height:1.5;letter-spacing:-.012em}
h3{font-size:16px;margin:12px 0 6px}
h4{font-size:15px;margin:19px 0 6px}
#glance:has(#overview:not([hidden])){padding:0}
#metrics{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.65fr) minmax(0,.9fr);padding:22px 0}
#metrics.pair{grid-template-columns:1fr 1fr}
.metric{padding:0 clamp(18px,2vw,32px);min-width:0}
.metric+.metric{border-left:1px solid var(--line)}
.metric-top{font-size:14px;font-weight:550}
.metric-top .muted{font-size:12px;font-weight:400}
.metric-number{line-height:1.2;font-size:32px;letter-spacing:-.035em;font-weight:600;display:flex;align-items:baseline;flex-wrap:wrap;gap:7px;margin:8px 0 10px}
.metric-number small{font-size:18px;font-weight:450;letter-spacing:0;color:var(--muted)}
.metric-number .unit{font-size:13px;font-weight:400;color:var(--muted);letter-spacing:0}
.metric.focus .metric-number{color:var(--accent)}
.metric-note,.stat-line,.legend{font-size:13px;color:var(--muted);margin-top:9px;line-height:1.6}
.metric-note{margin-top:5px}
.stat-line{gap:4px 14px}
.stat-line b,.legend b{color:var(--body);font-weight:550}
.track{display:flex;height:7px;background:#edf1f6;border-radius:4px;overflow:hidden}
.track>span{background:#84a2ba}
.focus .track>span{background:var(--accent)}
.focus .track>.blocked{background:#cf9447}
.legend{gap:6px 16px}
.legend button{white-space:nowrap;line-height:1.7}
.legend button:hover,.legend button[aria-pressed=true],.text-link:hover,#meta-toggle:hover{color:var(--accent);text-decoration:underline;text-underline-offset:4px}
.state{white-space:nowrap;color:var(--muted);font-size:13px}
.state::before{background:#b1bdcc}
.state[data-state="已补证"],.state[data-state="进行中"]{color:var(--accent)}
.state[data-state="通过"]{color:var(--good)}
.state[data-state="反例"]{color:#566484}
.state[data-state="受阻"],.state[data-state="推断"],.state[data-state="待核实"]{color:var(--mid)}
.state[data-state="前提失败"]{color:var(--bad)}
.state:not([data-state="待复测"]):not([data-state="未见补证"])::before{background:currentColor}
.updates{gap:6px 12px;flex-wrap:wrap;background:#fbfcfe;border-top:1px solid #e9edf3;padding:12px clamp(18px,2vw,32px);border-radius:0 0 13px 13px;font-size:13px;color:var(--muted)}
#task-strip{padding:11px clamp(18px,2vw,32px);display:flex;align-items:center;flex-wrap:wrap;gap:5px 14px;border-top:1px solid var(--line);font-size:13px;color:var(--body)}
#task-strip button{text-align:left;font-weight:600}
#task-strip .time-total{margin-left:auto;color:var(--muted)}
#task-strip .time-alert{flex-basis:100%;color:var(--mid)}
.task-label{display:grid;min-width:0}
.task-sub{display:block;font-size:12px;line-height:1.5;color:var(--muted);margin-top:2px;overflow-wrap:anywhere}
.task-sub[data-active=true]{font-weight:600;color:var(--accent)}
.task-zone[data-zone="超时"],.task-sub[data-zone="超时"]{color:var(--bad)}
.task-zone[data-zone="缓冲内"],.task-sub[data-zone="缓冲内"]{color:var(--mid)}
.task-zone{font-weight:600;color:var(--good)}
.task-info-box{border-block:1px solid var(--line);padding:12px 0;margin:12px 0 16px;color:var(--muted);font-size:13px}
.task-info-line{display:flex;align-items:center;flex-wrap:wrap;gap:4px 14px;color:var(--body);font-weight:500}
.task-meter{height:6px;border-radius:4px;position:relative;overflow:hidden;background:var(--miss-bg);margin:9px 0}
.task-meter .safe{height:100%;position:absolute;right:0;top:0;background:#fae9c9}
.task-meter .spent{height:100%;position:absolute;left:0;top:0;background:var(--accent)}
.task-meter .target{position:absolute;top:0;height:100%;width:2px;background:var(--card)}
.task-meter[data-zone="超时"] .spent{background:var(--bad)}
.task-meter[data-zone="缓冲内"] .spent{background:#b77319}
@media(max-width:620px){#task-strip .time-total{flex-basis:100%;margin-left:0}.task-sub{font-size:11px}}
#activity-strip{gap:4px 18px;flex-wrap:wrap;min-width:0;flex:1}
#activity-strip button{max-width:min(250px,100%);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#activity-strip time{color:var(--muted);margin-right:8px;font-weight:400}
.text-link,#back-to-list{color:var(--accent);font-weight:500}
#meta-toggle::after,#issues>summary::after{content:"";display:inline-block;width:6px;height:6px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);margin:0 2px 3px 9px}
#meta-toggle[aria-expanded=true]::after,#issues[open]>summary::after{transform:rotate(225deg);margin-bottom:0}
#review-meta{border-top:1px solid var(--line);padding:12px 24px 16px;font-size:13px;color:var(--body);display:grid;gap:6px}
#review-meta a{justify-self:start}
#issues{padding:0}
#issues>summary{display:flex;gap:10px;align-items:center;padding:14px 22px;list-style:none}
#issues>summary::-webkit-details-marker{display:none}
#issues>summary h2{font-size:15px;flex:none}
#issues>summary::after{margin-left:auto;flex:none;color:var(--muted)}
#issues .snippet{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-left:4px;color:var(--muted);font-size:13px}
#issues[open] .snippet{display:none}
.findings{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));padding:0 22px 18px;gap:20px}
.finding{display:flex;flex-direction:column;justify-content:space-between;gap:10px;line-height:1.8;color:var(--body)}
#issues button,.ev-copy{font-size:12px;padding:3px 8px;color:var(--accent);margin-right:7px}
.ev-copy{margin:4px 0 4px 10px}
#workbench{display:grid;gap:16px;grid-template-columns:minmax(0,1fr);align-items:start}
.review #workbench{grid-template-columns:minmax(410px, .82fr) minmax(0,1.18fr)}
#items-panel,#detail-panel{scroll-margin-top:76px}
.review #items-panel{position:sticky;top:76px;padding:0;overflow:hidden;display:flex;flex-direction:column;max-height:max(420px,calc(100dvh - 96px))}
.review #items-panel .card-head{padding:17px 20px 12px}
#item-count{vertical-align:2px}
#more-filter{appearance:auto;border:0;background:transparent;color:var(--muted);padding:3px 0;max-width:160px;text-align:right}
#more-filter.on{color:var(--accent)}
#model-tabs,#filters{display:flex;gap:6px;flex-wrap:wrap}
#filters{margin:12px 0}
.review #filters{margin:0 18px 14px;gap:5px}
.chip{font-size:13px;font-weight:400;color:var(--muted);padding:4px 10px;border-color:transparent;background:var(--faint)}
.chip.active{color:var(--accent);background:var(--tint);font-weight:550}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:8px}
.review #grid{display:block;overflow-y:auto;overscroll-behavior:auto;scrollbar-width:thin;scrollbar-color:#d2dbe7 transparent;min-height:0}
.review #grid>.muted{padding:28px 20px;text-align:center}
#list-labels,.item-row{display:grid;grid-template-columns:42px minmax(0,1fr) 60px 85px;align-items:center;gap:8px;padding:0 20px;text-align:left}
#items-panel.no-retest :is(#list-labels,.item-row){grid-template-columns:42px minmax(0,1fr) 60px 88px}
#list-labels{font-size:12px;line-height:32px;background:var(--faint);border-block:1px solid #e9edf3;color:var(--muted)}
.item-row{width:100%;min-height:49px;padding-block:11px;border-bottom:1px solid #eef1f6;color:var(--body)}
.item-row:last-child{border-bottom:0}
.item-row:hover{background:var(--faint)}
.item-row.selected{background:var(--tint);box-shadow:inset 3px 0 var(--accent);color:#214eaf}
.item-row:focus-visible{outline-offset:-2px}
.rid{font-size:13px;font-weight:500;color:var(--muted)}
.item-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}
.selected .rid{color:var(--accent)}
.grade{justify-self:start;border-radius:5px;font-size:13px;line-height:1.7;white-space:nowrap;padding:0 8px;font-weight:550}
.grade.t-mid{color:#405879;background:#eff3f8}
.selected .grade.t-mid{background:#fff}
.grade.human{font-size:12px;padding:1px 4px}
#detail-panel{padding:20px 24px 24px}
#detail-panel:focus{outline:none}
#note-toggle{display:inline-flex;align-items:center;gap:6px;padding:5px 10px;background:var(--tint);color:var(--accent);border-radius:7px;font-weight:550;font-size:13px}
#note-toggle[aria-expanded=true]{box-shadow:inset 0 0 0 1px #b8ccf5}
#note-panel{margin:12px 0 18px;border:1px solid var(--line);border-radius:10px;background:var(--faint);padding:14px 16px}
#note-panel label{font-weight:550;display:block;margin-bottom:6px}
#note-text{display:block;width:100%;min-height:85px;border-radius:7px;resize:vertical;background:#fff;color:var(--ink);border:1px solid #cdd6e3;padding:10px 12px;font:inherit;line-height:1.55}
#note-text:focus{border-color:var(--accent)}
#note-actions,#note-attachment,#note-review{display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px;margin-top:10px}
#note-actions button:not(.primary),#note-attachment button,#note-review button{color:var(--accent);font-size:13px;font-weight:550}
#note-actions .primary{margin-left:auto}
#note-submit:disabled{opacity:.55;cursor:default}
#note-feedback{font-size:13px;color:var(--good);margin-top:6px}
#note-feedback:empty{display:none}
#note-feedback.error{color:var(--bad)}
#note-review{color:var(--mid);font-size:13px}
#note-panel img{max-width:min(160px,100%);max-height:95px;object-fit:contain;border:1px solid var(--line);border-radius:5px;display:block}
#note-log{display:grid;gap:10px}
#note-log article{border-radius:8px;background:white;padding:11px 13px;display:grid;gap:6px}
#note-log:not(:empty)+form{margin-top:12px}
#note-log p{white-space:pre-wrap;overflow-wrap:anywhere}
#note-log .answer{border-left:2px solid var(--good);padding-left:10px}
.item-row.has-note .item-name::before{content:"";display:inline-block;width:7px;height:7px;background:var(--mid);border-radius:50%;margin:0 6px 2px 0}
#back-to-list{display:none;font-size:13px}
.review #detail-heading{font-size:13px;font-weight:400;color:var(--muted)}
#detail{font-size:14px;color:var(--body);line-height:1.8}
#detail :is(h3,h4){color:var(--ink)}
#detail .detail-title{font-size:20px;line-height:1.5;margin:6px 0;font-weight:600;align-items:flex-start}
.detail-title .grade{font-size:14px;margin-top:2px;flex:none}
.rubric-title{line-height:1.75}
.retest-block{margin:17px 0;padding:14px 17px 15px;border:1px solid #dee7f5;background:#f7faff;border-radius:9px}
.detail-status{flex-wrap:wrap;margin-bottom:7px;gap:6px 14px}
.detail-status strong{color:var(--ink);font-size:15px}
.detail-status .state{font-weight:550}
.detail-status time{margin-left:auto}
.case-meta{gap:5px 12px;margin-top:6px}
.checks{padding-left:20px;margin:10px 0 0}
.checks li+li{margin-top:8px}
.retest-block p+p,.retest-block details{margin-top:8px}
.retest-block details summary,.ev-more summary,.anchors summary{color:var(--accent);font-size:13px}
.evidence-links{list-style:none;padding:0;margin:6px 0 0;font-size:13px}
.evidence-links li+li{margin-top:6px}
.anchor{margin:7px 0;display:flex;gap:12px}
.anchor-k{color:var(--muted);flex:none}
.anchor.current{color:var(--accent)}
.anchors{border-top:1px solid var(--line);padding:14px 0 0;margin-top:18px;font-size:14px}
.reason{white-space:pre-wrap;margin:4px 0}
.warn-text{color:var(--mid);font-size:14px}
#detail p.warn-text{margin:8px 0}
.detail-head{margin:8px 0 4px}
.evidence{display:flex;flex-wrap:wrap;gap:10px;margin-top:8px}
.ev{padding:12px;border-radius:8px;border:1px solid var(--line);max-width:100%;min-width:0;font-size:13px}
.ev .reason{margin:0 0 6px;color:var(--body)}
.ev-img,.ev-vid{max-width:100%;max-height:300px;display:block;border-radius:5px;margin-bottom:8px}
.ev-main .ev-vid{max-height:52vh;background:#101a27}
.ev-more{margin:12px 0}
.ev-path{font-size:12px;color:var(--muted);word-break:break-all;margin-top:4px}
#summary{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.stat{min-width:130px;background:var(--faint);padding:8px 12px;border-radius:8px}
.stat-label,.stage-detail,#plan-aux,.bar-label,.cell-sub,.cell-flag,.recent,.probe-row{font-size:13px;color:var(--muted)}
.stat-value,.glance-current,.cell-id{font-weight:600}
#stages{display:grid;gap:4px;margin-block:10px}
.stage,.glance-row{display:flex;gap:10px;align-items:baseline}
.stage .mark{width:14px;text-align:center;flex:none}
.st-done,.pv-ok{color:var(--good)}
.st-active{color:var(--accent);font-weight:550}
.st-todo,.pv-muted{color:var(--muted)}
.st-blocked,.t-bad-text,.pv-bad{color:var(--bad)}
.cell{border:1px solid var(--line);border-radius:8px;text-align:left;min-height:72px;padding:8px 10px}
.cell.selected{outline:2px solid var(--accent);outline-offset:1px}
.cell-tier{font-size:16px;font-weight:550;margin:2px 0}
.row,.probe-row,.recent,#plan-aux{margin:5px 0}
.glance-current{font-size:16px;margin:10px 0}
.glance-row{align-items:center;flex-wrap:wrap;margin:6px 0}
.bar{flex:1 1 200px;height:8px;border-radius:5px;overflow:hidden;background:var(--miss-bg)}
.bar-fill{height:100%;background:var(--good)}
.bar-fill.probe{background:var(--accent)}
.plan-star,.cell-flag{color:var(--mid)}
.two-col{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:14px}
pre{background:#1b2739;color:#e3edf9;padding:13px 16px;border-radius:8px;overflow:auto;max-height:260px;white-space:pre-wrap;word-break:break-all}
pre,.mono{font:12px/1.65 var(--mono)}
@media(max-width:1080px){
  .container{width:95%}
  .review #workbench{grid-template-columns:minmax(372px,.9fr) minmax(0,1.1fr)}
  #detail-panel{padding:17px 18px}
  #list-labels,.item-row{padding-inline:15px;gap:5px;grid-template-columns:36px minmax(0,1fr) 54px 74px}
  #metrics{grid-template-columns:1fr 1.42fr 1fr}
  .metric{padding:0 18px}
}
@media(max-width:850px){
  .review #workbench,.two-col{grid-template-columns:minmax(0,1fr)}
  .review #items-panel{position:static;max-height:520px}
  .review #back-to-list{display:block}
  #metrics{grid-template-columns:1fr 1fr;padding:0}
  .metric{padding:17px 20px}
  .metric.focus{order:-1;grid-column:1/-1;border-left:0;border-bottom:1px solid var(--line)}
  .metric-number{font-size:28px}
  .stat-line{font-size:12px}
  #last-updated{font-size:12px;margin-right:0}
}
@media(max-width:640px){
  .container{width:calc(100% - 28px)}
  main{padding-block:16px 38px;gap:12px}
  .nav{height:54px}
  .brand,.top-right{gap:6px}
  .brand{font-size:14px}
  .brand svg{height:22px;width:22px}
  #last-updated{font-size:0}
  #last-updated::before{margin:0 3px 0 0}
  #pause-btn,.primary{font-size:12px;padding:5px 9px}
  #pause-btn::before{display:none}
  #readonly-badge{font-size:11px;padding:1px 4px}
  .page-head{align-items:flex-start;position:relative;display:block}
  h1{font-size:22px}
  .title-line{gap:5px 9px;padding-right:108px}
  #phase{font-size:12px}
  #clock{position:absolute;right:0;top:0}
  #time-value{font-size:17px}
  #time-label{font-size:11px}
  .context{margin-top:16px;gap:2px 10px;font-size:12px}
  .card,#detail-panel{padding:15px}
  .metric{padding:14px}
  .metric-number{font-size:25px;margin:5px 0 8px}
  .metric-number small{font-size:15px}
  .metric-top{font-size:13px;flex-wrap:wrap;gap:1px 7px}
  .metric-note,.legend,.state,.retime{font-size:12px}
  .updates,#review-meta{padding:10px 14px;font-size:12px}
  #activity-strip{gap:1px 10px}
  #activity-strip .older{display:none}
  #activity-strip time{display:block;text-align:left;font-size:11px}
  #activity-strip button{text-align:left}
  #issues>summary{padding:12px 15px}
  .findings{padding:0 15px 14px}
  .review #items-panel .card-head{padding:14px 14px 10px}
  .review #filters{margin:0 12px 12px;gap:4px}
  .review .chip{font-size:12px;padding:5px 8px}
  #list-labels,.item-row,#items-panel.no-retest :is(#list-labels,.item-row){grid-template-columns:33px minmax(0,1fr) 48px 69px;padding-inline:13px}
  .item-row{font-size:13px}
  .retest-block{padding:12px}
  #detail .detail-title{font-size:18px}
  #items-panel,#detail-panel{scroll-margin-top:66px}
}
@media(max-width:390px){
  #readonly-badge{display:none}
  .brand{gap:4px}
  .nav{gap:4px}
  #pause-btn,.primary{padding-inline:6px}
  .metric{padding-inline:12px}
  .review .chip{padding-inline:6px}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>
<header id="topbar">
  <div class="container nav">
    <div class="brand">
      <svg width="26" height="26" viewBox="0 0 28 28" aria-hidden="true">
        <rect width="28" height="28" rx="7" fill="currentColor"/>
        <path d="M7 8h14M7 14h8M7 20h4m4-1 2 2 5-6" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      测评工作台<span id="readonly-badge">只读</span>
    </div>
    <div class="top-right">
      <span id="last-updated">正在同步</span>
      <button id="pause-btn" type="button" aria-pressed="false">暂停刷新</button>
      <a id="report-link" class="primary" target="_blank" rel="noopener" hidden>打开复核稿 ↗</a>
    </div>
  </div>
</header>
<main class="container">
  <div id="alerts" role="status" hidden></div>
  <div class="page-head">
    <div>
      <div class="title-line"><h1 id="batch-title">评测进度视件</h1><span id="phase" hidden></span></div>
      <div class="context"><span id="task-info"></span><div id="hardgate"></div></div>
    </div>
    <div id="clock" hidden><div id="time-label"></div><div id="time-value"></div></div>
  </div>
  <section class="card" id="glance" aria-label="测评概览">
    <div id="overview" hidden>
      <div id="metrics"></div>
      <div id="task-strip" hidden aria-label="主评计时"></div>
      <div class="updates">
        <div id="activity-strip"></div>
        <button id="meta-toggle" type="button" aria-expanded="false" aria-controls="review-meta">任务信息</button>
      </div>
      <div id="review-meta" hidden></div>
    </div>
    <div id="standard-overview">
      <h2>进度概览</h2>
      <div id="glance-current" class="glance-current">—</div>
      <div id="glance-chain"></div>
      <div id="glance-bars"></div>
      <div id="glance-eta" class="glance-eta muted"></div>
      <div id="summary"></div>
    </div>
  </section>
  <details class="card" id="issues" hidden></details>
  <section class="card">
    <h2>阶段进度 <span id="stages-meta" class="muted"></span></h2>
    <div id="stages"></div>
    <div id="plan-aux"></div>
    <div id="stages-notes" class="muted"></div>
  </section>
  <div id="workbench">
    <section class="card" id="items-panel">
      <div class="card-head">
        <h2>逐项进度 <span id="item-count"></span></h2>
        <div id="model-tabs"></div>
        <select id="more-filter" aria-label="更多筛选" hidden></select>
      </div>
      <div id="filters" role="group" aria-label="按状态筛选"></div>
      <div id="list-labels" hidden></div>
      <div id="grid"></div>
    </section>
    <section class="card" id="detail-panel" aria-label="逐项详情" tabindex="-1">
      <div class="card-head">
        <h2 id="detail-heading">详情</h2>
        <button id="note-toggle" type="button" hidden aria-expanded="false" aria-controls="note-panel">
          <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M5 3h10a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H9l-4 3v-3a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" stroke-linejoin="round"/><path d="M6 7h8M6 10h5"/></svg>
          <span id="note-label">提交反证</span>
        </button>
        <button id="back-to-list" type="button">返回列表 ↑</button>
      </div>
      <section id="note-panel" hidden aria-label="逐题反证">
        <div id="note-log"></div>
        <form id="note-form">
          <label id="note-heading" for="note-text">我实际看到的结果</label>
          <textarea id="note-text" rows="3" maxlength="2000" required placeholder="写下操作和实际结果。可粘贴截图，或注明原视频的秒数。"></textarea>
          <input id="note-file" type="file" accept="image/jpeg,image/png" hidden>
          <div id="note-attachment" hidden><img id="note-preview" alt="待提交截图"><button id="note-remove" type="button">移除截图</button></div>
          <div id="note-review" hidden><span id="note-changed"></span><button type="button" id="note-confirm">已核对新记录</button></div>
          <div id="note-actions">
            <button type="button" id="note-choose">＋ 添加截图</button>
            <span class="muted">仅本单可见，保留原分</span>
            <button id="note-submit" type="submit" class="primary">提交反证</button>
          </div>
          <p role="status" id="note-feedback"></p>
        </form>
      </section>
      <div id="detail">选择一项查看理由与证据</div>
    </section>
  </div>
  <section class="card">
    <h2>官方全量 / 重编 / 覆盖</h2>
    <div id="official"></div>
    <div id="checks"></div>
  </section>
  <section class="card">
    <h2>门闸</h2>
    <div id="gates"></div>
  </section>
  <section class="card">
    <h2>现场</h2>
    <div class="two-col">
      <div><h3>运行中进程</h3><div id="running"></div></div>
      <div><h3>日志 tail <span id="log-tail-meta" class="muted"></span></h3><pre id="log-tail"></pre></div>
    </div>
    <h3>最近产物</h3>
    <div id="recent-files"></div>
  </section>
</main>
<script>
const S = {data:null, selected:null, model:null, paused:false, fetchError:null, filter:"all"};
const $ = (id) => document.getElementById(id);
function clear(n){ while(n && n.firstChild) n.removeChild(n.firstChild); }
function txt(tag, text, cls){ const e=document.createElement(tag); if(cls) e.className=cls; e.textContent = text == null ? "" : String(text); return e; }
function link(label, href, cls){ const a=document.createElement("a"); a.textContent=label; a.href=href; a.target="_blank"; a.rel="noopener"; if(cls) a.className=cls; return a; }
function badge(text, cls){ return txt("span", text, "badge " + (cls || "")); }
function activeModel(d){ if(S.model && (d.models || []).includes(S.model)) return S.model; return (d.models || [])[0] || null; }
function tierLabel(t, present){ if(!present) return "—"; if(t === null || t === undefined) return "?"; return t + "档"; }
function tierCls(t, present){ if(!present) return "t-miss"; if(t === null || t === undefined) return "t-wait"; if(t <= 1) return "t-bad"; if(t === 2) return "t-mid"; return "t-good"; }
function fileUrl(d, file){ const rel = String(file).replace(/^\\/+/, ""); return "/" + d.workspace.name + "/" + rel.split("/").map(encodeURIComponent).join("/"); }
function arr(x){ return Array.isArray(x) ? x : []; }
let lastDetailKey = null, lastDetailSig = null;

function renderHardgate(d){
  const box = $("hardgate"); clear(box);
  const hg = d.gates && d.gates.hard_gate;
  if(!hg || !hg.items || !hg.items.length){ box.style.display = "none"; return; }
  box.style.display = "";
  if(hg.halt){
    box.appendChild(txt("div", "⛔ 硬门槛 " + hg.halt_items.join("、") + " 出现 0/1 档：应停止判档交付（R-4-03）", "alert alert-error"));
    return;
  }
  const m = activeModel(d);
  const tiers = (hg.by_model && m && hg.by_model[m]) || {};
  const parts = hg.items.map(id => id + "=" + (tiers[id] === null || tiers[id] === undefined ? "待判" : tiers[id] + "档"));
  const ok = hg.items.every(id => tiers[id] >= 2);
  const status = txt("div", d.review ? (ok ? "硬门槛已通过" : "硬门槛待核") : "硬门槛　"+parts.join(" · "), "hardgate-ok");
  status.title=parts.join(" · ");
  box.appendChild(status);
}

function renderAlerts(d){
  const box = $("alerts"); clear(box);
  let has = false;
  if(S.fetchError){ has = true; box.appendChild(txt("div", "拉取 /api/state 失败：" + S.fetchError, "alert alert-error")); }
  arr(d.alerts).forEach(a => {
    has = true;
    const row = document.createElement("div");
    row.className = "alert " + (a.severity === "error" ? "alert-error" : "alert-warn");
    row.appendChild(txt("strong", "[" + a.kind + "] "));
    row.appendChild(txt("span", a.message));
    if(a.file){
      row.appendChild(document.createTextNode(" "));
      row.appendChild(link("打开文件", fileUrl(d, a.file)));
    }
    box.appendChild(row);
  });
  box.hidden = !has;
}

function renderPlanAux(d){
  const box = $("plan-aux"); clear(box);
  const pl = d.pipeline && d.pipeline.plan;
  if(!pl || !pl.present) return;
  const det = document.createElement("details");
  det.appendChild(txt("summary", "PLAN 人工清单 " + (pl.done || 0) + "/" + (pl.total || 0) + "（辅助对照）"));
  const sat = arr(pl.unchecked_satisfied);
  arr(pl.items).forEach(it => {
    if(it.status === "done") return;
    const name = it.name || "";
    const star = sat.indexOf(name) >= 0;
    const row = document.createElement("div"); row.className = "plan-line";
    row.appendChild(txt("span", (star ? "* " : "○ ") + name, star ? "plan-star" : "muted"));
    det.appendChild(row);
  });
  if(sat.length) det.appendChild(txt("div", "* 自动阶段显示已满足但 PLAN 未勾（" + sat.length + " 项）", "muted"));
  box.appendChild(det);
}

function renderStages(d){
  const box = $("stages"); clear(box);
  const p = d.pipeline || {};
  if(p.source === "derived"){
    $("stages-meta").textContent = "自动推导 · " + (p.done || 0) + "/" + (p.total || 0);
    (p.items || []).forEach(it => {
      const row = document.createElement("div");
      row.className = "stage st-" + (it.status || "todo");
      let mark = "○";
      if(it.status === "done") mark = "✓";
      else if(it.status === "active") mark = "●";
      else if(it.status === "blocked") mark = "✗";
      row.appendChild(txt("span", mark, "mark"));
      row.appendChild(txt("span", it.name));
      if(it.detail) row.appendChild(txt("span", it.detail, "stage-detail"));
      box.appendChild(row);
    });
    const cur = p.current_stage;
    $("stages-notes").textContent = cur ? ("当前阶段：" + cur.name + (cur.detail ? " · " + cur.detail : "")) : "";
    renderPlanAux(d);
    return;
  }
  clear($("plan-aux"));
  const st = d.stages || {};
  let metaTxt = (st.source || "") + " · " + (st.done || 0) + "/" + (st.total || 0);
  if(st.current) metaTxt += " · 当前：" + st.current;
  $("stages-meta").textContent = metaTxt;
  (st.items || []).forEach(it => {
    const row = document.createElement("div");
    row.className = "stage st-" + (it.status || "todo");
    let mark = "○";
    if(it.status === "done") mark = "✓";
    else if(it.status === "active") mark = "●";
    else if(it.status === "blocked") mark = "✗";
    row.appendChild(txt("span", mark, "mark"));
    row.appendChild(txt("span", it.name + (it.note ? "（" + it.note + "）" : "")));
    box.appendChild(row);
  });
  $("stages-notes").textContent = [st.error ? "progress.json 错误：" + st.error : "", st.current ? "当前：" + st.current : "", st.notes ? "备注：" + st.notes : ""].filter(Boolean).join(" ｜ ");
}

function progressTitle(d){
  if(d.review && d.review.retest){
    const t=d.review.retest;
    return (t.mode==="history" ? "补证 " : "复测记录 ")+t.counted+"/"+t.total+" · "+reviewPhase(d.review);
  }
  if(d.review) return d.review.judged+"/"+d.rubric.count+" · "+d.review.phase;
  const p = d.pipeline || {};
  if(p.source === "derived" && p.chain){
    const c = p.chain;
    const cur = c.running && c.running.chain ? c.running.chain : null;
    if(c.total !== null && c.total !== undefined) return (c.completed || 0) + "/" + c.total + (cur ? " · " + cur : "");
    if(cur) return cur;
  }
  const cs = p.current_stage;
  return (p.source === "derived" && cs && cs.name) ? cs.name : "";
}

function fmtEta(sec){
  if(sec === null || sec === undefined) return "—";
  let s = Math.max(0, Number(sec));
  if(s < 60) return "约 " + Math.round(s) + " 秒";
  return "约 " + Math.round(s / 60) + " 分钟";
}

function addBar(box, label, value, total, cls){
  const row = document.createElement("div"); row.className = "glance-row";
  row.appendChild(txt("span", label + " " + value + "/" + total, "bar-label"));
  const bar = document.createElement("div"); bar.className = "bar";
  const fill = document.createElement("div"); fill.className = "bar-fill " + (cls || "");
  const pct = total > 0 ? Math.min(100, Math.round(value * 100 / total)) : 0;
  fill.style.width = pct + "%";
  bar.appendChild(fill);
  row.appendChild(bar);
  row.appendChild(txt("span", pct + "%", "bar-label"));
  box.appendChild(row);
}

function renderIssues(d){
  const box=$("issues"), problems=(d.review && d.review.issues) || [];
  const key=JSON.stringify(problems);
  if(box.dataset.key === key) return;
  clear(box);
  box.hidden = !problems.length;
  box.dataset.key = key;
  if(box.hidden) return;
  const heading=txt("summary");
  heading.append(txt("h2","核心问题"),badge(problems.length),txt("span",problems[0].text,"snippet"));
  const body=txt("div","","findings");
  box.append(heading,body);
  problems.forEach(problem => {
    const row=txt("div","","finding");
    row.appendChild(txt("div",problem.text));
    const actions=txt("div","","muted");
    const copy=txt("button","复制正文");
    copy.type="button";
    copy.addEventListener("click",async () => {
      try { await navigator.clipboard.writeText(problem.text); copy.textContent="已复制"; }
      catch {
        const range=document.createRange(); range.selectNodeContents(row.firstChild);
        const selection=window.getSelection(); selection.removeAllRanges(); selection.addRange(range);
        copy.textContent="已选中，请复制";
      }
    });
    actions.appendChild(copy);
    problem.ids.forEach(id => {
      const btn=txt("button",id+" 证据");
      btn.type="button";
      btn.addEventListener("click",() => openItem(id,true));
      actions.appendChild(btn);
    });
    actions.appendChild(txt("span", problem.origin));
    row.appendChild(actions);
    body.appendChild(row);
  });
}

function localTime(iso){
  return new Date(iso).toLocaleTimeString("zh-CN",{hour12:false});
}
function reviewPhase(r){
  if(r.user_control && !r.closed) return "用户手测中";
  if(r.closed && r.phase.startsWith("到点")) return "到点已交稿";
  if(r.closed && r.phase.startsWith("用户叫停")) return "用户叫停 · 已交稿";
  if(r.closed && r.phase.startsWith("已收尾")) return "已交稿";
  if(r.closed || !r.collect || !r.identity || r.gate_pending) return r.phase;
  if(!r.first_pass || !r.retest) return r.phase;
  if(r.pending.length) return "补缺与复测";
  if(r.retest.counted<r.retest.total) return "三档复测";
  return r.retest.mode==="recorded" ? "待核对原件" : "待核对三档依据";
}
function shortTitle(it){
  return String(it.title || it.dimension || it.id).split(/[：:]/)[0].trim() || it.id;
}
function statusMark(label,tag="span"){
  const review=S.data.review;
  const halted=review && (review.closed || !review.remaining || review.user_control);
  const mark=txt(tag,halted ? label.replace("进行中","未完结") : label,"state");
  mark.dataset.state=label;
  return mark;
}
function metric(parent,label,value,total,unit){
  const section=txt("div","","metric"), head=txt("div",label,"metric-top");
  const number=txt("div",value,"metric-number");
  if(total!=null) number.appendChild(txt("small","/ "+total));
  if(unit) number.appendChild(txt("span",unit,"unit"));
  section.append(head,number);
  parent.appendChild(section);
  return section;
}
function track(box,title,value,total,blocked=0){
  const bar=txt("div","","track");
  bar.setAttribute("role","progressbar");
  bar.setAttribute("aria-label",title);
  bar.setAttribute("aria-valuenow",value);
  bar.setAttribute("aria-valuemax",total || 1);
  for(const [count,cls] of [[value-blocked,""],[blocked,"blocked"]]){
    if(!count || !total) continue;
    const segment=txt("span","",cls);
    segment.style.width=count*100/total+"%";
    bar.appendChild(segment);
  }
  box.appendChild(bar);
}
function renderRetestMetric(parent,t){
  const old=t.mode==="history", c=t.counts;
  const box=metric(parent,"三档复测",t.counted,t.total,old?"项已补证":"项有结果");
  box.classList.add("focus");
  const remaining=t.total-t.counted;
  box.firstChild.appendChild(txt("span",old?"补证进度":remaining?"未完成 "+remaining+" 项":"记录齐备","muted"));
  track(box,old?"三档补证":"三档复测已有结果",t.counted,t.total,(c["受阻"]||0)+(c["推断"]||0));
  const legend=txt("div","","legend");
  for(const label of ["已补证","未见补证","待复测","进行中","待核实","通过","反例","前提失败","受阻","推断"]){
    if(!c[label]) continue;
    const b=statusMark(label+" "+c[label],"button");
    b.dataset.state=label;
    b.type="button";
    b.title="查看"+label+"的题目";
    b.dataset.filter=old ? (label==="已补证"?"recorded":"open") : "state-"+label;
    b.addEventListener("click",()=>selectFilter(b.dataset.filter,true));
    legend.appendChild(b);
  }
  box.appendChild(legend);
  let tip=old?"按首轮后新增实测和原件统计，三档结论仍需核实。":"";
  const limited=["受阻","推断"].filter(k=>c[k]).join("和");
  if(limited) tip=limited+"计入复测结果，不计入通过。";
  if(c["待核实"]) tip="待核实的记录暂未计入结果。"+tip;
  if(tip) box.appendChild(txt("div",tip,"metric-note"));
}
function openItem(id,reset=false){
  if(reset) S.filter="all";
  S.selected=id;
  render();
  const panel=$("detail-panel");
  if(matchMedia("(max-width:850px)").matches || panel.getBoundingClientRect().top<64){
    panel.scrollIntoView({block:"start"});
    panel.focus({preventScroll:true});
  }
}
function renderActivityStrip(d){
  const r=d.review, t=r.retest, strip=$("activity-strip");
  clear(strip);
  const rows=d.records[activeModel(d)].items;
  const active=t && !r.closed && !r.user_control && r.collect>0 && t.counts["进行中"];
  if(t && (active || t.recent.length)){
    const events=active ? Object.keys(rows).filter(id=>rows[id].retest?.status==="进行中")
      .map(id=>({id,at:rows[id].retest.at})).sort((a,b)=>String(b.at||"").localeCompare(a.at||"")) : t.recent;
    strip.appendChild(txt("span",active?"进行中":t.mode==="history"?"最近补证":"最近复测"));
    events.slice(0,3).forEach(({id,at},i)=>{
      const it=d.rubric.items.find(x=>x.id===id);
      const b=txt("button",id+" "+shortTitle(it),"text-link"+(i?" older":""));
      if(at) b.prepend(txt("time",localTime(at)));
      if(active) b.appendChild(txt("span"," · "+arr(rows[id].tier3.checks).length+" 条记录"));
      b.title=it.title+" · "+rows[id].retest.status;
      b.addEventListener("click",()=>openItem(id,true));
      strip.appendChild(b);
    });
  } else if(r.latest){
    const z=r.latest;
    const change=z.previous!=null && z.tier!==z.previous ? z.previous+" → " : "";
    const b=txt("button",z.id+"  "+change+(z.tier==null?"":z.tier+" 档"),"text-link");
    b.addEventListener("click",()=>openItem(z.id,true));
    strip.append(txt("span","最近更新"),b,txt("span",z.kind+" · "+localTime(z.at)));
  } else {
    strip.appendChild(txt("span","最近保存  "+localTime(r.updated)));
  }
}
function durationLabel(sec){
  if(sec==null) return "未计时";
  const min=Math.floor(sec/60), rest=sec%60;
  return (min?min+"分":"")+(rest || !min?rest+"秒":"");
}
function taskTiming(d){
  const t=d.review.task_time, strip=$("task-strip");
  strip.hidden=!t;
  if(!t) return;
  if(!t.items){strip.textContent=t.warning||"逐题用时待核";strip.dataset.key="";return;}
  const id=t.active, row=t.items[id], note=t.warning||(!t.paused && t.pressure?"未完成题的未用预估超过剩余时间，请留意整体覆盖。":"");
  const key=JSON.stringify([id,row?.zone,t.paused,t.ended,t.finished,t.finished_timed,t.finished_late,t.finished_in_budget,t.finished_in_buffer,t.overdue,note,t.estimate_s]);
  if(strip.dataset.key!==key){
    clear(strip);
    strip.dataset.key=key;
    if(row){
      const it=d.rubric.items.find(x=>x.id===id);
      const jump=txt("button","当前  "+id+"  "+shortTitle(it),"text-link");
      jump.addEventListener("click",()=>openItem(id,true));
      const zone=txt("span","","task-zone");
      zone.dataset.zone=row.zone;
      strip.append(jump,txt("span","","tick"),zone);
    }else{
      strip.appendChild(txt("span",t.ended?"逐题计时已结束":t.paused?"用户接管 · 计时已暂停":"暂无计时任务"));
    }
    const total=t.observe_only?"单题预估仅用于风险观察，交稿时间不变":
      "预估合计 "+durationLabel(t.estimate_s)+(t.finished?"  ·  完成 "+t.finished+" 项  ·  按时 "+t.finished_in_budget+"  ·  缓冲内 "+t.finished_in_buffer+"  ·  超时 "+t.finished_late+(t.finished>t.finished_timed?"  ·  未计时 "+(t.finished-t.finished_timed):""):"");
    strip.appendChild(txt("span",total,"time-total"));
    if(t.overdue.length){
      const late=txt("button",t.observe_only?"查看超预估项":"查看超时项","text-link");
      late.title=t.observe_only?t.overdue.join("、"):"已完成且超时 "+t.finished_late+" 项。含未完成的超时题号 "+t.overdue.join("、");
      late.addEventListener("click",()=>selectFilter("overdue",true));
      strip.appendChild(late);
    }
    if(note) strip.appendChild(txt("span",note,"time-alert"));
  }
  if(row){
    strip.querySelector(".tick").textContent="已用 "+durationLabel(row.used_s)+" / 预计 "+durationLabel(row.estimate_s)+(t.observe_only?"":" · 宽限至 "+durationLabel(row.limit_s));
    strip.querySelector(".task-zone").textContent=row.over_s?(t.observe_only?"超预估 ":"超时 ")+durationLabel(row.over_s):row.zone;
  }
  $("grid").querySelectorAll(".item-row").forEach(b=>{
    const r=t.items[b.dataset.rid], el=b.querySelector(".task-sub");
    if(!r || !el) return;
    el.dataset.active=String(b.dataset.rid===id);
    el.dataset.zone=r.zone;
    const timing=(r.used_s==null?"":durationLabel(r.used_s)+" / ")+"预计 "+durationLabel(r.estimate_s);
    const suffix=(r.used_s==null?(r.finished?"未计时":""):r.zone==="预算内"?(r.finished?"按时":r.status):r.zone);
    const label=timing+(suffix?" · "+suffix:"");
    if(el.textContent!==label) el.textContent=label;
    el.title=r.status+" · "+r.source+(t.observe_only?"":" · 宽限至 "+durationLabel(r.limit_s));
  });
  const box=$("task-detail");
  if(!box) return;
  const r=t.items[box.dataset.rid];
  box.hidden=!r;
  if(!r) return;
  const sig=JSON.stringify(r);
  if(box.dataset.key===sig) return;
  box.dataset.key=sig;
  clear(box);
  const line=txt("div","","task-info-line");
  const budget=txt("span",r.source+" "+durationLabel(r.estimate_s));
  const guard=txt("span","宽限至 "+durationLabel(r.limit_s));
  line.append(txt("b",r.status),budget);
  if(!t.observe_only) line.append(guard);
  if(r.used_s!=null){
    const zone=txt("span",r.over_s?(t.observe_only?"超预估 ":"超时 ")+durationLabel(r.over_s):r.zone,"task-zone");
    zone.dataset.zone=r.zone;
    line.append(txt("span","累计 "+durationLabel(r.used_s)),zone);
  }else if(r.finished || t.ended) line.append(txt("span","未计时"));
  const meter=txt("div","","task-meter");
  meter.setAttribute("aria-hidden","true");
  meter.dataset.zone=r.zone;
  const pct=r.estimate_s*100/r.limit_s;
  const safe=txt("div","","safe"),spent=txt("div","","spent"),target=txt("div","","target");
  safe.style.width=(100-pct)+"%";
  spent.style.width=Math.min(100,100*(r.used_s||0)/r.limit_s)+"%";
  target.style.left=pct+"%";
  meter.append(safe,spent,target);
  const foot=r.visits?"累计 "+r.visits+" 段，含现场等待。共用动作只计入主任务。":
    r.finished||t.ended?"无独立计时起点，共用动作可能已计入其他任务。":"主任务开始后计时，切题暂停，返场累加。";
  box.append(line,meter,txt("div",foot+(t.observe_only?"":" 缓冲不延长总时限。")));
}
function renderReview(d){
  const r=d.review, t=r.retest;
  $("phase").textContent=reviewPhase(r);
  $("phase").dataset.tone=r.user_control || d.gates.hard_gate.halt ? "warn" : r.closed ? "idle" : "";
  $("task-info").textContent=[d.workspace.path.split("/").slice(-2,-1)[0],r.serial,r.identity?"已绑定":"待核验"].filter(Boolean).join("  ·  ");
  const running=r.remaining>0;
  $("clock").classList.toggle("urgent",running && r.remaining<600);
  $("time-label").textContent=running ? "剩余时间 · "+localTime(r.deadline).slice(0,5)+" 截止" : "最近保存";
  $("time-value").textContent=running ? new Date(r.remaining*1000).toISOString().slice(11,19) : localTime(r.updated);
  // A clock tick shouldn't remove focused buttons or a user's selection.
  const metrics=$("metrics");
  const key=JSON.stringify({...r,task_time:undefined,remaining:running,collect:!!r.collect});
  if(metrics.dataset.key!==key){
    clear(metrics);
    metrics.classList.toggle("pair",!t);
    const first=metric(metrics,"逐项判档",r.judged,d.rubric.count,"项已判");
    track(first,"已判档",r.judged,d.rubric.count);
    const vp=r.verification?.progress;
    if(vp){
      first.appendChild(txt("div",vp.known ?
        "已关联 "+vp.linked+" 项　助手已核 "+vp.reviewed+" 项　有缺口 "+vp.gaps+" 项" :
        "核证待核 · "+vp.entry,vp.known?"stat-line":"warn-text"));
      if(vp.known) first.appendChild(txt("div","共 "+vp.conditions+" 条条件 · "+vp.open+" 条待处理记录 · "+vp.due+" 条待助手核实","metric-note"));
    } else if(r.visual){
      const v=r.visual;
      first.appendChild(txt("div","业务截图 "+v.images.length+" 项　连续视频 "+v.recordings.length+" 项　待核画面 "+v.review_needed.length+" 项","stat-line"));
    }
    first.appendChild(txt("div",[
      r.business_total?"业务项 "+r.business_judged+" / "+r.business_total:"",
      "未判 "+r.pending.length
    ].filter(Boolean).join("　"),"stat-line"));
    if(t) renderRetestMetric(metrics,t);
    const score=metric(metrics,r.revised_score?"人工复核后":r.kinds?"加权初评":"判档缺口",
                       r.kinds?r.revised_score||r.score||"—":r.gaps);
    if(r.kinds){
      const line=txt("div","","stat-line");
      for(const label of ["完整实测","实测＋推测","纯推测"]){
        const part=txt("span",label+" ");
        part.appendChild(txt("b",r.kinds[label]||0));
        line.appendChild(part);
      }
      score.appendChild(line);
    }
    if(r.score_range && (r.unjudged?.length || r.provisional?.length)){
      if(r.assessed_contribution) score.appendChild(txt("div","初评已判项贡献 "+r.assessed_contribution,"stat-line"));
      score.appendChild(txt("div","初评可能区间 "+r.score_range.join(" – "),"stat-line"));
      score.appendChild(txt("div","高档未知 "+(r.provisional?.length||0)+" 项 · 未判不计零","metric-note"));
    }
    if(r.revised_score) score.appendChild(txt("div","初评 "+(r.score||"—")+" · 人工定档 "+r.human_count+" 项","metric-note"));
    renderActivityStrip(d);
    const meta=$("review-meta"); clear(meta);
    const add=s=>meta.appendChild(txt("div",s));
    add("截止 "+localTime(r.deadline)+"　最近保存 "+localTime(r.updated)+"　已记缺口 "+r.gaps+"　未记录 "+r.unrecorded);
    if(!r.kinds) add("停止取证 "+localTime(r.capture_end));
    if(r.judge) add("评分指派　OpenCode / "+r.judge);
    if(r.latest) add("最近更新　"+r.latest.id+" · "+r.latest.kind+" · "+localTime(r.latest.at));
    if(r.last) add("最近命令　"+r.last.node+" · "+Math.round(r.last.seconds)+" 秒 · 退出码 "+r.last.exit);
    if(r.depth_pilot){
      const ids=r.depth_pilot.candidates;
      add("试用 · 三档复测候选　"+(ids.length?ids.join("、"):"暂无"));
    }
    if(r.hint) add(r.hint);
    if(r.note) add(r.note);
    if(r.tier3_guide) meta.appendChild(link("逐题复查操作表 ↗",fileUrl(d,"review/tier3-plan.md")));
    metrics.dataset.key=key;
  }
  metrics.querySelectorAll(".legend button").forEach(b=>b.setAttribute("aria-pressed",S.filter===b.dataset.filter));
}

function renderGlance(d){
  $("overview").hidden=!d.review;
  $("standard-overview").hidden=!!d.review;
  if(d.review) return renderReview(d);
  const curBox = $("glance-current"); clear(curBox);
  const chainBox = $("glance-chain"); clear(chainBox);
  const barsBox = $("glance-bars"); clear(barsBox);
  const p = d.pipeline || {};
  const models = d.models || [];
  const m = activeModel(d);
  const ip = (d.items_progress && m && d.items_progress[m]) || null;
  const rm = m && d.records && d.records[m] && d.records[m].summary;
  if(rm && rm.business_total) addBar(barsBox,"业务项已判",rm.business_judged,rm.business_total);
  if(p.source === "derived"){
    const cs = p.current_stage;
    curBox.textContent = cs ? ("当前阶段：" + cs.name + (cs.detail ? " · " + cs.detail : "")) : "当前阶段：—";
    const c = p.chain;
    if(c){
      const total = c.total === null || c.total === undefined ? null : c.total;
      const done = c.completed || 0;
      const row = document.createElement("div"); row.className = "glance-row";
      row.appendChild(txt("span", "全链 " + done + "/" + (total === null ? "?" : total), "bar-label"));
      const bar = document.createElement("div"); bar.className = "bar";
      const fill = document.createElement("div"); fill.className = "bar-fill";
      fill.style.width = (total ? Math.min(100, Math.round(done * 100 / total)) : 0) + "%";
      bar.appendChild(fill); row.appendChild(bar);
      chainBox.appendChild(row);
      if(c.running){
        chainBox.appendChild(txt("div", "正在跑：" + c.running.chain + (c.running.script ? "（" + c.running.script + "）" : "") + " · 已运行 " + (c.running.elapsed || "—"), "muted"));
      }
      $("glance-eta").textContent = c.failed ? "已阻塞 · 请核对失败步骤" : "预计剩余 " + fmtEta(c.eta_sec);
    } else {
      $("glance-eta").textContent = "预计剩余 —";
    }
    const total = ip ? ip.total : ((d.rubric && d.rubric.count) || 0);
    if(ip){
      const has = ip.has_probe_result || 0;
      const judged = (ip.counts && ip.counts.judged) || 0;
      addBar(barsBox, "已出探针结果", has, total, "probe");
      addBar(barsBox, "已判档", judged, total, "");
      barsBox.appendChild(txt("div", "已出探针结果 " + has + "/" + total + "（部分结果 " + (ip.partial_count || 0) + "） · 已判档 " + judged + "/" + total, "muted"));
    } else {
      barsBox.appendChild(txt("div", "已出探针结果 — · 已判档 " + (rm ? rm.judged + "/" + rm.total : "—"), "muted"));
    }
    return;
  }
  const st = d.stages || {};
  const active = (st.items || []).find(x => x.status === "active");
  curBox.textContent = "当前阶段：" + (active ? active.name : ((st.source || "artifacts") + " " + (st.done || 0) + "/" + (st.total || 0)));
  $("glance-eta").textContent = "预计剩余 —";
  barsBox.appendChild(txt("div", "已出探针结果 — · 已判档 " + (rm ? rm.judged + "/" + rm.total : "—"), "muted"));
}

function officialStatCls(offs){
  if(offs.some(o => o && o.error)) return "t-bad-text";
  if(offs.some(o => o && (arr(o.failures).length || o.failure))) return "warn-text";
  return "";
}

function renderSummary(d){
  const box = $("summary"); clear(box);
  const add = (label, value, cls) => {
    const w = document.createElement("div"); w.className = "stat";
    w.appendChild(txt("div", label, "stat-label"));
    w.appendChild(txt("div", value, "stat-value " + (cls || "")));
    box.appendChild(w);
  };
  const rb = d.rubric || {};
  add("Rubric", rb.error ? ("错误：" + rb.error) : ((rb.count || 0) + " 项 · " + (rb.count ? String(rb.sha256 || "").slice(0, 12) : "未发现")), rb.error ? "t-bad-text" : "");
  const models = d.models || [];
  add("模型", models.length ? models.join(" / ") : "—");
  const recParts = [];
  models.forEach(m => { const sm = d.records[m] && d.records[m].summary; if(sm) recParts.push(m + " " + sm.with_record + "/" + sm.total); });
  add("记录", recParts.length ? recParts.join(" · ") : "—");
  const offs = models.filter(m => d.official[m] && (d.official[m].groups || (d.official[m].reward !== null && d.official[m].reward !== undefined) || arr(d.official[m].failures).length || d.official[m].failure || d.official[m].error));
  if(offs.length){
    const parts = offs.map(m => {
      const o = d.official[m];
      const g = o.groups ? Object.values(o.groups) : [];
      const gs = g.length ? " " + g.filter(Boolean).length + "/" + g.length : "";
      const rw = (o.reward !== null && o.reward !== undefined) ? " reward " + o.reward : "";
      const er = o.error ? " 解析错误" : "";
      return m + gs + rw + er;
    });
    add("官方全量", parts.join(" · "), officialStatCls(offs));
  } else {
    add("官方全量", "未发现");
  }
  const gates = (d.gates && d.gates.files) || [];
  add("门闸", gates.length ? gates.map(g => g.file.replace("gate-", "").replace(".json", "") + " " + (g.passed === true ? "✓" : g.passed === false ? "✗" : "?")).join(" · ") : "未跑");
  add("报告", d.report && d.report.name ? d.report.name : "未生成");
}

function renderTabs(d){
  const box = $("model-tabs"); clear(box);
  (d.models || []).forEach(m => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = m;
    b.className = "tab" + (m === activeModel(d) ? " active" : "");
    b.addEventListener("click", () => { S.model = m; render(); });
    box.appendChild(b);
  });
}

function itemProbeState(r){
  if(!r) return "pending";
  if(r.probe_state) return r.probe_state;
  return Number.isInteger(r.tier) ? "judged" : "pending";
}

function filterMatch(key, it, r, derived){
  const st = itemProbeState(r);
  if(key==="overdue") return arr(S.data.review?.task_time?.overdue).includes(it.id);
  if(key==="buffer") return arr(S.data.review?.task_time?.buffer).includes(it.id);
  if(key==="objections") return hasPendingNote(it.id);
  if(key==="discussed") return itemNotes(it.id).length>0;
  if(key==="retest") return !!r.retest;
  if(key==="open") return !!(r.retest && r.retest.pending);
  if(key==="recorded") return !!(r.retest && !r.retest.pending);
  if(key==="linked") return r.evidence_state?.linked===true;
  if(key==="reviewed") return r.evidence_state?.reviewed===true;
  if(key==="evidenceGap") return !!r.evidence_state?.gaps?.length;
  if(key.startsWith("state-")) return !!(r.retest && r.retest.status===key.slice(6));
  if(key === "hard") return !!it.hard_gate;
  if(key === "infer") return !!r.inferred;
  if(key === "timed") return !!r.script_first;
  if(key === "revisit") return !!r.revisit;
  if(key === "gap" || key === "unrecorded" || key === "scored") return st === (key === "scored" ? "judged" : key);
  if(key === "running") return st === "probing";
  if(key === "waiting") return st === "partial" || st === "probe_ready";
  if(key === "judged") return st === "judged";
  if(key === "flag") return arr(r && r.flags).length > 0 || arr(r && r.untested).length > 0;
  return true;
}

function selectFilter(key,jump=false){
  const d=S.data;
  S.filter=key;
  const items=d.records[activeModel(d)].items;
  const matches=d.rubric.items.filter(it=>filterMatch(key,it,items[it.id]));
  if(!matches.some(it=>it.id===S.selected)) S.selected=matches.length ? matches[0].id : null;
  $("grid").scrollTop=0;
  render();
  if(jump && $("items-panel").getBoundingClientRect().top>innerHeight*.5){
    $("items-panel").scrollIntoView({block:"start"});
  }
}

function renderReviewFilters(d){
  const box=$("filters"), more=$("more-filter"), t=d.review.retest, old=t && t.mode==="history";
  const rec=d.records[activeModel(d)].items;
  const chips=[["all","全部"]];
  const choices=[["hard","硬门槛"],["scored","已判"],["infer","含推测"],["gap","已记缺口"],["unrecorded","未记录"]];
  if(t){
    chips.push(["open",old?"未见补证":"未完成"],["recorded",old?"已补证":"有结果"]);
    choices.unshift(["retest","复测范围"]);
    if(!old){
      const labels=new Set(Object.keys(t.counts));
      if(S.filter.startsWith("state-")) labels.add(S.filter.slice(6));
      labels.forEach(label=>choices.push(["state-"+label,statusMark(label).textContent]));
    }
  } else chips.push(...choices.splice(2,2));
  if(d.discussion && d.discussion.entries.length){
    chips.push(["objections","反证待核"]);
    choices.unshift(["discussed","全部反证"]);
  }
  if(d.review.verification?.progress?.known) choices.push(["linked","证据已关联"],["reviewed","助手已核"],["evidenceGap","核证有缺口"]);
  if(d.review.task_time?.observe_only) choices.push(["overdue","超出预估"]);
  else if(d.review.task_time?.items) choices.push(["overdue","超出宽限"],["buffer","缓冲内"]);
  if(d.review.depth_pilot) choices.push(["timed","时机敏感"],["revisit","三档复测候选"]);
  const options=[...chips,...choices].map(([key,label])=>[key,label,d.rubric.items.filter(it=>filterMatch(key,it,rec[it.id])).length]);
  if(!options.some(([key])=>key===S.filter)) S.filter="all";
  const signature=JSON.stringify([S.filter,options]);
  if(box.dataset.key===signature) return;
  const focused=box.contains(document.activeElement) && document.activeElement.dataset.filter;
  clear(box); clear(more);
  more.appendChild(new Option("更多筛选","all"));
  options.forEach(([key,label,count],i)=>{
    if(i>=chips.length){
      more.appendChild(new Option(label+"  "+count,key));
      return;
    }
    const b=txt("button",label+"  "+count,"chip"+(S.filter===key?" active":""));
    b.type="button"; b.dataset.filter=key;
    b.setAttribute("aria-pressed",S.filter===key);
    b.addEventListener("click",()=>selectFilter(key));
    box.appendChild(b);
    if(focused===key) b.focus({preventScroll:true});
  });
  more.value=choices.some(([key])=>key===S.filter)?S.filter:"all";
  more.classList.toggle("on",more.value!=="all");
  box.dataset.key=signature;
}

function renderFilters(d){
  if(d.review) return renderReviewFilters(d);
  const box = $("filters"); clear(box);
  delete box.dataset.key;
  const rb = d.rubric || {};
  if(!rb.items || !rb.items.length) return;
  const m = activeModel(d);
  const rec = (m && d.records[m]) ? d.records[m].items : {};
  const ip = (m && d.items_progress && d.items_progress[m]) || null;
  const derived = !!(d.pipeline && d.pipeline.source === "derived" && ip && ip.plan_mapped);
  const defs = [["all", "全部"], ["hard", "硬门槛"], ["running", "进行中"], ["waiting", "待判"], ["judged", "已判"], ["flag", "有旗标"]];
  defs.forEach(pair => {
    const key = pair[0];
    const items = rb.items || [];
    let count = 0;
    items.forEach(it => {
      const r = rec[it.id] || {present:false};
      if(filterMatch(key, it, r, derived)) count++;
    });
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (S.filter === key ? " active" : "");
    b.textContent = pair[1] + " " + count;
    b.addEventListener("click", () => { S.filter = key; renderFilters(d); renderGrid(d); });
    box.appendChild(b);
  });
}

function grade(r){
  const manual=r.human_tier!=null, tier=manual?r.human_tier:r.tier;
  const label=manual?"人工 "+tier:tier==null?(r.present?"待核":"—"):tier+" 档";
  return txt("span",label,"grade "+tierCls(tier,manual||r.present)+(manual?" human":""));
}
function renderReviewList(d){
  const box=$("grid"), head=$("list-labels"), t=d.review.retest;
  const rec=d.records[activeModel(d)].items;
  const items=d.rubric.items.filter(it=>filterMatch(S.filter,it,rec[it.id]));
  // Update in place so selection, focus and list scrolling survive polling.
  const inactive=d.review.closed || !d.review.remaining || d.review.user_control;
  const signature=JSON.stringify([S.filter,!!t,!!d.review.task_time?.items,inactive,items.map(it=>{
    const r=rec[it.id];
    return [it.id,it.title,it.dimension,it.hard_gate,r.present,r.tier,r.human_tier,r.basis,r.retest && r.retest.status,r.evidence_state,hasPendingNote(it.id)];
  })]);
  const selectedChanged=box.dataset.selected!==S.selected;
  if(box.dataset.key!==signature){
    const y=box.scrollTop, focused=document.activeElement.dataset.rid;
    clear(head); clear(box);
    $("items-panel").classList.toggle("no-retest",!t);
    $("item-count").textContent=items.length;
    for(const title of ["编号","测评项","档位",t?"三档复测":"依据"]) head.appendChild(txt("span",title));
    for(const it of items){
      const r=rec[it.id], b=txt("button","","item-row");
      b.type="button"; b.dataset.rid=it.id;
      b.title=[it.title,r.basis,it.hard_gate?"硬门槛":""].filter(Boolean).join(" · ");
      if(hasPendingNote(it.id)){
        b.classList.add("has-note");
        b.title+=" · 反证待核";
        b.setAttribute("aria-label",it.id+" "+b.title);
      }
      const label=txt("span","","task-label");
      label.appendChild(txt("span",shortTitle(it),"item-name"));
      const check=r.evidence_state;
      if(check){
        const stage=check.reviewed?"助手已核":check.linked?"已关联":"待关联";
        const note=stage+(check.gaps.length?" · "+check.gaps.length+" 条待核":"");
        label.appendChild(txt("span",note,"muted"));
        b.title+=" · "+note;
      }
      if(d.review.task_time?.items) label.appendChild(txt("span","","task-sub"));
      b.append(txt("span",it.id,"rid"),label,grade(r));
      b.appendChild(r.retest ? statusMark(r.retest.status) : txt("span",t?"—":r.basis||"—","muted"));
      b.addEventListener("click",()=>openItem(it.id));
      box.appendChild(b);
      if(focused===it.id) b.focus({preventScroll:true});
    }
    if(!items.length) box.appendChild(txt("div","暂无符合条件的题目","muted"));
    box.scrollTop=y;
    box.dataset.key=signature;
  } else if(!selectedChanged) return;
  box.dataset.selected=S.selected;
  box.querySelectorAll(".item-row").forEach(b=>{
    const selected=b.dataset.rid===S.selected;
    b.classList.toggle("selected",selected);
    b.setAttribute("aria-pressed",selected);
    if(selected && selectedChanged){
      const list=box.getBoundingClientRect(), row=b.getBoundingClientRect();
      if(row.top<list.top || row.bottom>list.bottom) box.scrollTop+=row.top-list.top-(list.height-row.height)/2;
    }
  });
}

function renderGrid(d){
  if(d.review) return renderReviewList(d);
  const box = $("grid"); clear(box);
  delete box.dataset.key; delete box.dataset.selected;
  const rb = d.rubric || {};
  if(!rb.items || !rb.items.length){
    box.appendChild(txt("div", rb.error ? ("Rubric 读取失败：" + rb.error) : "尚无 rubric 条目", "muted"));
    return;
  }
  const m = activeModel(d);
  const rec = (m && d.records[m]) ? d.records[m].items : {};
  const ip = (m && d.items_progress && d.items_progress[m]) || null;
  const derived = !!(d.pipeline && d.pipeline.source === "derived" && ip && ip.plan_mapped);
  let shown = 0;
  rb.items.forEach(it => {
    const r = rec[it.id] || {present:false, tier:null, flags:[], artifacts:[], untested:[],
                             probe_state:"pending", probe_done:0, probe_total:0, probes:[], planned_evidence:[]};
    if(!filterMatch(S.filter, it, r, derived)) return;
    shown++;
    const st = itemProbeState(r);
    let stateCls = "t-miss", mainTxt = tierLabel(r.tier, r.present), subTxt = r.present ? ("证据 " + arr(r.artifacts).filter(a => a.exists).length) : "未记录";
    if(r.present){
      stateCls = tierCls(r.tier, r.present);
    } else if(derived) {
      if(st === "probing"){ stateCls = "t-probing"; mainTxt = "探针中"; }
      else if(st === "partial"){ stateCls = "t-partial"; mainTxt = "部分 " + (r.probe_done || 0) + "/" + (r.probe_total || 0); }
      else if(st === "probe_ready"){ stateCls = "t-ready"; mainTxt = "待判档"; }
      else { stateCls = "t-miss"; mainTxt = "待跑"; }
      subTxt = r.probe_total ? ("探针 " + (r.probe_done || 0) + "/" + r.probe_total) : "未记录";
    }
    if(d.review && st === "gap"){ mainTxt = "待核"; subTxt = "已记缺口"; }
    if(d.review && st === "judged" && r.basis) subTxt = r.basis;
    if(d.review && r.human_tier != null) subTxt = "人工定档 "+r.human_tier;
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "cell " + stateCls + (it.hard_gate ? " hard" : "") + (S.selected === it.id ? " selected" : "");
    cell.appendChild(txt("div", it.id + (it.hard_gate ? " ·硬" : ""), "cell-id"));
    cell.appendChild(txt("div", mainTxt, "cell-tier"));
    cell.appendChild(txt("div", subTxt, "cell-sub"));
    if(arr(r.flags).length || arr(r.untested).length) cell.appendChild(txt("div", "⚠", "cell-flag"));
    cell.title = it.title || "";
    cell.addEventListener("click", () => { S.selected = it.id; render(); });
    box.appendChild(cell);
  });
  if(!shown) box.appendChild(txt("div", "当前筛选下无条目", "muted"));
}

function evidenceGrid(arts){
  const grid = document.createElement("div"); grid.className = "evidence";
  arts.forEach(a => {
    const wrap = document.createElement("div");
    wrap.className = a.media && a.featured ? "ev ev-main" : "ev";
    if(a.caption) wrap.appendChild(txt("div",(a.media ? "▶ "+a.media+" · " : "")+a.caption,"reason"));
    const kind = String(a.kind || "").toLowerCase();
    if(a.url && ["png", "jpg", "jpeg", "webp", "gif"].includes(kind)){
      const img = document.createElement("img"); img.src = a.url; img.alt = a.caption || a.kind || "image"; img.loading = "lazy"; img.className = "ev-img";
      const zoom=link("", a.url); zoom.appendChild(img);
      wrap.appendChild(zoom); wrap.appendChild(link("原图 ↗", a.url));
    } else if(a.url && (a.media || ["mp4", "webm"].includes(kind))){
      const v = document.createElement("video"); v.src = a.url; v.controls = true; v.preload = a.featured === false ? "none" : "metadata"; v.className = "ev-vid";
      if(a.locations?.length){
        const jump=sec=>{v.pause();v.currentTime=sec;};
        v.addEventListener("loadedmetadata",()=>jump(a.locations[0].interval[0]),{once:true});
        for(const loc of a.locations){
          const b=txt("button",loc.tasks.join(" / ")+"　"+loc.interval.join("–")+" 秒","path");
          b.type="button"; b.title=loc.at;
          b.addEventListener("click",()=>jump(loc.interval[0]));
          wrap.appendChild(b);
        }
      }
      wrap.appendChild(v); wrap.appendChild(document.createElement("br")); wrap.appendChild(link("打开视频 ↗", a.url));
    } else if(a.url){
      wrap.appendChild(link(a.kind + " 文件 ↗", a.url));
    } else {
      wrap.appendChild(txt("span", (a.kind || "file") + "（静态根外或不存在）"));
    }
    if(a.local_path){
      wrap.appendChild(pathButton(a.local_path,"复制访达路径"));
    } else {
      wrap.appendChild(txt("div", (a.exists ? "" : "缺失 · ") + (a.path || ""), "ev-path"));
    }
    grid.appendChild(wrap);
  });
  return grid;
}

function pathButton(path, label){
  const copy=txt("button",label,"ev-copy");
  copy.type="button"; copy.title=path;
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(path); copy.textContent="已复制"; }
    catch { copy.replaceWith(txt("div",path,"ev-path")); }
  });
  return copy;
}

function showEvidence(box, arts){
  if(!arts.length) return;
  const main = arts.filter(a => a.featured !== false), rest = arts.filter(a => a.featured === false);
  box.appendChild(txt("h4", "关键证据"));
  box.appendChild(evidenceGrid(main));
  if(!rest.length) return;
  const more = document.createElement("details"); more.className = "ev-more";
  more.appendChild(txt("summary", "其余 " + rest.length + " 份原件"));
  more.addEventListener("toggle", () => {
    if(more.open && more.childElementCount === 1) more.appendChild(evidenceGrid(rest));
    if(!more.open) more.querySelectorAll("video").forEach(v => v.pause());
  });
  box.appendChild(more);
}

function showRetest(box,it,r){
  const x=r.retest, plan=r.tier3_plan, trial=r.tier3;
  if(!x) return;
  const panel=txt("section","","retest-block"), title=txt("div","","detail-status");
  title.append(txt("strong","三档复测"),statusMark(x.status));
  if(x.previous!=null && r.tier!=null){
    title.appendChild(txt("span",r.tier===x.previous?"维持 "+r.tier+" 档":x.previous+" → "+r.tier+" 档","muted"));
  }
  if(x.at) title.appendChild(txt("time",localTime(x.at),"muted"));
  panel.appendChild(title);
  if(x.reason) panel.appendChild(txt("p","待核实原因　"+x.reason,"warn-text"));
  const original=(name,label)=>{
    const a=arr(r.artifacts).find(a=>a.path===name);
    return a && a.url ? link(label+" ↗",a.url) : txt("span",label+" · 原件缺失","warn-text");
  };
  if(it.anchors && it.anchors["3"]) panel.appendChild(txt("p","三档要求　"+it.anchors["3"]));
  if(plan){
    const checks=arr(trial && trial.checks);
    const times=plan.rounds || 1;
    const runs=cs=>new Set(cs.map(c=>c.round).filter(n=>Number.isInteger(n) && n>0)).size;
    const tally=cs=>times>1 ? (runs(cs) ? runs(cs)+"/"+times+" 轮" : cs.length+" 条记录，要求 "+times+" 轮")
                           : (cs.length ? "已有记录" : "待测");
    const count=arr(plan.targets).length ? (plan.min_targets?"至少 "+plan.min_targets+" 类　":"")+plan.targets.map(target=>{
      return target+" "+tally(checks.filter(c=>c.target===target));
    }).join("　") : "已记 "+checks.length+" 条"+(times>1?" · "+tally(checks):"");
    panel.appendChild(txt("div",arr(plan.types).join("、")+"　"+count,"case-meta"));
    if(!trial && plan.method) panel.appendChild(txt("p","复测方法　"+plan.method,"muted"));
    if(trial){
      panel.appendChild(txt("p","已试动作　"+trial.action));
      if(trial.reason) panel.append(txt("p","受阻原因　"+trial.reason,"warn-text"),txt("p","下一步　"+trial.next));
      if(trial.proof){
        const p=trial.proof, proof=txt("p","推断依据　"+p.rule+"　");
        proof.appendChild(original(p.file,"源码第 "+arr(p.lines).join("–")+" 行"));
        panel.appendChild(proof);
      }
      const list=txt("ol","","checks");
      checks.forEach(c=>{
        const row=txt("li");
        row.append(original(c.file,[c.target,c.round?"第 "+c.round+" 轮":"",c.at].filter(Boolean).join(" · ")),txt("span","　"+c.result));
        if(c.order) row.appendChild(txt("div","事件顺序　"+c.order.join(" → "),"muted"));
        list.appendChild(row);
      });
      if(checks.length>3){
        const more=txt("details");
        more.append(txt("summary","查看 "+checks.length+" 次记录与原件"),list);
        panel.appendChild(more);
      } else panel.appendChild(list);
    }
  } else if(arr(x.added).length){
    const more=txt("details"), files=txt("ul","","evidence-links");
    x.added.forEach(name=>{
      const a=r.artifacts.find(a=>a.path===name), row=txt("li");
      row.appendChild(original(name,a.caption||name.split("/").pop()));
      if(a.local_path) row.appendChild(pathButton(a.local_path,"复制访达路径"));
      files.appendChild(row);
    });
    more.append(txt("summary","查看新增的 "+x.added.length+" 份原件"),files);
    panel.appendChild(more);
  } else panel.appendChild(txt("p","首轮后暂未见新增实测与原件。","muted"));
  box.appendChild(panel);
}

// The editor stays outside the re-rendered detail and the video player.
const drafts=new Map();
const itemNotes=id=>arr(S.data?.discussion?.entries).filter(n=>n.id===id);
const hasPendingNote=id=>itemNotes(id).some(n=>!n.reply);
function draft(id=S.selected){
  if(!drafts.has(id)) drafts.set(id,{text:"",image:null,revision:"",open:false});
  return drafts.get(id);
}
function renderDiscussion(d){
  const id=S.selected, info=d.discussion, toggle=$("note-toggle"), panel=$("note-panel");
  $("readonly-badge").textContent=info?.token?"评分只读":"只读";
  const entries=itemNotes(id);
  toggle.hidden=!id || !info || !(info.token || entries.length);
  if(toggle.hidden){panel.hidden=true;return;}
  const current=draft(id), active=!!(current.text.trim() || current.image);
  const pending=entries.filter(n=>!n.reply).length;
  if(current.submitted && entries.some(n=>n.ref===current.submitted && n.reply)){
    current.message=""; current.submitted="";
  }
  $("note-label").textContent=pending?"反证待核 "+pending:active?"反证草稿":entries.length?"查看回复 "+entries.length:"提交反证";
  toggle.setAttribute("aria-expanded",current.open);
  panel.hidden=!current.open;
  if(!current.open) return;
  const log=$("note-log"), key=JSON.stringify([id,entries]);
  if(log.dataset.key!==key){
    clear(log);
    for(const e of [...entries].reverse()){
      const line=txt("article");
      const tag=txt("div","","detail-head");
      tag.append(txt("span",e.reply?"已回复":"待核",e.reply?"grade t-good":"grade t-mid"),
                 txt("span",id+" · "+localTime(e.at)+" · 提交时"+(e.initial_tier==null?"未判":e.initial_tier+" 档"),"muted"));
      line.append(tag,txt("p",e.note));
      if(e.image){
        const url="/api/objection-image/"+encodeURIComponent(e.image), a=link("查看反证截图 ↗",url);
        const img=txt("img"); img.alt="查看反证截图";
        img.onerror=()=>a.replaceWith(txt("span","截图缺失或已变化，请核对原件。","warn-text"));
        img.src=url; a.prepend(img); line.appendChild(a);
      }
      if(e.reply) line.append(txt("p",(e.answered_by==="助手"?"助手回复":"核对回复")+" · "+localTime(e.answered_at)+"  "+e.reply,"answer"));
      else line.append(txt("p","原分保留。需要复查时，集中在聊天里提醒助手即可。","muted"));
      log.appendChild(line);
    }
    log.dataset.key=key;
  }
  $("note-form").hidden=!info.token;
  const text=$("note-text"), rev=$("detail").dataset.revision;
  if(!active) current.revision=rev;
  if(text.value!==current.text) text.value=current.text;
  $("note-heading").textContent=id+" · 我实际看到的结果";
  const stale=rev!==info.revisions[id], changed=active && current.revision!==rev;
  $("note-review").hidden=!(stale || changed);
  $("note-changed").textContent=stale?"本题已更新，请暂停视频并查看最新判档。":"编辑期间本题已更新，请先核对。";
  $("note-confirm").hidden=stale || !changed;
  $("note-attachment").hidden=!current.image;
  if(current.image && $("note-preview").getAttribute("src")!==current.image) $("note-preview").src=current.image;
  else if(!current.image) $("note-preview").removeAttribute("src");
  $("note-submit").disabled=!!(current.busy || stale || changed || !current.text.trim());
  $("note-submit").textContent=current.busy?"正在提交…":"提交反证";
  for(const n of ["note-text","note-choose","note-remove"]) $(n).disabled=!!current.busy;
  const msg=$("note-feedback");
  msg.classList.toggle("error",!!current.error);
  msg.textContent=current.error || current.message || "";
}
$("note-toggle").onclick=()=>{
  const x=draft(); x.open=!x.open; renderDiscussion(S.data);
  if(x.open && !itemNotes(S.selected).length) $("note-text").focus({preventScroll:true});
};
function editDraft(x){
  x.error=x.message=x.ref="";
  renderDiscussion(S.data);
}
$("note-text").oninput=e=>{const x=draft(); x.text=e.target.value; editDraft(x);};
$("note-confirm").onclick=()=>{const x=draft(); x.revision=$("detail").dataset.revision; editDraft(x);};
$("note-remove").onclick=()=>{const x=draft(); x.image=null; editDraft(x);};
$("note-choose").onclick=()=>$("note-file").click();
function attachNote(file){
  const x=draft();
  if(!file || x.busy) return;
  if(!["image/png","image/jpeg"].includes(file.type) || file.size>8*1024*1024){
    x.error="请使用 8 MB 以内的 PNG 或 JPEG 截图。";renderDiscussion(S.data);return;
  }
  const reader=new FileReader();
  x.busy=true; renderDiscussion(S.data);
  reader.onload=()=>{x.busy=false;x.image=reader.result;editDraft(x);};
  reader.onerror=()=>{x.busy=false;x.error="未能读取图片，草稿已保留。";renderDiscussion(S.data);};
  reader.readAsDataURL(file);
}
$("note-file").onchange=e=>{attachNote(e.target.files[0]);e.target.value="";};
$("note-text").onpaste=e=>{
  const file=e.clipboardData?.files[0];
  if(file){e.preventDefault();attachNote(file);}
};
$("note-form").onsubmit=async e=>{
  e.preventDefault();
  const id=S.selected, x=draft(id), info=S.data.discussion;
  if(!info?.token || x.busy || $("note-submit").disabled) return;
  if(!x.ref) x.ref=Array.from(crypto.getRandomValues(new Uint8Array(12)),i=>i.toString(16).padStart(2,"0")).join("");
  const body=JSON.stringify({id,ref:x.ref,note:x.text,revision:x.revision,image:x.image});
  const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),16000);
  x.busy=true; x.error=x.message="";renderDiscussion(S.data);
  try{
    const resp=await fetch("/api/objections",{method:"POST",signal:controller.signal,
      headers:{"Content-Type":"application/json","X-Review-Token":info.token},body});
    const data=await resp.json();
    if(!resp.ok){ x.error=data.error || "未提交，请核对后重试。"; return; }
    if(data.entry.ref!==x.ref || data.entry.id!==id) throw new Error();
    if(S.data.discussion?.token===info.token && !itemNotes(id).some(n=>n.ref===x.ref)){
      S.data.discussion.entries.push(data.entry);
    }
    x.submitted=x.ref;
    x.text=x.ref=""; x.image=null;
    x.message="已保存，未触发复查。";
    if(!S.paused) loadState();
  }catch(_){x.error="未能确认是否收到。草稿已保留，可安全重试。";}
  finally{clearTimeout(timer);x.busy=false;render();}
};
window.addEventListener("beforeunload",e=>{
  if([...drafts.values()].some(x=>x.text.trim() || x.image)){
    e.preventDefault();e.returnValue="";
  }
});

function renderDetail(d){
  const box = $("detail"); const rb = d.rubric || {};
  if(!S.selected){
    const key = "none||";
    if(lastDetailKey === key) return;
    $("detail-heading").textContent="详情";
    clear(box); box.appendChild(txt("div", "选择一项查看理由与证据", "muted"));
    lastDetailKey = key; lastDetailSig = ""; return;
  }
  const it = (rb.items || []).find(x => x.id === S.selected);
  const m = activeModel(d);
  const r = (m && d.records && d.records[m] && d.records[m].items && d.records[m].items[S.selected]) || {present:false};
  const key = S.selected + "|" + (m || "");
  const rev=d.discussion?.revisions[it?.id] || "";
  const sig = JSON.stringify({it:it || null,r,rev,inactive:d.review && (d.review.closed || !d.review.remaining || d.review.user_control)});
  if(key === lastDetailKey){
    if(sig === lastDetailSig) return;
    const playing = Array.prototype.slice.call(box.querySelectorAll("video")).some(v => !v.paused);
    if(playing) return;
  }
  clear(box);
  if(!it){
    box.appendChild(txt("div", "选中项不在当前 rubric 中", "muted"));
    lastDetailKey = key; lastDetailSig = sig; return;
  }
  $("detail-heading").textContent=[it.id,it.dimension,it.type,it.hard_gate && it.dimension!=="硬门槛"?"硬门槛":""].filter(Boolean).join("  /  ");
  box.dataset.revision=rev;
  const heading=txt("h3",shortTitle(it),"detail-title");
  if(d.review) heading.appendChild(grade(r));
  box.appendChild(heading);
  const description=String(it.title||"").slice(shortTitle(it).length).replace(/^[：:]/,"").trim();
  if(description) box.appendChild(txt("p",description,"rubric-title"));
  if(d.review){
    const info=txt("div","","task-info-box");
    info.id="task-detail"; info.dataset.rid=it.id; info.hidden=true;
    box.appendChild(info);
    showRetest(box,it,r);
  }
  if(r.script_first) box.appendChild(txt("div", "手操难以赶上时机时，先确认路径，再用局部脚本并核对实际生效时间。", "muted"));
  if(r.revisit) box.appendChild(txt("div", "三档复测候选 · "+(r.tier === 3 ? "核实推测部分" : "核对上档所缺证据"), "muted"));
  const an = it.anchors || {};
  if(d.review && r.reason_human){
    box.append(txt("h4",r.tier==null?"待核原因":"给分理由 · "+r.tier+" 档"),txt("p",r.reason_human,"reason"));
  }
  if(d.review && r.follow) box.appendChild(txt("p","复核建议　"+r.follow,"warn-text"));
  if(d.review && (r.observed || r.inferred)){
    box.appendChild(txt("h4", "给分证据 · "+r.basis));
    if(r.observed) box.appendChild(txt("p","实测　"+r.observed,"reason"));
    if(r.inferred) box.appendChild(txt("p","推测　"+r.inferred,"warn-text"));
  }
  if(d.review){
    if(r.evidence_state){
      const p=r.evidence_state;
      box.appendChild(txt("div",[p.graded?"已初判":"未判",p.linked?"证据已关联":"待关联",p.reviewed?"助手已核":"待核证",r.assessment].filter(Boolean).join(" · "),"stat-line"));
    }
    for(const [key,voice] of Object.entries(r.stand||{})){
      box.appendChild(txt("p",key+" 待终审。助手　"+voice.assistant+" · "+voice.gap+"。主评　"+voice.lead,"warn-text"));
    }
    if(r.screenshot_requirements?.length) box.appendChild(txt("div","量表要求的截图　"+r.screenshot_requirements.join("、"),"muted"));
    if(r.unchecked_media) box.appendChild(txt("div","主评打开记录待核，不能据此认定已看","warn-text"));
    for(const [key,gap] of Object.entries(r.condition_gaps||{})) {
      box.appendChild(txt("div","待核 "+key+"　"+gap,"warn-text"));
    }
    if(r.missing_screenshot&&!r.lacks_image) box.appendChild(txt("div","原判未附量表要求的截图","warn-text"));
    if(r.present && (r.lacks_image || r.lacks_movie || r.visual_gap)){
      const reasons=[r.lacks_image?"缺少界面截图和连续视频":r.lacks_movie?"量表涉及录屏或逐帧采集，本项未附连续视频":"",r.visual_gap];
      box.appendChild(txt("div",reasons.filter(Boolean).join(" · "),"muted"));
    }
    showEvidence(box, arr(r.artifacts));
  }
  if(d.review && r.human_tier != null) box.appendChild(txt("h4","人工定档 "+r.human_tier+" 档"));
  arr(r.feedback).forEach((note,i) => {
    const line=txt("p","人工复核　"+note,"reason");
    const path=arr(r.feedback_paths)[i];
    if(path) line.appendChild(pathButton(path,"复制反证访达路径"));
    box.appendChild(line);
  });
  const anBox = document.createElement(d.review?"details":"div"); anBox.className = "anchors";
  if(d.review) anBox.appendChild(txt("summary","查看各档要求"));
  Object.keys(an).sort((a, b) => Number(a) - Number(b)).forEach(k => {
    const row = document.createElement("div"); row.className = "anchor";
    row.classList.toggle("current",Number(k)===(r.human_tier??r.tier));
    row.appendChild(txt("span", k + " 档", "anchor-k"));
    row.appendChild(txt("span", String(an[k])));
    anBox.appendChild(row);
  });
  box.appendChild(anBox);
  if(d.review){
    if(r.root_cause_id) box.appendChild(txt("div","根因　"+r.root_cause_id,"muted"));
    if(r.error) box.appendChild(txt("div",r.error,"alert alert-error"));
    if(!r.present) box.appendChild(txt("div","尚无判档记录","muted"));
  } else if(!m){
    box.appendChild(txt("div", "无模型（尚无 records/official 目录）", "muted"));
  } else {
    box.appendChild(txt("div", "当前模型：" + m, "muted"));
    const probes = arr(r.probes);
    if(probes.length){
      box.appendChild(txt("h4", "探针（" + (r.probe_done || 0) + "/" + probes.length + " 已出结果）"));
      probes.forEach(pb => {
        const row = document.createElement("div"); row.className = "probe-row";
        const mark = pb.status === "done" ? "✓" : pb.status === "running" ? "●" : pb.status === "failed" ? "✗" : "—";
        const cls = pb.status === "failed" ? "pv-bad" : (pb.status === "done" ? "pv-ok" : "pv-muted");
        row.appendChild(txt("span", mark + " " + pb.token + " · " + pb.status + (pb.result_available ? "" : "（无结果）"), cls));
        if(pb.result_available){
          const sm = pb.summary || {};
          const yn = v => v === true ? "✓" : (v === false ? "✗" : "—");
          row.appendChild(txt("span", " ｜ 2档达标 " + yn(sm.tier2_ok) + " · 3档达标 " + yn(sm.tier3_ok)));
          if(sm.note) row.appendChild(txt("span", " ｜ " + sm.note, "muted"));
          if(sm.tier3_note) row.appendChild(txt("span", " ｜ 3档注：" + sm.tier3_note, "muted"));
        }
        if(pb.result_url){ row.appendChild(document.createTextNode(" ")); row.appendChild(link("results.json ↗", pb.result_url)); }
        box.appendChild(row);
      });
    }
    const pev = arr(r.planned_evidence);
    if(pev.length){
      box.appendChild(txt("h4", "预声明证据（" + pev.filter(e => e.exists).length + "/" + pev.length + " 已落盘）"));
      pev.forEach(e => {
        const row = document.createElement("div"); row.className = "probe-row";
        if(e.exists && e.url) row.appendChild(link(e.kind + " " + e.path + " ↗", e.url));
        else row.appendChild(txt("span", "缺失 · " + e.path, "pv-bad"));
        box.appendChild(row);
      });
    }
    if(!r.present){
      box.appendChild(txt("div", "尚无记录", "muted"));
    } else {
      if(r.error) box.appendChild(txt("div", "记录错误：" + r.error, "alert alert-error"));
      const head = document.createElement("div"); head.className = "detail-head";
      head.appendChild(badge(r.tier === null || r.tier === undefined ? "待定" : (r.tier + " 档"), "tier-badge " + tierCls(r.tier, r.present)));
      if(r.pointer) head.appendChild(txt("span", "复核见 " + r.pointer, "muted"));
      box.appendChild(head);
      if(r.reason_human) box.appendChild(txt("p", (d.review && r.tier != null ? "给分理由　" : "") + r.reason_human, "reason"));
      if(r.follow) box.appendChild(txt("p","复核建议 · "+r.follow,"warn-text"));
      const meta = [];
      if(r.depth_class) meta.push("纵深 " + r.depth_class);
      if(r.rounds_source) meta.push("轮数来源 " + r.rounds_source);
      if(r.root_cause_id) meta.push("根因 " + r.root_cause_id);
      if(r.affected_by) meta.push("归属 " + r.affected_by);
      if(meta.length) box.appendChild(txt("div", meta.join(" · "), "muted"));
      const flags = arr(r.flags);
      const untested = arr(r.untested);
      if(flags.length) box.appendChild(txt("div", "flags：" + flags.join("、"), "warn-text"));
      if(untested.length) box.appendChild(txt("div", "未测：" + untested.join("；") + (r.untested_reason ? "（" + r.untested_reason + "）" : ""), "warn-text"));
      const arts = arr(r.artifacts);
      if(!d.review && arts.length){
        box.appendChild(txt("h4", "证据（" + arts.length + "）"));
        box.appendChild(evidenceGrid(arts));
      }
    }
  }
  lastDetailKey = key; lastDetailSig = sig;
}

function renderOfficial(d){
  const box = $("official"); clear(box);
  let any = false;
  (d.models || []).forEach(m => {
    const o = d.official[m];
    if(!o) return;
    const found = o.groups || (o.reward !== null && o.reward !== undefined) || arr(o.failures).length || o.failure || o.error;
    if(!found) return;
    any = true;
    const row = document.createElement("div"); row.className = "row";
    row.appendChild(txt("strong", m + " "));
    if(o.reward !== null && o.reward !== undefined) row.appendChild(badge("reward " + o.reward, ""));
    if(o.groups){
      Object.keys(o.groups).forEach(k => {
        const ok = !!o.groups[k];
        row.appendChild(badge(k + (ok ? " ✓" : " ✗"), ok ? "t-good" : "t-mid"));
      });
    }
    if(arr(o.failures).length) row.appendChild(txt("span", "未过（待探针定档）：" + arr(o.failures).join("；"), "warn-text"));
    else if(o.failure) row.appendChild(txt("span", "未过（待探针定档）：" + o.failure, "warn-text"));
    if(o.error) row.appendChild(txt("span", "解析错误：" + o.error, "t-bad-text"));
    box.appendChild(row);
  });
  if(!any) box.appendChild(txt("div", "未发现官方结果（check-summary.json / reward.txt / failure.txt）", "muted"));
  const cbox = $("checks"); clear(cbox);
  const checks = d.checks || {};
  const clean = checks.clean || [];
  const cov = checks.coverage || {};
  let anyc = false;
  clean.forEach(c => {
    anyc = true;
    cbox.appendChild(txt("div", "重编 " + c.name + " · exit=" + (c.exit === null ? "?" : c.exit) + " · sha=" + String(c.sha || "—").slice(0, 16), "row"));
  });
  if(cov.json || cov.md){
    anyc = true;
    const parts = [];
    if(cov.json) parts.push("coverage.json " + (cov.items === null ? "" : cov.items + " 项"));
    if(cov.md) parts.push("coverage-matrix.md");
    if(cov.tie_scan !== null && cov.tie_scan !== undefined) parts.push("tie_scan=" + JSON.stringify(cov.tie_scan));
    cbox.appendChild(txt("div", "覆盖：" + parts.join(" · "), "row"));
  }
  if(!anyc) cbox.appendChild(txt("div", "未发现重编/覆盖产物", "muted"));
}

function renderGates(d){
  const box = $("gates"); clear(box);
  const files = (d.gates && d.gates.files) || [];
  if(!files.length){ box.appendChild(txt("div", "尚无 gate-*.json", "muted")); return; }
  files.forEach(g => {
    const row = document.createElement("div"); row.className = "row";
    const okTxt = g.passed === true ? "✓ 通过" : g.passed === false ? "✗ 未通过" : "? 未知";
    row.appendChild(badge(g.file + " · " + okTxt, g.passed === true ? "t-good" : g.passed === false ? "t-bad" : "t-miss"));
    (g.checks || []).forEach(c => row.appendChild(badge(c.name + (c.passed ? " ✓" : " ✗"), c.passed ? "t-good" : "t-bad")));
    if(g.errors && g.errors.length) row.appendChild(txt("span", "errors：" + g.errors.join("；"), "t-bad-text"));
    box.appendChild(row);
  });
}

function renderActivity(d){
  const act = d.activity || {};
  const runBox = $("running"); clear(runBox);
  const running = act.running || [];
  if(!running.length) runBox.appendChild(txt("div", "无运行中进程（按 workspace 路径/probe 脚本名匹配）", "muted"));
  running.forEach(r => { runBox.appendChild(txt("div", "pid " + r.pid + " · " + r.etime + " · " + r.command, "mono")); });
  const lt = act.log_tail;
  if(lt){
    $("log-tail-meta").textContent = lt.path + " · " + (lt.mtime_iso || "");
    $("log-tail").textContent = (lt.lines || []).join(String.fromCharCode(10));
  } else {
    $("log-tail-meta").textContent = "无日志";
    $("log-tail").textContent = "";
  }
  const rf = $("recent-files"); clear(rf);
  const files = act.recent_files || [];
  if(!files.length) rf.appendChild(txt("div", "暂无产物", "muted"));
  files.forEach(f => {
    const row = document.createElement("div"); row.className = "recent";
    if(f.url) row.appendChild(link(f.path, f.url, "mono"));
    else row.appendChild(txt("span", f.path, "mono"));
    row.appendChild(txt("span", " · " + (f.mtime_iso || "") + " · " + f.size + "B", "muted"));
    rf.appendChild(row);
  });
}

function syncStatus(){
  document.body.classList.toggle("paused",S.paused);
  document.body.classList.toggle("offline",!!S.fetchError);
  const label=S.fetchError?"同步失败":S.paused?"已暂停":S.synced?"已同步 "+localTime(S.synced):"正在同步";
  $("last-updated").textContent=label;
  $("last-updated").title=label;
}

function render(){
  const d = S.data; if(!d) return;
  if((!d.review || !d.review.depth_pilot) && ["timed","revisit"].includes(S.filter)) S.filter="all";
  const m = activeModel(d); if(S.model !== m) S.model = m;
  if(S.selected && !(d.rubric.items || []).some(x => x.id === S.selected)) S.selected = null;
  const review=!!d.review;
  if(!S.selected && review && S.filter==="all"){
    const recent=d.review.retest && d.review.retest.recent[0];
    S.selected=d.review.task_time?.active || d.review.latest?.id || recent?.id || d.rubric.items[0]?.id || null;
  }
  document.body.classList.toggle("review",review);
  $("batch-title").textContent=review ? m : d.batch || "评测进度视件";
  $("phase").hidden=$("clock").hidden=$("more-filter").hidden=$("list-labels").hidden=!review;
  $("model-tabs").hidden=review;
  $("report-link").hidden=!(d.report && d.report.url);
  if(!$("report-link").hidden) $("report-link").href=d.report.url;
  if(!review){
    $("task-info").textContent=arr(d.models).join(" / ");
    $("item-count").textContent="";
  }
  syncStatus();
  const errs = [];
  const call = (name, fn) => { try { fn(d); } catch(e) { errs.push(name + "：" + (e && e.message ? e.message : e)); } };
  call("硬门槛", renderHardgate);
  call("告警", renderAlerts);
  call("进度", renderGlance);
  call("核心问题", renderIssues);
  if(!review) call("总览", renderSummary);
  ["stages","official","gates","running"].forEach(id => { $(id).closest("section").hidden = !!d.review; });
  if(!d.review) call("阶段", renderStages);
  if(!review) call("模型页签", renderTabs);
  call("筛选", renderFilters);
  call("网格", renderGrid);
  call("详情", renderDetail);
  if(review) call("逐题时间",taskTiming);
  call("逐题反证",renderDiscussion);
  if(!d.review){
    call("官方", renderOfficial);
    call("门闸", renderGates);
    call("现场", renderActivity);
  }
  if(errs.length){
    const box = $("alerts"); box.hidden=false;
    errs.forEach(msg => box.appendChild(txt("div", "区块渲染异常（" + msg + "）", "alert alert-error")));
  }
  const fatal = S.fetchError || arr(d.alerts).some(a => a.severity === "error") || errs.length > 0 || !!(d.gates && d.gates.hard_gate && d.gates.hard_gate.halt);
  const titleProgress = progressTitle(d);
  document.title = (fatal ? "⚠ " : "") + (titleProgress ? titleProgress + "｜" : "") + "评测进度视件";
}

let fetching = false;
async function loadState(){
  if(fetching) return;
  fetching = true;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(), 10000);
  try {
    const resp = await fetch('/api/state', {cache:"no-store", signal:controller.signal});
    if(!resp.ok) throw new Error("HTTP " + resp.status);
    const data=await resp.json();
    if(S.paused) return;
    if(data.fatal_error && S.data) throw new Error(data.fatal_error);
    S.data = data;
    S.synced = Date.now();
    S.fetchError = null;
    render();
  } catch(e) {
    S.fetchError = String(e && e.message ? e.message : e);
    if(S.data){ render(); }
    else {
      syncStatus();
      const box = $("alerts"); box.hidden=false;
      clear(box);
      box.appendChild(txt("div", "拉取 /api/state 失败：" + S.fetchError, "alert alert-error"));
    }
  } finally {
    clearTimeout(timeout); fetching = false;
  }
}

$("meta-toggle").addEventListener("click",function(){
  $("review-meta").hidden=!$("review-meta").hidden;
  this.setAttribute("aria-expanded",!$("review-meta").hidden);
});
$("more-filter").addEventListener("change",function(){selectFilter(this.value);});
$("back-to-list").addEventListener("click",()=>{
  $("items-panel").scrollIntoView({block:"start"});
  const b=$("grid").querySelector(".selected");
  if(b) b.focus({preventScroll:true});
});
$("pause-btn").addEventListener("click", function(){
  S.paused = !S.paused;
  this.setAttribute("aria-pressed",S.paused);
  syncStatus();
  this.textContent = S.paused ? "继续刷新" : "暂停刷新";
  if(!S.paused) loadState();
});
loadState();
setInterval(function(){ if(!S.paused && S.data && S.data.review) loadState(); }, 1000);
setInterval(function(){ if(!S.paused && !(S.data && S.data.review)) loadState(); }, 2000);
</script>
</body>
</html>
"""


class _ViewHandler(BaseHTTPRequestHandler):
    server_version = "ProgressView/1.0"

    def log_message(self, *args):
        pass

    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _method_not_allowed(self):
        self._send(405, b"method not allowed", "text/plain; charset=utf-8")

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_POST(self):
        cfg = self.server.view_config
        if self.path != "/api/objections" or not cfg.get("objection_token"):
            return self._method_not_allowed()
        import review_objections as notes
        host = "127.0.0.1:" + str(self.server.server_port)
        if (self.headers.get_all("Host") != [host] or self.headers.get_all("Origin") != ["http://"+host]
                or self.headers.get_all("X-Review-Token") != [cfg["objection_token"]]
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self._json(403, {"error":"此页已失效，请从本机重新打开当前视件。"})
        lengths = self.headers.get_all("Content-Length") or []
        if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0])):
            return self._json(400, {"error":"请从当前题的反证入口提交。"})
        size = int(lengths[0])
        if size > notes.MAX_BODY:
            return self._json(413, {"error":"请使用不超过 8 MB 的截图。"})
        self.connection.settimeout(12)
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("未收全数据，请重试。")
            data = json.loads(body.decode("utf-8"))
            entry = notes.submit(cfg["workspace"], cfg["objection_scope"], data)
        except (OSError, KeyError, TypeError, IndexError, RuntimeError, UnicodeError, json.JSONDecodeError):
            return self._json(400, {"error":"无法确认提交结果，请核对本题后重试。"})
        except ValueError as exc:
            return self._json(409, {"error":str(exc)})
        return self._json(200, {"entry":entry})

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        cfg = self.server.view_config
        workspace = cfg["workspace"]
        if cfg.get("objection_token") and self.headers.get_all("Host") != ["127.0.0.1:"+str(self.server.server_port)]:
            return self._method_not_allowed()
        if path in ("/", "/index.html"):
            self._send(200, HTML_TEMPLATE.encode("utf-8"), "text/html; charset=utf-8")
            return
        source_ref = re.fullmatch(r"/api/review-source/([A-Z0-9]+)/([0-9]+)", path)
        if source_ref:
            # Only registered files. No external directory route or user-supplied filesystem path.
            from mobile_review import snapshot, evidence
            from review_report import original
            try:
                state, _ = snapshot(workspace)
                rid, pos = source_ref.groups()
                row = state["items"][rid]
                name = list(row["evidence"])[int(pos)]
                if (not name.startswith("source/") or not state.get("source") or
                        evidence(workspace, name, state) != row["hashes"][name]):
                    raise ValueError("unknown or changed source")
                from review_publication import verified_bytes
                data = verified_bytes(original(workspace,state,name),row["hashes"][name])
                self._send(200, data, "text/plain; charset=utf-8", {"X-Content-Type-Options": "nosniff"})
            except (ValueError, OSError, IndexError, KeyError, TypeError):
                self._send(404, b"source unavailable", "text/plain; charset=utf-8")
            return
        if cfg.get("objection_token") and path.startswith("/api/objection-image/"):
            from review_objections import verified_image
            name = path[len("/api/objection-image/"):]
            try:
                data = verified_image(workspace, name)
            except (OSError, ValueError, RuntimeError):
                return self._send(404, b"image unavailable", "text/plain")
            return self._send(200, data, "image/png" if name.endswith(".png") else "image/jpeg")
        if path == "/api/state":
            try:
                state = (_review_state(workspace, cfg) if cfg.get("objection_token")
                         else build_state(workspace, **cfg["state_kwargs"]))
            except Exception as exc:  # noqa: BLE001
                state = _internal_error_state(workspace, exc)
            return self._json(200, state)
        prefix = "/" + workspace.name + "/"
        if not path.startswith(prefix):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        rel = path[len(prefix):]
        segs = rel.split("/")
        if not rel or any(seg in ("..", "") for seg in segs) or "\\" in rel:
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        try:
            candidate = (workspace / rel).resolve()
            candidate.relative_to(workspace.resolve())
        except (ValueError, OSError):
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        if not candidate.is_file():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        if (candidate in (workspace/"review/objections.json",workspace/"review/tool-reports.json")
                or (workspace/"review/objections") in candidate.parents):
            return self._send(403, b"forbidden", "text/plain")
        self._serve_file(candidate)

    def _serve_file(self, path):
        size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                self._send(416, b"range not satisfiable", "text/plain; charset=utf-8",
                           {"Content-Range": f"bytes */{size}"})
                return
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                suffix = int(m.group(2))
                start = max(0, size - suffix)
                end = size - 1
            if start > end or start >= size or end < 0:
                self._send(416, b"range not satisfiable", "text/plain; charset=utf-8",
                           {"Content-Range": f"bytes */{size}"})
                return
            end = min(end, size - 1)
            status = 206
        length = end - start + 1 if size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        if self.server.view_config.get("objection_token"):
            # Workspace HTML may include product-authored content. It must not share
            # the application's origin or submit notes on the user's behalf.
            self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def create_server(workspace, *, host="127.0.0.1", port=0, rubric=None, records=None, model=None,
                  report=None, progress=None, stall_sec=DEFAULT_STALL_SEC, objections=False):
    discussion = {}
    if objections:
        if host != "127.0.0.1" or Path(workspace).is_symlink():
            raise ValueError("反证只支持本机和本轮真实目录")
        from mobile_review import snapshot, FORMAT
        import review_objections as notes
        state, _ = snapshot(Path(workspace).resolve())
        if state["format"] == FORMAT and state.get("workflow") == "2.11":
            discussion.update(objection_token=secrets.token_hex(24), objection_scope=notes.scope(state))
    workspace = Path(workspace).resolve()
    state_kwargs = {"rubric": rubric, "records": records, "model": model, "report": report,
                    "progress": progress, "stall_sec": stall_sec}
    srv = ThreadingHTTPServer((host, port), _ViewHandler)
    srv.daemon_threads = True
    srv.view_config = {"workspace": workspace, "state_kwargs": state_kwargs, **discussion}
    actual_port = srv.server_address[1]
    return srv, f"http://{host}:{actual_port}/"


def main(argv=None):
    ap = argparse.ArgumentParser(description="evaluate-mobile-schemes 评测进度视件（默认只读）")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--objections", action="store_true", help="仅本机 2.11 复核打开逐题反证，不改分、不重开评测")
    ap.add_argument("--rubric")
    ap.add_argument("--records")
    ap.add_argument("--model")
    ap.add_argument("--report")
    ap.add_argument("--progress")
    ap.add_argument("--stall-sec", type=int, default=DEFAULT_STALL_SEC)
    ap.add_argument("--dump-state", action="store_true")
    a = ap.parse_args(argv)
    workspace = Path(a.workspace).expanduser().resolve()
    if not workspace.is_dir():
        print(f"[progress_view] workspace not found: {workspace}", file=sys.stderr)
        return 2
    models = [m.strip() for m in a.model.split(",") if m.strip()] if a.model else None
    kwargs = {"rubric": a.rubric, "records": a.records, "model": models, "report": a.report,
              "progress": a.progress, "stall_sec": a.stall_sec}
    if a.dump_state:
        print(json.dumps(build_state(workspace, **kwargs), ensure_ascii=False, indent=1))
        return 0
    try:
        if a.objections and Path(a.workspace).expanduser().is_symlink():
            raise ValueError("请使用本轮真实工作区")
        srv, url = create_server(workspace, host=a.host, port=a.port, objections=a.objections, **kwargs)
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        ap.error(str(exc))
    port = srv.server_address[1]
    pid_path = Path(tempfile.gettempdir()) / f"progress-view-{port}.pid"
    try:
        pid_path.write_text(str(os.getpid()))
    except OSError:
        pid_path = None

    def _shutdown(*_args):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _shutdown)
        signal.signal(signal.SIGINT, _shutdown)
    except Exception:  # noqa: BLE001
        pass
    print(f"[progress_view] serving {workspace} at {url}", flush=True)
    print(f"PROGRESS_VIEW_URL={url}", flush=True)
    if not a.no_open:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass
        if pid_path:
            try:
                pid_path.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
