"""候选仅在来源产物验证过。跨产物只提供方法参考，不复制可运行探针。"""
import argparse
import sys
import json
from pathlib import Path
from assessment_modes import load, sha, inside, require
from attempt_guard import history, operation_bundle, unresolved


def candidates(manifest, platform, node):
    root = manifest.resolve().parent
    man = load(manifest)
    folder = root/"preflight"
    audit = man["calibration"]["attempt_audit"]
    for name in ("attempts.jsonl", "exploration.json", "calibration-progress.json"):
        require(sha(folder/name) == audit[name], "source audit changed")
    rows = history(folder)
    require(not unresolved(rows), "failed calibration")
    found = []
    for i in range(0, len(rows), 2):
        start, end = rows[i:i+2]
        files = start.get("operation_files")
        if not files or not end["ok"]:
            continue
        require(operation_bundle(folder, rows[:i], start["key"], start["retry"]) == files,
                "replay changed")
        require(all(man["probes"].get(k) == v for k,v in files.items()), "not frozen")
        base = root/"experience/operations"/str(i)
        manual = load(base/"manual.json")
        if manual["platform"] == platform and manual["node"] == node:
            found.append(dict(source=str(base/"operation.py"), sha256=sha(base/"operation.py"),
                              initial=manual["initial"], expected=manual["expected"],
                              artifact=manual["artifact"], node=node, platform=platform,
                              scope="同产物已验证路径可复用，跨产物仅供参考通用操作"))
    return found


def stage(item, root):
    root = root.resolve()
    require(not (root/"preflight-manifest.json").exists(), "already frozen")
    require((root/"preflight/exploration.json").is_file(), "explore target first")
    dest = inside(root, "reuse/"+item["sha256"])
    source = Path(item["source"])
    require(sha(source) == item["sha256"], "script changed")
    target = load(root/"preflight/exploration.json").get("artifact")
    dest.mkdir(parents=True, exist_ok=False)
    same = bool(target and target == item["artifact"])
    filename = "operation.py" if same else "operation.reference.txt"
    (dest/filename).write_bytes(source.read_bytes())
    origin = dict(item, usage="same-artifact-candidate" if same else "reference-only", file=filename)
    (dest/"origin.json").write_text(json.dumps(origin, ensure_ascii=False, indent=2))
    return dest


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, action="append", required=True)
    p.add_argument("--node", required=True)
    p.add_argument("--platform", choices=("android", "harmonyos"), required=True)
    p.add_argument("--into", type=Path)
    p.add_argument("--select")
    a = p.parse_args()
    try:
        items = [it for m in a.manifest for it in candidates(m, a.platform, a.node)]
        if a.into or a.select:
            selected = [it for it in items if it["sha256"] == a.select]
            require(a.into and len(selected) == 1, "select one source and destination")
            dest = stage(selected[0], a.into)
            if (dest/"operation.reference.txt").exists():
                print("跨产物仅供参考通用操作。先手操当前路径，不得直接运行旧业务脚本。", file=sys.stderr)
            print(dest)
        else:
            print(json.dumps(items, ensure_ascii=False, indent=2))
    except (ValueError, TypeError, KeyError, OSError, SyntaxError) as exc:
        p.error(str(exc))
