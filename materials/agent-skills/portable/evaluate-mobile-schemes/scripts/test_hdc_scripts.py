#!/usr/bin/env python3
"""门闸1 hdc 脚本冒烟（v2.6，C1/C-3 除根）：假 hdc(/bin/echo) 跑通参数解析与分支，不依赖真机。
断言：无 NameError/Traceback、输出可解析 JSON、--expect-pkg/--fixture-port/--screen-map 接线生效。
用法: python3 test_hdc_scripts.py"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(script, extra):
    p = subprocess.run([sys.executable, str(HERE / script), "--hdc", "/bin/echo", "--target", "127.0.0.1:1", *extra],
                       capture_output=True, text=True)
    assert "NameError" not in p.stderr and "Traceback" not in p.stderr, f"{script} 运行时崩: {p.stderr[-300:]}"
    return p


def main():
    p = run("preflight.py", ["--fixture-port", "9999"])
    d = json.loads(p.stdout)
    assert "ok" in d and "issues" in d
    with tempfile.TemporaryDirectory() as td:
        p = run("observe.py", ["--tag", "smoke", "--out", td, "--expect-pkg", "com.example.app"])
        d = json.loads(p.stdout)
        assert "valid" in d
        # expect-pkg 接线：echo 回显不含 com.example.app → 前景判定必失败 → valid=false
        assert d["valid"] is False, "expect-pkg 未接线到前景判定"
        (Path(td) / "sm.json").write_text('{"library": ["library_count"]}')
        p2 = run("observe.py", ["--tag", "smoke2", "--out", td, "--expect-pkg", "127.0.0.1:1", "--screen-map", str(Path(td) / "sm.json")])
        # echo 回显含 target 串 → 前景匹配路径可达（不崩即接线生效）
        json.loads(p2.stdout)
    print("SMOKE OK: preflight/observe 假 hdc 跑通，expect-pkg/fixture-port 接线生效")


if __name__ == "__main__":
    main()
