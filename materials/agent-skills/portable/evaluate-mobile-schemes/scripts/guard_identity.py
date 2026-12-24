#!/usr/bin/env python3
"""Installed package identity guard for Android (adb/APK) and HarmonyOS (hdc/HAP)."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ADB = os.path.expanduser("~/Library/Android/sdk/platform-tools/adb")
HDC = "/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"


def json_err(message):
    return json.dumps({"passed": False, "error": message}, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--platform", choices=["android", "harmonyos"], default="android")
    ap.add_argument("--adb", default=ADB)
    ap.add_argument("--hdc", default=HDC)
    a = ap.parse_args()

    root = Path(a.root)
    ext = "hap" if a.platform == "harmonyos" else "apk"
    wants = set()
    for cand in (root / a.model / "deliverable" / f"app-debug.{ext}",
                 root / a.model / "official" / "deliverables" / f"app-debug.{ext}"):
        if cand.is_file():
            wants.add(hashlib.sha256(cand.read_bytes()).hexdigest())
    if not wants:
        print(json_err(f"no candidate {ext} for model"))
        return 1

    if a.platform == "android":
        p = subprocess.run([a.adb, "-s", a.serial, "shell", "pm", "path", a.pkg],
                           capture_output=True, text=True)
    else:
        p = subprocess.run([a.hdc, "-t", a.serial, "shell", f"bm dump -n {a.pkg}"],
                           capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        print(json_err("PACKAGE_NOT_INSTALLED"))
        return 1

    if a.platform == "android":
        remote = p.stdout.strip().splitlines()[0].replace("package:", "").strip()
        tmp = root / a.model / "_guard_identity.apk"
        q = subprocess.run([a.adb, "-s", a.serial, "pull", remote, str(tmp)], capture_output=True)
    else:
        m = re.search(r'"bundlePath"\s*:\s*"([^"]+)"', p.stdout)
        if not m:
            print(json_err("PACKAGE_PATH_MISSING"))
            return 1
        tmp = root / a.model / "_guard_identity.hap"
        q = subprocess.run([a.hdc, "-t", a.serial, "file", "recv", m.group(1), str(tmp)], capture_output=True)
    got = hashlib.sha256(tmp.read_bytes()).hexdigest() if q.returncode == 0 and tmp.is_file() else ""
    ok = got in wants
    print(json.dumps({"passed": ok, "error": None if ok else "PACKAGE_IDENTITY_MISMATCH",
                      "platform": a.platform, "installed": got[:12],
                      "expect": [w[:12] for w in wants]}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
