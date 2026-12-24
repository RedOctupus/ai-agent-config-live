#!/usr/bin/env python3
"""channel_preflight 回归（假 adb + fake adapter，不依赖真设备）。"""
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent
sys.path.insert(0, str(S))

FAKE_ADB = r'''#!/usr/bin/env python3
import json, os, shutil, sys, time
from pathlib import Path
args = sys.argv[1:]
if len(args) >= 2 and args[0] == "-s":
    args = args[2:]
st = Path(os.environ["FAKE_STATE"])
cfg = json.loads((st / "config.json").read_text()) if (st / "config.json").exists() else {}

def read(name, default=""):
    q = st / name
    return q.read_text() if q.exists() else default

def write(name, val):
    (st / name).write_text(val)

if not args:
    sys.exit(1)
if args[0] == "shell":
    cmd = " ".join(args[1:])
    with open(st / "adb_calls.log", "a") as f:
        f.write(cmd + "\n")
    if cmd.startswith("pm path"):
        print("package:/data/app/com.fake.app/base.apk")
        sys.exit(0)
    if cmd.startswith("logcat -c"):
        write("log.txt", "")
        sys.exit(0)
    if cmd.startswith("logcat -d"):
        print(read("log.txt", ""))
        sys.exit(0)
    if cmd.startswith("uiautomator dump"):
        out = cmd.split()[-1]
        if read("ticking", "0") == "1" and cfg.get("dump_blocking", True):
            time.sleep(1.5)
            sys.exit(0)
        layout = read("layout", "base")
        scroll = int(read("scroll", "0") or 0)
        hidden = set(cfg.get("missing_controls", []))
        if layout == "landscape" and scroll < 1:
            hidden |= set(cfg.get("scroll_hide", {}).get("landscape", []))
        nodes = [c for c in cfg.get("controls", []) if c not in hidden]
        if cfg.get("scroll_container") and layout == "landscape":
            nodes.append("scroll_panel")
        xml = '<?xml version="1.0"?><hierarchy rotation="0">' + "".join(
            f'<node resource-id="com.fake.app:id/{r}" text="{r}" bounds="[0,0][100,100]" class="android.widget.Button"/>'
            for r in nodes) + "</hierarchy>"
        write("xml-" + out.split("/")[-1], xml)
        print("UI hierchary dumped to: " + out)
        sys.exit(0)
    if cmd.startswith("cat "):
        name = cmd.split()[-1].split("/")[-1]
        print(read("xml-" + name, ""))
        sys.exit(0)
    if cmd.startswith("input swipe"):
        write("scroll", str(int(read("scroll", "0") or 0) + 1))
        sys.exit(0)
    if cmd.startswith("wm size"):
        print("Physical size: 1080x2400")
        sys.exit(0)
    sys.exit(0)
if args[0] == "exec-out" and len(args) > 1 and args[1] == "screencap":
    sys.stdout.buffer.write(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
    sys.exit(0)
if args[0] == "pull":
    shutil.copy(st / "installed.apk", args[2])
    sys.exit(0)
sys.exit(1)
'''

ADAPTER = r'''
import json, os, time
from pathlib import Path
PKG = "com.fake.app"
SCROLL_CONTAINER = "scroll_panel"
LAYOUTS = ["base", "landscape", "largefont"]
REVISION_FIELD = "revision"
DUMP_TIMEOUT = 0.4
TICK_WINDOW = 0.2
SAVE_INTERVAL = 0.03
SCROLL_SETTLE = 0.01
LOG_POLL = 0.02
LOG_TIMEOUT = 0.5
LOG_PATTERN = r"event=NAVIGATION_STARTED"
CRITICAL_CONTROLS = ["map_canvas", "origin_selector", "destination_selector", "route_fastest",
                     "start_navigation", "stop_navigation", "orientation_toggle", "save_route", "recovery_map"]

def _st():
    return Path(os.environ["FAKE_STATE"])

def _read(name, default=""):
    q = _st() / name
    return q.read_text() if q.exists() else default

def _write(name, val):
    (_st() / name).write_text(val)

def _cfg():
    return json.loads(_read("config.json", "{}") or "{}")

def HUMAN_CONFIRMED():
    q = _st() / "human_confirmed.json"
    return json.loads(q.read_text()) if q.exists() else {}

def launch(dev):
    dev.shell("fake launch")

def reset(dev):
    _write("ticking", "0"); _write("saving_lock", "0"); _write("layout", "base"); _write("scroll", "0")
    for f in ("frozen_progress",):
        p = _st() / f
        if p.exists():
            p.unlink()
    dev.shell("logcat -c")

def enter_static(dev):
    if not _cfg().get("enter_static_keep_ticking", False):
        _write("ticking", "0")
    if _cfg().get("live", False):
        snap = json.loads(_read("snapshot.json", "{}") or "{}")
        snap["revision"] = snap.get("revision", 0) + 1
        _write("snapshot.json", json.dumps(snap))

def enter_ticking(dev):
    _write("ticking", "1"); _write("saving_lock", "0")
    p = _st() / "frozen_progress"
    if p.exists():
        p.unlink()
    if _cfg().get("log_event", True):
        with open(_st() / "log.txt", "a") as f:
            f.write("I Nav: event=NAVIGATION_STARTED revision=1\n")

def leave_ticking(dev):
    _write("ticking", "0")

def save(dev):
    _write("saving_lock", "1")
    snap = json.loads(_read("snapshot.json", "{}") or "{}")
    if _cfg().get("payload_only", False):
        snap["state"] = "changed"
    else:
        snap["revision"] = snap.get("revision", 0) + 1
    _write("snapshot.json", json.dumps(snap))

def read_snapshot(dev):
    txt = _read("snapshot.json")
    return json.loads(txt) if txt else None

def ticking_metric(dev):
    if _cfg().get("constant_metric", False):
        return {"progress": 0}
    if _cfg().get("raise_metric", False):
        raise RuntimeError("boom-metric")
    if not _cfg().get("provide_metric", True):
        raise NotImplementedError("no ticking metric")
    if _cfg().get("starve", True) and _read("saving_lock", "0") == "1":
        p = _st() / "frozen_progress"
        if not p.exists():
            _write("frozen_progress", str(time.monotonic() * 10))
        return {"progress": float(_read("frozen_progress"))}
    return {"progress": time.monotonic() * 10}

def set_layout(dev, layout):
    _write("layout", layout); _write("scroll", "0")
'''


def base_config():
    return {
        "controls": ["map_canvas", "origin_selector", "destination_selector", "route_fastest",
                     "start_navigation", "stop_navigation", "orientation_toggle", "save_route", "recovery_map"],
        "dump_blocking": True, "live": False, "starve": True, "missing_controls": [],
        "scroll_hide": {"landscape": ["save_route"]}, "scroll_container": True,
    }


def make_env(td, cfg=None):
    td = Path(td)
    st = td / "state"; st.mkdir(parents=True, exist_ok=True)
    adb = td / "fake_adb.py"
    adb.write_text(FAKE_ADB)
    adb.chmod(adb.stat().st_mode | stat.S_IXUSR)
    wrapper = td / "adb"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {adb} \"$@\"\n")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    adapter = td / "adapter.py"
    adapter.write_text(ADAPTER)
    (st / "config.json").write_text(json.dumps(cfg or base_config()))
    (st / "installed.apk").write_bytes(b"APK-A")
    (st / "snapshot.json").write_text(json.dumps({"revision": 1, "state": "base"}))
    (st / "ticking").write_text("0")
    return td, adapter, wrapper, st


def run_case(td, adapter, adb, out=None, eval_sha=None):
    import channel_preflight as cp
    out = out or (Path(td) / "out")
    prev = os.environ.get("FAKE_STATE")
    os.environ["FAKE_STATE"] = str(Path(td) / "state")
    try:
        c = cp.run_preflight("serial", "com.fake.app", str(adapter), str(out),
                             adb=str(adb), eval_apk_sha=eval_sha)
        cp_file = Path(out) / "channel-contract.json"
        assert cp_file.is_file(), cp_file
        assert json.loads(cp_file.read_text())["schema_version"] == 1
        return c
    finally:
        if prev is None:
            os.environ.pop("FAKE_STATE", None)
        else:
            os.environ["FAKE_STATE"] = prev


def test_save_only_and_live_detection(td):
    env, adapter, adb, st = make_env(Path(td) / "so", base_config())
    c = run_case(env, adapter, adb)
    assert c["measurements"]["snapshot"]["mode"] == "save-only", c["measurements"]["snapshot"]
    assert c["measurements"]["snapshot"]["save_before_read"] is True
    assert c["channels"]["snapshot"] == "live_snap"
    assert (Path(td) / "so" / "out" / "channel-contract.json").exists()
    cfg = base_config(); cfg["live"] = True
    env2, adapter2, adb2, st2 = make_env(Path(td) / "lv", cfg)
    c2 = run_case(env2, adapter2, adb2)
    assert c2["measurements"]["snapshot"]["mode"] == "live", c2["measurements"]["snapshot"]
    assert c2["channels"]["snapshot"] == "direct_read"


def test_ticking_dump_blocked_chooses_burst(td):
    env, adapter, adb, st = make_env(Path(td) / "t1", base_config())
    c = run_case(env, adapter, adb)
    assert c["measurements"]["dump"]["static"]["ok"] is True
    assert c["measurements"]["dump"]["ticking"]["ok"] is False
    assert c["measurements"]["dump"]["ticking"]["verdict"] == "forbidden"
    assert c["channels"]["dump_ticking"] == "forbidden"
    assert c["channels"]["ticking_policy"] == "screencap_burst+logcat+coordinate_tap"
    assert "elapsed" in c["measurements"]["dump"]["screencap"]


def test_save_spam_starves_tick_flagged(td):
    env, adapter, adb, st = make_env(Path(td) / "t2", base_config())
    c = run_case(env, adapter, adb)
    eff = c["measurements"]["observation_effect"]
    assert eff["save_interval_test"]["idle_advance"] > 0, eff
    assert eff["save_interval_test"]["saving_advance"] <= 0, eff
    assert eff["continuous_save_forbidden"] is True
    assert c["channels"]["continuous_save"] == "forbidden"


def test_landscape_scroll_reachability(td):
    env, adapter, adb, st = make_env(Path(td) / "t3", base_config())
    c = run_case(env, adapter, adb)
    assert c["measurements"]["reachability"]["landscape"]["save_route"] == "scroll", c["measurements"]["reachability"]
    assert c["passed"] is True, c["issues"]
    cfg = base_config(); cfg["missing_controls"] = ["recovery_map"]
    env2, adapter2, adb2, st2 = make_env(Path(td) / "t4", cfg)
    c2 = run_case(env2, adapter2, adb2)
    assert c2["passed"] is False
    assert any("missing-control" in x for x in c2["issues"]), c2["issues"]


def test_identity_mismatch_fails(td):
    env, adapter, adb, st = make_env(Path(td) / "t5", base_config())
    import hashlib
    good = hashlib.sha256(b"APK-A").hexdigest()
    c_ok = run_case(env, adapter, adb, out=Path(td) / "t5" / "out-ok", eval_sha=good)
    assert c_ok["identity"]["match"] is True, c_ok["identity"]
    bad = hashlib.sha256(b"APK-B").hexdigest()
    c = run_case(env, adapter, adb, out=Path(td) / "t5" / "out-bad", eval_sha=bad)
    assert c["passed"] is False
    assert c["identity"]["match"] is False
    assert any("identity-mismatch" in x for x in c["issues"]), c["issues"]


def test_unresolved_channel_requires_human_confirmation(td):
    cfg = base_config(); cfg["provide_metric"] = False
    env, adapter, adb, st = make_env(Path(td) / "t6", cfg)
    c = run_case(env, adapter, adb)
    assert c["passed"] is False
    assert any("channel-unresolved" in x for x in c["issues"]), c["issues"]
    (st / "human_confirmed.json").write_text(json.dumps({"observation_effect": "12-15 实测 save>1Hz 饿死 tick"}))
    c2 = run_case(env, adapter, adb, out=Path(td) / "t6" / "out2")
    assert c2["passed"] is True, c2["issues"]
    assert any("observation_effect" in str(x) for x in c2["human_confirmations"]), c2["human_confirmations"]
    assert c2["channels"]["continuous_save"] == "forbidden"


def test_inconclusive_metric_fails_even_with_human_note(td):
    cfg = base_config(); cfg["constant_metric"] = True
    env, adapter, adb, st = make_env(Path(td) / "t7", cfg)
    (st / "human_confirmed.json").write_text(json.dumps({"observation_effect": "人工声称已知"}))
    c = run_case(env, adapter, adb)
    assert c["passed"] is False, c
    assert any("channel-unresolved" in x for x in c["issues"]), c["issues"]
    assert c["channels"].get("continuous_save") != "allowed", c["channels"]
    eff = c["measurements"]["observation_effect"]
    assert eff["save_interval_test"]["idle_advance"] <= 0, eff
    assert "error" in eff or "detail" in eff, eff


def test_metric_exception_with_human_note_still_fails(td):
    cfg = base_config(); cfg["raise_metric"] = True
    env, adapter, adb, st = make_env(Path(td) / "t8", cfg)
    (st / "human_confirmed.json").write_text(json.dumps({"observation_effect": "人工声称已知"}))
    c = run_case(env, adapter, adb)
    assert c["passed"] is False, c
    assert any("channel-unresolved" in x for x in c["issues"]), c["issues"]
    eff = c["measurements"]["observation_effect"]
    assert "boom-metric" in json.dumps(eff, ensure_ascii=False), eff
    assert c["channels"].get("continuous_save") != "allowed", c["channels"]


def test_observation_failure_leaves_clean_state_for_reachability(td):
    cfg = base_config(); cfg["provide_metric"] = False; cfg["enter_static_keep_ticking"] = True
    env, adapter, adb, st = make_env(Path(td) / "t9", cfg)
    (st / "human_confirmed.json").write_text(json.dumps({"observation_effect": "无 metric 钩子，人工确认 save 饿 tick"}))
    c = run_case(env, adapter, adb)
    assert c["passed"] is True, c["issues"]
    assert c["channels"]["continuous_save"] == "forbidden"
    assert c["measurements"]["reachability"]["base"]["save_route"] in ("visible", "scroll"), c["measurements"]["reachability"]
    # ticking 已被 finally/reset 清掉
    assert (st / "ticking").read_text() == "0"


def test_save_only_revision_unverified_fails(td):
    cfg = base_config(); cfg["payload_only"] = True
    env, adapter, adb, st = make_env(Path(td) / "t10", cfg)
    c = run_case(env, adapter, adb)
    assert c["passed"] is False, c
    assert any("snapshot-revision-unverified" in x for x in c["issues"]), c["issues"]
    assert c["measurements"]["snapshot"]["revision_verified"] is False


def test_adapter_missing_required_symbols_fails(td):
    env, adapter, adb, st = make_env(Path(td) / "t11", base_config())
    src = adapter.read_text()
    src = src.replace('PKG = "com.fake.app"', 'PKG = None')
    src = src.replace('CRITICAL_CONTROLS = ["map_canvas", "origin_selector", "destination_selector", "route_fastest",\n                     "start_navigation", "stop_navigation", "orientation_toggle", "save_route", "recovery_map"]', 'CRITICAL_CONTROLS = []')
    adapter.write_text(src)
    c = run_case(env, adapter, adb)
    assert c["passed"] is False, c
    assert any("adapter-missing-hook" in x and "PKG" in x for x in c["issues"]), c["issues"]
    assert any("adapter-missing-hook" in x and "CRITICAL_CONTROLS" in x for x in c["issues"]), c["issues"]


def test_self_test_runs_without_device(td):
    p = subprocess.run([sys.executable, str(S / "channel_preflight.py"), "--self-test"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr + p.stdout
    out = json.loads(p.stdout)
    assert out.get("ok") is True


def main():
    tests = [
        ("save_only_and_live_detection", test_save_only_and_live_detection),
        ("ticking_dump_blocked_chooses_burst", test_ticking_dump_blocked_chooses_burst),
        ("save_spam_starves_tick_flagged", test_save_spam_starves_tick_flagged),
        ("landscape_scroll_reachability", test_landscape_scroll_reachability),
        ("identity_mismatch_fails", test_identity_mismatch_fails),
        ("unresolved_channel_requires_human_confirmation", test_unresolved_channel_requires_human_confirmation),
        ("inconclusive_metric_fails_even_with_human_note", test_inconclusive_metric_fails_even_with_human_note),
        ("metric_exception_with_human_note_still_fails", test_metric_exception_with_human_note_still_fails),
        ("observation_failure_leaves_clean_state_for_reachability", test_observation_failure_leaves_clean_state_for_reachability),
        ("save_only_revision_unverified_fails", test_save_only_revision_unverified_fails),
        ("adapter_missing_required_symbols_fails", test_adapter_missing_required_symbols_fails),
        ("self_test_runs_without_device", test_self_test_runs_without_device),
    ]
    for name, fn in tests:
        with tempfile.TemporaryDirectory() as td:
            fn(td)
        print("PASS", name)
    print("CHANNEL-PREFLIGHT OK")


if __name__ == "__main__":
    main()
