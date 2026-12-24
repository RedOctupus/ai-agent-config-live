#!/usr/bin/env python3
"""硬门闸·环境（替代思考门闸1问5）：target 显式/启动完成/stale 反向转发清理与回读。
用法: python3 preflight.py --target 127.0.0.1:10001 [--add-port HOSTPORT]
输出 JSON {ok, issues, actions}；exit 1 = 环境不合格，禁止开跑。不清理活跃隧道：仅清 stale（无对应监听）需 --clean 显式。"""
import argparse
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

HDC_DEFAULT = "/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"


def hdc(target, *a, timeout=20):
    return subprocess.run([HDC, "-t", target, *a], text=True, capture_output=True, timeout=timeout)


def listening(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--hdc", default=HDC_DEFAULT)
    ap.add_argument("--fixture-port", type=int, default=8123)
    ap.add_argument("--add-port", type=int, default=None)
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args()
    global HDC
    HDC = args.hdc
    issues, actions = [], []
    if not Path(HDC).is_file():
        issues.append("hdc 不存在: " + HDC)
    ls = hdc(args.target, "list", "targets")
    if args.target not in (ls.stdout or ""):
        issues.append(f"target {args.target} 不在 hdc list targets（模拟器未起或端口错）")
    boot = hdc(args.target, "shell", "param", "get", "bootevent.boot.completed")
    if "true" not in (boot.stdout or ""):
        issues.append("boot 未完成")
    fl = hdc(args.target, "fport", "ls")
    stale = []
    for line in (fl.stdout or "").splitlines():
        m = re.search(rf"tcp:{args.fixture_port}\s+tcp:(\d+)\s+\[Reverse\]", line)
        if m and args.target in line:
            port = int(m.group(1))
            if not listening(port):
                stale.append(port)
    if stale and args.clean:
        for port in stale:
            hdc(args.target, "fport", "rm", f"tcp:{args.fixture_port}", f"tcp:{port}")
            actions.append(f"cleaned stale reverse tcp:{args.fixture_port}->tcp:{port}")
    elif stale:
        issues.append(f"stale reverse 转发存在（无监听）: {stale}；加 --clean 清理或先停旧 runner")
    if args.add_port:
        r = hdc(args.target, "rport", f"tcp:{args.fixture_port}", f"tcp:{args.add_port}")
        ok = "success" in (r.stdout or "").lower() or r.returncode == 0
        back = hdc(args.target, "fport", "ls")
        if not ok or f"tcp:{args.add_port}" not in (back.stdout or ""):
            issues.append("rport add 后回读校验失败")
        else:
            actions.append(f"rport tcp:{args.fixture_port}->tcp:{args.add_port} verified")
    print(json.dumps({"ok": not issues, "issues": issues, "actions": actions}, ensure_ascii=False))
    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())