#!/usr/bin/env python3
"""v2.9 回放回归。重建稿；每个用例有独立 fixture 和具体违规断言。

台账锚点：c1 save-only、c2 录屏、c2b 跨 run、c3 日志会话级、c4 前置、
c5 bounds、c6 包身份、c10 装订；另含 c8/c9 反误报、limit 红绿、c11 链接。
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent
PY = sys.executable
from test_recording_limit import probe as limit_probe


def result(name, red, green):
    if not isinstance(red, bool) or not isinstance(green, bool):
        raise AssertionError(f"{name}: RED/GREEN must be real booleans")
    ok = red and green
    print(f"{'GREEN' if ok else 'RED-FAIL'} {name} (red-caught={red}, green-pass={green})")
    return ok


def mk(name):
    return Path(tempfile.mkdtemp(prefix=f"replay29-{name}-"))


def write_act(d, act):
    (d / "act.log").write_text("\n".join(json.dumps({"ts": t, "msg": m}) for t, m in act))


def guard(d, source=None, expect=None):
    cmd = [PY, str(S / "guard_channel.py"), "--probe-dir", str(d)]
    if source:
        cmd += ["--source", str(source)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode not in (0, 1) or not p.stdout.strip():
        raise AssertionError(f"guard crash/not-json: {p.stderr or p.stdout}")
    out = json.loads(p.stdout)
    if p.returncode == 1:
        if out.get("passed") is not False:
            raise AssertionError("exit1 without passed=false")
        if expect and not any(expect in x for x in out.get("violations", [])):
            raise AssertionError(f"wrong violation, want {expect}: {out.get('violations')}")
    return p.returncode == 0


def guard_red(d, source=None, expect=None):
    return not guard(d, source, expect)


def guard_green(d, source=None):
    return guard(d, source)


def guard_snap(name, acts, status, expect=None):
    d = mk(name)
    write_act(d, acts)
    (d / "snapshots.jsonl").write_text(json.dumps({"ts": "02", "tag": "s1", "snap": {"navigation": {"status": status}}}))
    return guard(d, expect=expect)


def guard_src(name, src, expect=None):
    d = mk(name)
    p = d / "probe.py"
    p.write_text(src)
    return guard(d, p, expect)


def binder(root, report):
    p = subprocess.run([
        PY, str(S / "bind_report.py"), "--records", str(root / "records"), "--model", "m",
        "--report", str(report), "--eval-root", str(root), "--rubric", str(root / "rub.json"),
    ], capture_output=True, text=True)
    if p.returncode not in (0, 1) or not p.stdout.strip():
        raise AssertionError(f"binder crash/not-json: {p.stderr or p.stdout}")
    out = json.loads(p.stdout)
    if p.returncode == 1 and out.get("passed") is not False:
        raise AssertionError("binder exit1 without passed=false")
    return p.returncode == 0, out.get("errors", [])


def binder_fixture(name, rubric_id, tier, reason, images=True):
    d = mk(name)
    (d / "records" / "m").mkdir(parents=True)
    (d / "frozen").mkdir()
    (d / "rub.json").write_text(json.dumps([{"rubric-id": rubric_id, "dimension": "d", "type": "prompt"}]))
    png = d / "x.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    rec = {"claim_id": rubric_id, "model": "m", "steps": [{"op": "o", "rounds": 1}],
           "artifacts": [{"kind": "png", "path": str(png), "step": 1, "caption": "为什么｜看：什么"}] if images else [],
           "verdict": {"tier": tier, "reason_human": reason}}
    (d / "records" / "m" / f"{rubric_id}.json").write_text(json.dumps(rec))
    url = f"http://127.0.0.1:8799/{d.name}/x.png"
    return d, png, url


def identity_case():
    """c6: 身份不符须红；相符须绿。用临时 HOME 下的假 adb，无真设备。"""
    bad = mk("c6-bad")
    good = mk("c6-good")

    def run(d, matching):
        model = d / "eval" / "m"
        (model / "deliverable").mkdir(parents=True)
        (model / "deliverable" / "app-debug.apk").write_bytes(b"expected")
        home = d / "home"
        adb = home / "Library/Android/sdk/platform-tools/adb"
        adb.parent.mkdir(parents=True)
        content = """#!/bin/sh
if [ "$1" = "-s" ]; then shift 2; fi
if [ "$1" = "shell" ]; then echo 'package:/data/app/x/base.apk'; exit 0; fi
if [ "$1" = "pull" ]; then
  if [ "$MATCHING" = "yes" ]; then cp "$SOURCE" "$3"; else printf wrong > "$3"; fi
  exit 0
fi
exit 1
"""
        adb.write_text(content)
        adb.chmod(adb.stat().st_mode | stat.S_IXUSR)
        env = dict(os.environ, HOME=str(home), MATCHING="yes" if matching else "no",
                   SOURCE=str(model / "deliverable" / "app-debug.apk"))
        p = subprocess.run([PY, str(S / "guard_identity.py"), "--serial", "s", "--model", "m",
                            "--root", str(d / "eval"), "--pkg", "p"], env=env, capture_output=True, text=True)
        if p.returncode not in (0, 1) or not p.stdout.strip():
            raise AssertionError("identity guard crash/not-json")
        out = json.loads(p.stdout)
        return p.returncode == 0 and out.get("passed") is True

    return not run(bad, False), run(good, True)


def main():
    cases = []
    cases.append(("c1 save-only",
                  not guard_snap("c1-red", [("01", "click start_navigation")], "NAVIGATING", "save-only:"),
                  guard_snap("c1-green", [("01", "click start_navigation"), ("015", "click save_route")], "NAVIGATING")))
    cases.append(("c2 rec-coverage", _rec_red("c2"), _rec_green("c2")))
    cases.append(("c2b cross-run", _rec_red("c2b"), _rec_green("c2b")))
    cases.append(("c3 session-scope",
                  guard_red(mk("c3-red"), _source(mk("c3-red"), "x = sh('logcat -d')\n"), "session-scope:"),
                  guard_green(mk("c3-green"), _source(mk("c3-green"), "sh('logcat -c')\nx=sh('logcat -d')\n"))))
    cases.append(("c4 precondition",
                  guard_red(mk("c4-red"), _source(mk("c4-red"), "if '--only' in args: run()\n"), "precondition:"),
                  guard_green(mk("c4-green"), _source(mk("c4-green"), "if '--only' in args:\n assert 'mCurrentFocus' in sh('dumpsys window')\n"))))
    cases.append(("c5 stale-bounds",
                  guard_red(mk("c5-red"), _source(mk("c5-red"), "b=bounds_cache[id]\ntap(b)\n"), "stale-bounds:"),
                  guard_green(mk("c5-green"), _source(mk("c5-green"), "b=quick_nodes()[id]\ntap(b)\n"))))
    cases.append(("c6 identity", *identity_case()))
    for name, flag in (("c8 logcat-pid", "--pid=123"), ("c9 logcat-since", "--since=1m")):
        cases.append((name,
                      guard_red(mk(name + "-red"), _source(mk(name + "-red"), "x=sh('logcat -d --threads 2')\n"), "session-scope:"),
                      guard_green(mk(name + "-green"), _source(mk(name + "-green"), f"x=sh('logcat -d {flag}')\n"))))

    d10, png10, url10 = binder_fixture("c10", "R1", 3, "冷启动首屏可见。额外连拍对齐。无启动崩溃。所以 3 档。复核见 R1")
    # 先写无图版本验证 mp4/png 缺失红，再恢复图证据验证绿。
    (d10 / "records" / "m" / "R1.json").write_text(json.dumps({"claim_id": "R1", "model": "m", "steps": [{"op": "o", "rounds": 1}], "artifacts": [], "verdict": {"tier": 3, "reason_human": "冷启动首屏可见。额外连拍对齐。无启动崩溃。所以 3 档。复核见 R1"}}))
    rep10 = d10 / "report.md"
    rep10.write_text("| 编号 | 维度 | 权重 | m | 证据 | m理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n| R1 | d | 等权 | 3 | e | 冷启动首屏可见。额外连拍对齐。无启动崩溃。所以 3 档。复核见 R1 | [图1](%s \"为什么｜看：什么\") |\n" % url10)
    r10, e10 = binder(d10, rep10)
    (d10 / "records" / "m" / "R1.json").write_text(json.dumps({"claim_id": "R1", "model": "m", "steps": [{"op": "o", "rounds": 1}], "artifacts": [{"kind": "png", "path": str(png10), "step": 1, "caption": "为什么｜看：什么"}], "verdict": {"tier": 3, "reason_human": "冷启动首屏可见。额外连拍对齐。无启动崩溃。所以 3 档。复核见 R1"}}))
    g10, _ = binder(d10, rep10)
    cases.append(("c10 bind-mp4-requirement", not r10 and any("缺截图/录屏" in x for x in e10), g10))

    d11, png11, url11 = binder_fixture("c11", "R2", 1, "一。二。三。所以 1 档。复核见 R2")
    good11 = d11 / "good.md"
    good11.write_text("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                      f"| R2 | d | 等权 | 1 | 图1 为什么贴证缺陷现场：看红框计数偏差，结论缺陷成立。 | 一。二。三。所以 1 档。复核见 R2 | [图1]({url11}) |\n"
                      "## 证据\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
                      f"| R2 | 1 | [预览]({url11}) `{png11}` | 图1 为什么贴证缺陷现场：看红框计数偏差，结论缺陷成立。 |\n"
                      "## 0/1 档原图\n" + f"![R2]({url11})\n")
    bad11 = d11 / "bad.md"
    bad11.write_text("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                     f"| R2 | d | 等权 | 1 | e | 一。二。三。所以 1 档。复核见 R2 | ![图]({png11}) |\n"
                     "## 证据\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
                     f"| R2 | 1 | ![R2]({png11}) | 说明 |\n## 0/1 档原图\n" + f"![R2]({png11})\n")
    b11, e11 = binder(d11, bad11)
    g11, _ = binder(d11, good11)
    cases.append(("c11 bind-link-format", not b11 and any("预览" in x or "嵌" in x for x in e11), g11))

    start = ("00:00:01", "screenrecord P start limit=10s")
    after = ("00:00:30", "shot P-mid-late")
    cases.append(("limit-no-stop", limit_probe([start, after])[2] is False, limit_probe([start, ("00:00:05", "shot P-mid-ok")])[2] is True))
    cases.append(("limit-with-stop", limit_probe([start, after, ("00:00:40", "screenrecord P stop")])[2] is False, limit_probe([start, ("00:00:05", "shot P-mid-ok"), ("00:00:20", "screenrecord P stop")])[2] is True))

    ok = True
    for name, red, green in cases:
        ok &= result(name, red, green)
    print("REPLAY", "ALL GREEN" if ok else "FAIL")
    sys.exit(0 if ok else 1)


def _source(d, text):
    p = d / "probe.py"
    p.write_text(text)
    return p


def _rec_red(name):
    d = mk(name + "-red")
    write_act(d, [("01", "screenrecord P start"), ("02", "screenrecord P stop"),
                  ("03", "shot P-mid-1"), ("04", "screenrecord P start"), ("05", "screenrecord P stop")])
    (d / "P.mp4").write_bytes(b"mp4")
    return guard_red(d, expect="recording-coverage:")


def _rec_green(name):
    d = mk(name + "-green")
    write_act(d, [("01", "screenrecord P start"), ("02", "shot P-mid-1"), ("03", "screenrecord P stop")])
    (d / "P.mp4").write_bytes(b"mp4")
    return guard_green(d)


if __name__ == "__main__":
    main()
