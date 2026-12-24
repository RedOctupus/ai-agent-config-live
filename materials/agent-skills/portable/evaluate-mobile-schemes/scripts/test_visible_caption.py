#!/usr/bin/env python3
"""R-4-18 逐证据可见图注简单回归：合成红绿（无注/同注/模板注必 FAIL，特异注必过，录屏只结论必过）。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bind_report import visible_caption_errors

U = "http://127.0.0.1:8799/eval-runs/env/"
HEAD = ("## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n")
CAP1 = "TXT1 核 h.txt 第3行违规69：为什么贴证拒绝子句，看第3行计数，结论拒绝成立。"
CAP2 = "图1 为什么贴证重置分支：看重置后计数仍9且天气在列，结论重置未恢复默认排除。"
CAPMP4 = "录屏1 结论：冷启动十轮首屏均稳定渲染，无崩溃。"


def row(rid, ev, prev):
    return f"| {rid} | G | 等权 | 2 | {ev} | 甲。乙。丙。丁。复核见 {rid} | {prev} |\n"


def evrow(rid, ev, note):
    return f"| {rid} | 2 | {ev} | {note} |\n"


def main():
    errs = []
    green = (HEAD + row("R1", CAP1, f"[TXT1]({U}h.txt)")
             + "## 证据\n### m（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
             + evrow("R2", f"[预览]({U}x.png) `/eval-runs/env/x.png`", CAP2))
    if visible_caption_errors(green):
        errs.append(f"green 应过却报: {visible_caption_errors(green)[:2]}")
    red1 = (HEAD + row("R1", "见证据节同行截图与读回", f"[TXT1]({U}h.txt)")
            + "## 证据\n### m（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
            + evrow("R2", f"[预览]({U}x.png)", CAP2))
    e = visible_caption_errors(red1)
    if not any("仅指针" in x for x in e):
        errs.append("red1 无注未被抓")
    red2 = (HEAD + row("R1", CAP1, f"[TXT1]({U}h.txt)") + row("R2", CAP1, f"[TXT1]({U}h2.txt)")
            + "## 证据\n### m（≤2）\n")
    e = visible_caption_errors(red2)
    if not any("全等" in x for x in e):
        errs.append("red2 同注未被抓")
    red3 = (HEAD + row("R1", "图1 为什么贴：该条判档的直接观察面／怎么看：对照理由中的计数、状态与几何读回", f"[图1]({U}x.png)")
            + "## 证据\n### m（≤2）\n")
    e = visible_caption_errors(red3)
    if not any("笼统" in x for x in e):
        errs.append("red3 模板注未被抓")
    greenmp4 = (HEAD + row("R3", CAPMP4, f"[录屏1]({U}r3.mp4)") + "## 证据\n### m（≤2）\n")
    if visible_caption_errors(greenmp4):
        errs.append(f"录屏只结论应过却报: {visible_caption_errors(greenmp4)[:2]}")
    print("VISIBLE-CAPTION", "OK" if not errs else errs)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())