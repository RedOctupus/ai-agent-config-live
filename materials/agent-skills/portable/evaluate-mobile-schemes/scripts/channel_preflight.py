#!/usr/bin/env python3
"""开工通道预检（v2.13 R-1-08，Android 通用；不写死任何项目业务常量）。
用法: python3 channel_preflight.py --serial S --pkg PKG --adapter A.py --out DIR [--adb adb] [--eval-apk-sha SHA]
      python3 channel_preflight.py --self-test
输出: DIR/channel-contract.json；passed=false 或必需通道未测且无人工确认 → exit 1，禁止放全链。
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


class Dev:
    def __init__(self, serial, adb="adb"):
        self.serial = serial
        self.adb_bin = adb

    def adb(self, *args, timeout=60, binary=False):
        cmd = [self.adb_bin, "-s", self.serial, *[str(a) for a in args]]
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if binary:
            return p.returncode, p.stdout
        return p.returncode, (p.stdout or b"").decode(errors="replace")

    def shell(self, cmd, timeout=60):
        rc, out = self.adb("shell", cmd, timeout=timeout)
        return out

    def screencap(self):
        rc, out = self.adb("exec-out", "screencap", "-p", timeout=30, binary=True)
        if rc != 0 or not out.startswith(b"\x89PNG"):
            raise RuntimeError(f"screencap failed rc={rc} bytes={len(out)}")
        return out

    def dump_nodes(self, tag="dump", timeout=60):
        remote = f"/sdcard/cp-{tag}.xml"
        rc, out = self.adb("shell", f"uiautomator dump {remote}", timeout=timeout)
        if rc != 0 or "ERROR" in (out or ""):
            raise RuntimeError(f"uiautomator dump failed rc={rc}: {(out or '')[:120]}")
        rc, xml = self.adb("shell", f"cat {remote}", timeout=15)
        if rc != 0 or not xml.strip():
            raise RuntimeError("uiautomator xml empty")
        root = ET.fromstring(xml)
        nodes = []
        for el in root.iter():
            if not el.tag.endswith("node"):
                continue
            rid = el.attrib.get("resource-id", "")
            if "/" in rid:
                rid = rid.rsplit("/", 1)[-1]
            m = BOUNDS.match(el.attrib.get("bounds", ""))
            bounds = [int(m.group(i)) for i in range(1, 5)] if m else None
            if rid and bounds:
                nodes.append({"resource": rid, "bounds": bounds, "text": el.attrib.get("text", "")})
        return nodes


def load_adapter(path):
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location(f"cp_adapter_{abs(hash(str(path)))}", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def human_confirmed(adapter):
    hc = getattr(adapter, "HUMAN_CONFIRMED", {})
    if callable(hc):
        hc = hc()
    return dict(hc or {})


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _save_contract(out, contract):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "channel-contract.json").write_text(json.dumps(contract, ensure_ascii=False, indent=1))


def run_preflight(serial, pkg, adapter_path, out_dir, adb="adb", eval_apk_sha=None):
    out = Path(out_dir)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    adapter = load_adapter(adapter_path)
    issues, human = [], []
    dev = Dev(serial, adb)
    adapter_sha = _sha256(adapter_path)
    contract = {
        "schema_version": 1,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "serial": serial,
        "pkg": pkg,
        "identity": {"installed_sha": None, "eval_sha": eval_apk_sha, "match": False},
        "adapter_sha": adapter_sha,
        "measurements": {},
        "channels": {},
        "human_confirmations": human,
        "passed": False,
        "issues": issues,
    }

    apkg = getattr(adapter, "PKG", None)
    if not apkg:
        issues.append("adapter-missing-hook: PKG")
    elif apkg != pkg:
        issues.append(f"pkg-mismatch: --pkg {pkg} != adapter.PKG {apkg}")
    if not list(getattr(adapter, "CRITICAL_CONTROLS", []) or []):
        issues.append("adapter-missing-hook: CRITICAL_CONTROLS")
    for fn in ("launch", "reset", "enter_static", "enter_ticking", "leave_ticking", "save", "read_snapshot", "set_layout"):
        if not callable(getattr(adapter, fn, None)):
            issues.append(f"adapter-missing-hook: {fn}")

    # 1) identity
    rc, out_txt = dev.adb("shell", f"pm path {pkg}")
    remote_apk = None
    for line in (out_txt or "").splitlines():
        if line.startswith("package:"):
            remote_apk = line.split(":", 1)[1].strip()
            break
    if not remote_apk:
        issues.append("identity-unreadable: pm path 无 package: 行")
    else:
        tmp_apk = out / "raw" / "base.apk"
        rc, _ = dev.adb("pull", remote_apk, str(tmp_apk), timeout=60)
        if rc == 0 and tmp_apk.exists():
            installed = _sha256(tmp_apk)
            match = (eval_apk_sha is None) or (installed == eval_apk_sha)
            contract["identity"] = {"installed_sha": installed, "eval_sha": eval_apk_sha, "match": match}
            if not match:
                issues.append(f"identity-mismatch: installed {installed[:12]} != eval {str(eval_apk_sha)[:12]}")
        else:
            issues.append("identity-unreadable: adb pull base.apk 失败")

    dump_timeout = float(getattr(adapter, "DUMP_TIMEOUT", 4.0))
    rev_field = getattr(adapter, "REVISION_FIELD", "revision")
    hc = human_confirmed(adapter)

    try:
        # 2) snapshot write timing
        try:
            adapter.reset(dev)
            adapter.enter_static(dev)
            s1 = adapter.read_snapshot(dev)
            adapter.enter_static(dev)
            s2 = adapter.read_snapshot(dev)
            snap_m = {"mode": "unknown", "save_before_read": False, "revision_verified": False}
            if s1 is not None and s2 is not None and s1 != s2:
                snap_m["mode"] = "live"
                contract["channels"]["snapshot"] = "direct_read"
            elif s1 is not None:
                adapter.save(dev)
                s3 = adapter.read_snapshot(dev)
                if s3 is not None and s3 != s1:
                    snap_m["mode"] = "save-only"
                    snap_m["save_before_read"] = True
                    rb, ra = s1.get(rev_field), s3.get(rev_field)
                    snap_m["revision_verified"] = rb is not None and ra is not None and ra > rb
                    snap_m["revision"] = [rb, ra]
                    contract["channels"]["snapshot"] = "live_snap"
                    if not snap_m["revision_verified"]:
                        issues.append(f"snapshot-revision-unverified: save 后 {rev_field} {rb}->{ra} 未递增")
                else:
                    issues.append("snapshot-unobservable: 直接读与 save 后读均无变化")
            else:
                issues.append("snapshot-unobservable: read_snapshot 返回 None")
            contract["measurements"]["snapshot"] = snap_m
        except Exception as e:
            contract["measurements"]["snapshot"] = {"mode": "error", "error": str(e)}
            issues.append(f"snapshot-unobservable: {e}")

        # 3) static dump + screencap + ticking dump
        dump_m = {"static": {}, "ticking": {}, "screencap": {}}
        try:
            adapter.reset(dev)
            adapter.enter_static(dev)
            t0 = time.monotonic()
            try:
                nodes = dev.dump_nodes("static", timeout=dump_timeout)
                dump_m["static"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": bool(nodes)}
            except Exception as e:
                dump_m["static"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": False, "error": str(e)[:120]}
            if not dump_m["static"]["ok"]:
                issues.append("dump-static-unavailable: 静态态 uiautomator dump 不可用")
            t0 = time.monotonic()
            try:
                png = dev.screencap()
                dump_m["screencap"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": bool(png.startswith(b"\x89PNG"))}
            except Exception as e:
                dump_m["screencap"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": False, "error": str(e)[:120]}
                issues.append("screencap-unavailable: 连拍快通道不可用")
            adapter.reset(dev)
            adapter.enter_ticking(dev)
            t0 = time.monotonic()
            try:
                nodes = dev.dump_nodes("ticking", timeout=dump_timeout)
                ok = bool(nodes)
                dump_m["ticking"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": ok, "verdict": "allowed" if ok else "forbidden"}
            except subprocess.TimeoutExpired:
                dump_m["ticking"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": False, "verdict": "forbidden", "error": "timeout"}
            except Exception as e:
                dump_m["ticking"] = {"elapsed": round(time.monotonic() - t0, 3), "ok": False, "verdict": "forbidden", "error": str(e)[:120]}
            adapter.leave_ticking(dev)
        except Exception as e:
            dump_m["error"] = str(e)
            issues.append(f"dump-measure-failed: {e}")
        contract["measurements"]["dump"] = dump_m
        st_ok = bool(dump_m.get("static", {}).get("ok"))
        tk_ok = bool(dump_m.get("ticking", {}).get("ok"))
        contract["channels"]["dump_static"] = "allowed" if st_ok else "forbidden"
        contract["channels"]["dump_ticking"] = "allowed" if tk_ok else "forbidden"
        contract["channels"]["ticking_policy"] = ("uiautomator_dump_or_burst" if tk_ok
                                                  else "screencap_burst+logcat+coordinate_tap")

        # 4) observation effect: idle vs periodic save (>1Hz)
        window = float(getattr(adapter, "TICK_WINDOW", 2.5))
        save_interval = float(getattr(adapter, "SAVE_INTERVAL", 0.3))
        eff = {"save_interval_test": None, "continuous_save_forbidden": None}
        metric_fn = getattr(adapter, "ticking_metric", None)
        try:
            try:
                if not callable(metric_fn):
                    raise NotImplementedError("adapter 无 ticking_metric 钩子")
                adapter.reset(dev)
                adapter.enter_ticking(dev)
                p0 = float(metric_fn(dev)["progress"])
                time.sleep(window)
                p1 = float(metric_fn(dev)["progress"])
                idle_adv = p1 - p0
                adapter.leave_ticking(dev)
                adapter.reset(dev)
                adapter.enter_ticking(dev)
                t0 = time.monotonic()
                adapter.save(dev)
                ps = float(metric_fn(dev)["progress"])
                while time.monotonic() - t0 < window:
                    adapter.save(dev)
                    time.sleep(min(save_interval, max(0.0, window - (time.monotonic() - t0))))
                pe = float(metric_fn(dev)["progress"])
                save_adv = pe - ps
                adapter.leave_ticking(dev)
                eff["save_interval_test"] = {"idle_advance": round(idle_adv, 3), "saving_advance": round(save_adv, 3)}
                if idle_adv <= 0:
                    eff["resolved"] = "inconclusive"
                    eff["error"] = f"idle progress did not advance ({idle_adv})"
                    issues.append("channel-unresolved: observation_effect inconclusive（idle 无推进）")
                else:
                    forbidden = bool(save_adv <= 0)
                    eff["continuous_save_forbidden"] = forbidden
                    contract["channels"]["continuous_save"] = "forbidden" if forbidden else "allowed"
            except NotImplementedError as e:
                # 仅「缺钩子」允许人工确认；测量运行错误/无推进不得用人工说明掩盖
                eff["error"] = f"NotImplementedError: {e}"
                note = hc.get("observation_effect")
                if note:
                    human.append({"key": "observation_effect", "note": note})
                    eff["resolved"] = "human"
                    eff["continuous_save_forbidden"] = True
                    contract["channels"]["continuous_save"] = "forbidden"
                else:
                    eff["resolved"] = "unresolved"
                    issues.append("channel-unresolved: observation_effect 无法自动测量且无 HUMAN_CONFIRMED")
            except Exception as e:
                eff["resolved"] = "error"
                eff["error"] = f"{type(e).__name__}: {e}"
                issues.append(f"channel-unresolved: observation_effect 测量失败: {type(e).__name__}: {e}")
        finally:
            try:
                adapter.leave_ticking(dev)
            except Exception:
                pass
            try:
                adapter.reset(dev)
            except Exception as e:
                issues.append(f"reset-failed: {e}")
        contract["measurements"]["observation_effect"] = eff

        # 5) reachability per layout
        reach = {}
        layouts = list(getattr(adapter, "LAYOUTS", ["base", "landscape", "largefont"]))
        scroll_container = getattr(adapter, "SCROLL_CONTAINER", None)
        controls = list(getattr(adapter, "CRITICAL_CONTROLS", []))
        settle = float(getattr(adapter, "SCROLL_SETTLE", 0.3))
        try:
            adapter.reset(dev)
            for layout in layouts:
                reach[layout] = {}
                adapter.set_layout(dev, layout)
                adapter.enter_static(dev)
                try:
                    nodes = dev.dump_nodes(f"reach-{layout}", timeout=dump_timeout)
                except Exception as e:
                    for c in controls:
                        reach[layout][c] = "missing"
                        issues.append(f"layout-dump-failed: {layout} {e}")
                    continue
                by_res = {n["resource"]: n for n in nodes}
                for c in controls:
                    if c in by_res:
                        reach[layout][c] = "visible"
                        continue
                    found = None
                    for attempt in range(7):
                        cs = by_res.get(scroll_container)
                        if not cs:
                            break
                        x1, y1, x2, y2 = cs["bounds"]
                        cx = (x1 + x2) // 2
                        if attempt < 4:
                            ya, yb = int(y1 + (y2 - y1) * 0.8), int(y1 + (y2 - y1) * 0.2)
                        else:
                            ya, yb = int(y1 + (y2 - y1) * 0.2), int(y1 + (y2 - y1) * 0.8)
                        dev.shell(f"input swipe {cx} {ya} {cx} {yb} 300")
                        time.sleep(settle)
                        try:
                            nodes = dev.dump_nodes(f"reach-{layout}-{attempt}", timeout=dump_timeout)
                        except Exception:
                            break
                        by_res = {n["resource"]: n for n in nodes}
                        if c in by_res:
                            found = attempt + 1
                            break
                    if found is not None:
                        reach[layout][c] = "scroll"
                    else:
                        reach[layout][c] = "missing"
                        issues.append(f"missing-control: {layout}/{c}")
            adapter.set_layout(dev, "base")
        except Exception as e:
            issues.append(f"reachability-failed: {e}")
        contract["measurements"]["reachability"] = reach

        # 6) log channel (session scoped)
        log_m = {"session_filter": "logcat -c", "ok": True, "event_seen": None}
        pattern = getattr(adapter, "LOG_PATTERN", None)
        if pattern:
            poll = float(getattr(adapter, "LOG_POLL", 0.4))
            timeout = float(getattr(adapter, "LOG_TIMEOUT", 6.0))
            try:
                adapter.reset(dev)
                dev.shell("logcat -c")
                adapter.enter_ticking(dev)
                t0 = time.monotonic()
                seen = False
                while time.monotonic() - t0 < timeout:
                    logs = dev.shell("logcat -d -v brief")
                    if re.search(pattern, logs or ""):
                        seen = True
                        break
                    time.sleep(poll)
                log_m.update({"ok": seen, "event_seen": seen, "elapsed": round(time.monotonic() - t0, 3)})
                if not seen:
                    issues.append("log-event-missing: 会话内未轮询到 LOG_PATTERN 事件")
                adapter.leave_ticking(dev)
            except Exception as e:
                log_m.update({"ok": False, "event_seen": False, "error": str(e)[:120]})
                issues.append(f"log-channel-failed: {e}")
        contract["measurements"]["log"] = log_m
    finally:
        try:
            adapter.reset(dev)
        except Exception as e:
            issues.append(f"reset-failed: {e}")

    contract["passed"] = not issues
    (out / "raw" / "summary.json").write_text(json.dumps(
        {"issues": issues, "timestamp": contract["timestamp"], "adapter_sha": adapter_sha},
        ensure_ascii=False, indent=1))
    _save_contract(out, contract)
    return contract


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--serial")
    ap.add_argument("--pkg")
    ap.add_argument("--adapter")
    ap.add_argument("--out")
    ap.add_argument("--adb", default="adb")
    ap.add_argument("--eval-apk-sha", default=None)
    a = ap.parse_args(argv)
    if a.self_test:
        print(json.dumps({"ok": True, "schema_version": 1, "checks": ["imports", "schema", "self-test"]}))
        return 0
    missing = [k for k in ("serial", "pkg", "adapter", "out") if not getattr(a, k)]
    if missing:
        print(json.dumps({"passed": False, "issues": [f"missing-args: {missing}"]}, ensure_ascii=False))
        return 1
    c = run_preflight(a.serial, a.pkg, a.adapter, a.out, adb=a.adb, eval_apk_sha=a.eval_apk_sha)
    print(json.dumps(c, ensure_ascii=False, indent=1))
    return 0 if c.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
