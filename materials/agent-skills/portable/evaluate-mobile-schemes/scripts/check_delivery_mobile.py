#!/usr/bin/env python3
"""移动端三方评测交付格式门（模型名分列版）。
检查：逐项表（模型名列）→ ≤2 档每项每模型有证据（截图绝对路径且存在/或指针+说明）→ 评语≥3 条 100–200 字且提及模型名。
只查格式与文件存在，不证明截图内容或评分正确。
用法: python3 check_delivery_mobile.py <report.md> --task-root <题目录> [--models a,b,c]"""
import argparse
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

IMAGE = re.compile(r'!\[[^\]]*\]\(<?([^)>]+)>?\)')
POINTER = re.compile(r'`([^`]+\.(?:json|jpeg|jpg|png|log|txt|xml|mp4))`')
ID_PREFIX_DEL = re.compile(r"^(R|VIS|SEM|INT|ADP)-?\d+$")
from evidence_terms import JARGON as _J, PROCESS_WORDS as _P
from rubric_ids import index_rubrics
from evidence_rules import can_use_text_evidence, has_text_evidence
JARGON = re.compile(_J.pattern + "|" + _P.pattern)


def sections(text):
    found, name = {}, None
    for line in text.splitlines():
        if line.startswith('## '):
            name = line[3:].strip()
            found[name] = []
        elif name is not None:
            found[name].append(line)
    return found


def score_of(cell):
    cell = cell.strip().strip('*').strip()
    nums = re.findall(r'\d+(?:\.\d+)?', cell)
    return min(float(n) for n in nums) if nums else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('report')
    ap.add_argument('--task-root', default=None)
    ap.add_argument('--models', default=None)
    ap.add_argument('--records', default=None)
    ap.add_argument('--rubric', default=None)
    args = ap.parse_args()
    text = Path(args.report).read_text(encoding='utf-8')
    root = Path(args.task_root).resolve() if args.task_root else None
    errors = []
    rmap = None
    if args.rubric:
        rmap, _, rub_err = index_rubrics(json.loads(Path(args.rubric).read_text()))
        if rub_err:
            errors.append(rub_err)
    sec = sections(text)
    score_sec = next((v for k, v in sec.items() if '逐项分数' in k), None)
    if score_sec is None:
        errors.append('缺少「逐项分数与证据」节')
        score_sec = []
    models = args.models.split(',') if args.models else None
    if models is None:
        for line in score_sec:
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if len(cells) >= 7 and re.match(r'^(R|VIS|SEM|INT|ADP)', cells[0]):
                errors.append('列结构不明确（≥7列）：请显式传 --models，拒绝自动猜列')
                models = []
                break
    hdr = next((l for l in score_sec if l.strip().startswith('|') and '编号' in l), None)
    sep = next((l for l in score_sec if re.match(r'^\|[\s:|-]+\|$', l.strip())), None)
    if hdr and sep:
        nh, ns = len(hdr.strip().strip('|').split('|')), len(sep.strip().strip('|').split('|'))
        for line in score_sec:
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if len(cells) >= 6 and ID_PREFIX_DEL.match(cells[0]):
                if len(cells) != nh or nh != ns:
                    errors.append(f'{cells[0]}: 表头{nh}/分隔{ns}/数据{len(cells)}列不一致')
                break
    rows = []
    for line in score_sec:
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 6 or not re.match(r'^(R|VIS|SEM|INT|ADP|项)', cells[0]):
            if models is None and len(cells) >= 6 and cells[0] in ('项', 'R', 'ID'):
                models = [c for c in cells[3:6]]
            continue
        if models is None and len(cells) >= 7:
            models = cells[3:6]
        if models is None:
            continue
        item = cells[0]
        scores = cells[3:3 + len(models)]
        evidence = cells[3 + len(models)] if len(cells) > 3 + len(models) else ''
        if len(evidence) < 8:
            errors.append(f'{item}: 证据列缺失或过短')
        if JARGON.search(evidence):
            errors.append(f'{item}: 证据含过程词/内部术语，写"做了什么→看到什么"')
        rows.append((item, dict(zip(models, scores))))
    if not rows:
        errors.append('逐项表未解析到行（列：项|维度|权重|模型×N|证据）')
    if models is None:
        errors.append('未识别模型名列')
        models = []
    # 证据节：### 模型名 下的表行 | 项 | 档 | 图/指针 | 说明 |
    ev_sec = next((v for k, v in sec.items() if '证据' in k and '逐项' not in k), [])
    provided = {}
    current = None
    for line in ev_sec:
        h = re.match(r'^###\s+(.+?)（', line.strip())
        if h:
            current = h.group(1).strip()
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if current and len(cells) >= 4 and re.match(r'^(R|VIS|SEM|INT|ADP)', cells[0]):
            imgs = IMAGE.findall(cells[2])
            ptrs = POINTER.findall(cells[2])
            desc = cells[3] if len(cells) > 3 else ''
            provided[(current, cells[0])] = (imgs, ptrs, desc)
    for item, sc in rows:
        for m in models:
            v = score_of(sc.get(m, ''))
            if v is None or v > 2:
                continue
            rec = None
            if args.records and rmap is not None:
                rp = Path(args.records) / m / f'{item}.json'
                if rp.is_file():
                    rec = json.loads(rp.read_text())
            text_alternative = bool(rec and can_use_text_evidence(rec, rmap.get(item, {}))
                                    and has_text_evidence(rec))
            native_preview = bool(rec and any(x.get('preview') == 'native' for x in rec.get('artifacts', [])))
            key = (m, item)
            if key not in provided:
                errors.append(f'{item} {m}={sc.get(m)}: ≤2 档但证据节缺该行')
                continue
            imgs, ptrs, desc = provided[key]
            if not imgs and not ptrs:
                errors.append(f'{item} {m}: ≤2 档证据须截图或文件指针')
            if len(desc) < 4:
                errors.append(f'{item} {m}: 证据说明过短')
            if JARGON.search(desc):
                errors.append(f'{item} {m}: 证据说明含内部标识（人话层）')
            for p in imgs + ptrs:
                if p.startswith("data:"):
                    errors.append(f'{item} {m}: 禁 base64 自包含内嵌')
                    continue
                if native_preview and p.startswith("workspace:"):
                    continue
                path = Path(p)
                if not path.is_absolute():
                    errors.append(f'{item} {m}: 证据须绝对路径: {p}')
                elif not path.is_file():
                    errors.append(f'{item} {m}: 证据文件不存在: {p}')
                elif root and not path.resolve().is_relative_to(root):
                    errors.append(f'{item} {m}: 证据不在本题目录内: {p}')
    # 评语
    csec = next((v for k, v in sec.items() if '评语' in k), [])
    comments = [l.strip() for l in csec if re.match(r'^\d+\.\s', l.strip())]
    if len(comments) < 3:
        errors.append(f'评语少于3条（现有{len(comments)}）')
    for i, c in enumerate(comments, 1):
        body = re.sub(r'^\d+\.\s*\*\*[^*]+\*\*[：:]\s*', '', c)
        n = len(re.sub(r'\s|\*', '', body))
        if not 100 <= n <= 200:
            errors.append(f'评语{i}: 正文{n}字，须100–200字')
        if sum(1 for m in models if m in body) < min(2, len(models)):
            errors.append(f"评语{i}: 须至少提及{'本模型名' if len(models) == 1 else '两个模型名'}")
    # 0/1 档内嵌原图强制（v2.6 I2）：每个 ≤1 档项须在该模型内嵌节有对应图
    emb_sec = {}
    cur = None
    for line in text.splitlines():
        h = re.match(r'^###\s+(.+?)\s+0/1 档原图', line.strip())
        if h:
            cur = h.group(1).strip()
            emb_sec[cur] = []
        elif cur and line.strip().startswith('!['):
            emb_sec[cur].append(line)
    for item, sc in rows:
        for m in models:
            v = score_of(sc.get(m, ''))
            if v is not None and v <= 1:
                rec = None
                if args.records and rmap is not None:
                    rp = Path(args.records) / m / f'{item}.json'
                    if rp.is_file():
                        rec = json.loads(rp.read_text())
                text_alternative = bool(rec and can_use_text_evidence(rec, rmap.get(item, {}))
                                        and has_text_evidence(rec))
                has_media = True if rec is None else any(x.get('kind') in {'png', 'jpeg', 'mp4'} for x in rec.get('artifacts', []))
                if text_alternative and not has_media:
                    continue
                if not any(re.search(r'!\[[^\]]*(?<![A-Z0-9])' + re.escape(item) + r'(?![0-9])', i) for i in emb_sec.get(m, [])):
                    errors.append(f'{item} {m}: 0/1 档须在该模型内嵌节有对应原图')
    print(json.dumps({'passed': not errors, 'errors': errors,
                      'scope': '只检查格式与文件存在，不证明截图内容或评分正确'}, ensure_ascii=False, indent=1))
    return 0 if not errors else 1


if __name__ == '__main__':
    sys.exit(main())