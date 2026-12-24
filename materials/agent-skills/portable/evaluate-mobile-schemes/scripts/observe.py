#!/usr/bin/env python3
"""硬门闸·测量有效性（替代思考门闸1问2/4/5+问3的稳定部分）：
dump 卫生(rm+saved+XML fallback)、前景 bundle、确认框/遮罩/系统弹窗检测、排他节点屏幕分类、双 dump 稳定判定。
用法: python3 observe.py --target T --tag NAME [--stable-secs 2] [--allow-confirm] [--allow-system-dialog]
输出 JSON verdict；valid=false 时该观察不得计入证据（exit 1）。节点全树落盘 <--out>/NAME.json。"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HDC_DEFAULT = "/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"
EXPECT_PKG_DEFAULT = "org.kiwix.kiwixmobile"
SYS_DIALOG = ("com.ohos.notificationdialog", "com.huawei.hmos.permissionmanager")
EXCLUSIVE_DEFAULT = [("language", ["language_title"]), ("settings", ["settings_title"]),
             ("reader", ["reader_book_id", "reader_empty"]), ("library", ["library_count"]),
             ("explore", ["explore_result_count"]), ("intro", ["intro_page"]),
             ("shell", ["nav_explore", "drawer_open"])]


def hdc(t, *a, timeout=25):
    return subprocess.run([HDC, "-t", t, *a], text=True, capture_output=True, timeout=timeout)


def dump(t, tag, out):
    hdc(t, "shell", f"rm -f /data/local/tmp/{tag}.json")
    r = hdc(t, "shell", f"uitest dumpLayout -p /data/local/tmp/{tag}.json")
    ns = None
    if "saved" in (r.stdout or "").lower():
        hdc(t, "file", "recv", f"/data/local/tmp/{tag}.json", str(out / f"{tag}.json"))
        try:
            dd = json.load(open(out / f"{tag}.json"))
            ns = []

            def w(n):
                if isinstance(n, dict):
                    a = n.get("attributes", n)
                    b = a.get("bounds")
                    if isinstance(b, str):
                        a = dict(a)
                        a["bounds"] = [int(x) for x in re.findall(r"-?\d+", b)]
                    ns.append(a)
                    for c in n.get("children", []):
                        w(c)
                elif isinstance(n, list):
                    for c in n:
                        w(c)
            w(dd)
        except Exception:
            ns = None
    if ns is None:
        r2 = hdc(t, "shell", "uitest dumpLayout")
        (out / f"{tag}.xml").write_text(r2.stdout or "")
        # XML fallback: 轻量解析 id/text/bundleName 属性
        ns = [{"id": m.group(1), "text": m.group(2), "bundleName": m.group(3)}
              for m in re.finditer(r'id="([^"]*)"[^>]*text="([^"]*)"[^>]*bundleName="([^"]*)"', r2.stdout or "")]
    return ns or []


def classify(ns):
    ids = {n.get("id") for n in ns}
    for name, keys in EXCLUSIVE:
        if any(k in ids for k in keys):
            return name
    return "unknown"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--hdc", default=HDC_DEFAULT)
    ap.add_argument("--expect-pkg", default=EXPECT_PKG_DEFAULT)
    ap.add_argument("--screen-map", default=None, help="JSON {screen: [ids]}；缺省 kiwix 映射，非 kiwix 项目必给或置空跳过排他分类")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--out", default=".")
    ap.add_argument("--stable-secs", type=float, default=2.0)
    ap.add_argument("--allow-confirm", action="store_true")
    ap.add_argument("--allow-system-dialog", action="store_true")
    ap.add_argument("--against", default=None, help="基线 dump tag：设置类断言须证明可观察差（读值≠生效硬判）")
    args = ap.parse_args()
    global HDC, EXCLUSIVE
    HDC = args.hdc
    _sm = json.loads(Path(args.screen_map).read_text()) if args.screen_map else None
    if isinstance(_sm, dict):
        _sm = list(_sm.items())
    EXCLUSIVE = _sm if _sm is not None else (EXCLUSIVE_DEFAULT if args.expect_pkg == EXPECT_PKG_DEFAULT else [])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ns = dump(args.target, args.tag, out)
    time.sleep(args.stable_secs)
    ns2 = dump(args.target, args.tag + "_stable", out)
    sig = lambda ns: [(n.get("id"), n.get("text")) for n in ns if n.get("id")]
    bundles = {n.get("bundleName") for n in ns if n.get("bundleName")}
    ids = {n.get("id") for n in ns}
    issues = []
    if args.expect_pkg not in bundles:
        issues.append(f"前景非被测应用: {sorted(b for b in bundles if b)}")
    sysd = sorted(b for b in bundles if b in SYS_DIALOG)
    if sysd and not args.allow_system_dialog:
        issues.append(f"系统弹窗未处置: {sysd}（精确文本允许/不允许处置后重测）")
    confirm = [i for i in ids if i and i.startswith("confirm_")]
    if not confirm:
        # 类级识别：任意对话框容器 + 成对确认/取消按钮文本（不依赖 confirm_* id 命名）
        ok_texts = {"Close all", "Confirm", "OK", "确定", "确认", "删除", "Delete", "Close"}
        cancel_texts = {"Cancel", "取消", "Keep", "保留"}
        oks = [n for n in ns if (n.get("text") or "").strip() in ok_texts and n.get("clickable")]
        cancels = [n for n in ns if (n.get("text") or "").strip() in cancel_texts and n.get("clickable")]
        if oks and cancels:
            confirm = ["dialog:" + (oks[0].get("text") or "") + "/" + (cancels[0].get("text") or "")]
    if confirm and not args.allow_confirm:
        issues.append(f"确认框未处理: {confirm}（点 confirm_ok/cancel 后重测）")
    mask = [i for i in ids if i and i.endswith("_mask")]
    stable = sig(ns) == sig(ns2)
    if not stable:
        issues.append("状态不稳定（双 dump 不一致）：异步/动画/自动行为进行中，轮询至稳定再锁值")
    effect = None
    if args.against:
        base_path = out / f"{args.against}.json"
        if base_path.is_file():
            bns = json.load(open(base_path))
            if isinstance(bns, dict):
                bb = []

                def w2(n):
                    if isinstance(n, dict):
                        bb.append(n.get("attributes", n))
                        for c in n.get("children", []):
                            w2(c)
                    elif isinstance(n, list):
                        for c in n:
                            w2(c)
                w2(bns)
                bns = bb
            bmap = {n.get("id"): n for n in bns if n.get("id")}
            cmap = {n.get("id"): n for n in ns if n.get("id")}
            changed = [i for i in cmap if i in bmap and
                       (cmap[i].get("bounds") != bmap[i].get("bounds") or cmap[i].get("text") != bmap[i].get("text"))]
            effect = {"changed_ids": changed[:12], "changed_count": len(changed)}
            if not changed:
                issues.append("设置类断言无可观察差（读值≠生效）：与基线 --against 相比无任何节点 bounds/text 变化")
        else:
            issues.append(f"基线 dump 不存在: {base_path}")
    verdict = {"valid": not issues, "issues": issues, "screen": classify(ns),
               "foreground": sorted(b for b in bundles if b), "confirm": confirm, "mask": mask,
               "stable": stable, "effect": effect, "nodes": str(out / f"{args.tag}.json")}
    print(json.dumps(verdict, ensure_ascii=False))
    return 0 if verdict["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())