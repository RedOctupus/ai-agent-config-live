"""Local, portable illustrated report. Archived runs acquire no new scoring evidence."""
from base64 import b64encode
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

import review_report as report
import review_publication as publication
import review_visual as visual
from rubric_ids import hard


def h(value):
    return escape(str(value),quote=True)


def url(root,state,name):
    path = report.original(root,state,name)
    return quote(os.path.relpath(path,root/"review"))


def nodes(value):
    if isinstance(value,list):
        for entry in value:
            yield from nodes(entry)
    elif isinstance(value,dict):
        yield value.get("attributes",value)
        yield from nodes(value.get("children",[]))


def extract(root,row,ref):
    """A visible value must come from the original, never from the caption or user HTML."""
    name = ref["file"]
    if not (name in row.get("hashes",{}) and name.startswith("evidence/") and name.endswith(".json")
            and ".." not in Path(name).parts and (root/name).resolve()==root/name
            and visual.checksum(root/name)==row["hashes"][name]):
        raise ValueError("摘录须指向本项已校验的 JSON 原件")
    data = json.loads(publication.verified_bytes(root/name,row["hashes"][name]))
    if "id" in ref:
        target = ref["id"]
        matches = [n["text"] for n in nodes(data) if n.get("id")==target and "text" in n]
        if not target or len(matches)!=1:
            raise ValueError(f"控件未唯一匹配 {name} {target}")
        value = matches[0]
    else:
        value = data
        for step in ref["keys"]:
            value = value[step]
        target = " / ".join(map(str,ref["keys"]))
    if not isinstance(value,(str,int,float)) or not isinstance(ref["label"],str):
        raise ValueError("摘录只显示单个原始值及其位置")
    return target,value


def prepare(root,state,labels):
    manifest = {}
    if labels is not None:
        if not isinstance(labels,dict):
            raise ValueError("需要按题号提供补充材料")
        for rid,record in labels.items():
            if not isinstance(record,dict):
                raise ValueError("逐题填写截图和说明")
            images = {k:v for k,v in record.items() if k not in ("@note","@extracts")}
            manifest.update(visual.build_manifest(root,state,{rid:images}))
            manifest[rid].update(note=record.get("@note",""),extracts=record.get("@extracts",[]))
    elif (root/"review/screens.json").is_file():
        path = root/"review/screens.json"
        if path.is_symlink():
            raise ValueError("补充清单路径异常")
        data = json.loads(path.read_text())
        manifest = {rid:record for rid,record in data.items() if rid in state["items"] and
                    record.get("row_sha256")==report.fingerprint(state["items"][rid])}
    return manifest


def grade_label(row, state, rid):
    tier = row.get("tier")
    label = f"{tier} 档" if tier is not None else "未判"
    final = report.human_scores(state).get(rid)
    return f"原判 {label} · 人工定档 {final} 档" if final is not None else label


def corrections(root, state, rid, *, html=False):
    for entry in state.get("feedback",[]):
        if entry["id"]!=rid:
            continue
        tier = entry.get("tier")
        label = "人工反馈" if tier is None else f"人工定档 {tier} 档"
        note = f"{entry['at']} · {label}　{entry['note']}"
        if entry.get("issue"):
            note += "　"+entry["issue"]
        ref = ""
        if entry.get("file"):
            path = url(root,state,entry["file"])
            ref = (f'　<a href="{path}">反证原件 ↗</a>' if html else f"　[反证原件]({path})")
            ref += " · SHA-256 " + entry["sha"]
        if entry.get("unavailable"):
            note += "　反证原件待核"
        yield ('<p class="warn">'+h(note)+ref+'</p>' if html else "> "+report.clean(note)+ref)


def display(root,state,rid,name):
    return quote(os.path.relpath(state["_media"][(rid,name)],root/"review"))


def picture(root,state,rid,name,label,is_extra):
    path = state["_media"][(rid,name)]
    link = url(root,state,name)
    if visual.still(name):
        ext = path.suffix.lower()[1:].replace("jpg","jpeg")
        content = publication.verified_bytes(path,path.stem)
        src = "data:image/"+ext+";base64,"+b64encode(content).decode("ascii")
        el = f'<a class="zoom" href="{link}" aria-label="放大截图"><img loading="lazy" src="{src}" alt="{h(label)}"></a>'
        tag = "辅助定位" if is_extra else "原判截图"
    else:
        el = f'<video controls playsinline preload="none" src="{display(root,state,rid,name)}"></video>'
        tag = "连续视频"
    return (f'<figure>{el}<figcaption><small>{tag}</small> {h(label.removeprefix("补充截图 · "))}'
            f' · <a target="_blank" rel="noopener" href="{link}">原件 ↗</a></figcaption></figure>')


def card(root,state,rid,spec,data,extra,inventory,picks):
    row = state["items"].get(rid,{})
    focus,other = visual.shortlist(row,extra,picks)
    files = focus+other
    media = [(k,v) for k,v in files if visual.still(k) or visual.recording(k,v)]
    title = str(spec.get("rubric") or spec.get("title") or spec.get("action") or rid).split("：",1)[0]
    is_gate = hard(spec) or spec.get("hard_gate")
    tier = row.get("tier")
    trial = row.get("tier3",{})
    grade = grade_label(row,state,rid)
    flag = ("gate" if is_gate else "primary" if rid in inventory["images"] or rid in inventory["recordings"]
            else "extra" if media else "text")
    missing = rid in inventory['no_recording']
    chips = ["硬门槛" if is_gate else report.basis(row)]
    if trial.get("outcome"):
        chips.append("三档复查 · "+trial["outcome"])
    if missing:
        chips.append("缺连续视频")
    if rid in inventory["unchecked"]:
        chips.append("原件待目验")
    if rid in inventory["no_screenshot"]:
        chips.append("原判未附要求的截图")
    if flag=="text":
        chips.append("无画面")
    if flag=="extra":
        chips.append("仅有补充截图")
    left = [f'<header><b>{h(rid)}</b><h2>{h(title)}</h2><em>{h(grade)}</em></header>',
            '<div class="tags">'+''.join(f"<span>{h(chip)}</span>" for chip in chips)+'</div>',
            '<p class="reason">'+h(row.get("why") or row.get("gap") or "尚无判档记录")+'</p>']
    left.extend(corrections(root,state,rid,html=True))
    for name,note in row.get("external",{}).items():
        left.append('<p class="warn"><strong>跨应用动作</strong>　'+h(name)+" · "+h(note)+"</p>")
    for label,body in (("画面限制",row.get("visual_gap")),("复核提示",data.get("note"))):
        if body:
            left.append(f'<p class="warn"><strong>{label}</strong>　{h(body)}</p>')
    details = ""
    for key,gap in state.get("verification",{}).get("open",{}).items():
        if key.split(".")[0]==rid:
            left.append(f'<p class="warn"><strong>待核 {h(key)}</strong>　{h(gap)}</p>')
    if visual.picture_requirements(spec):
        left.append('<p class="capture-req"><strong>量表要求的截图</strong>　'+
                    h("、".join(visual.picture_requirements(spec)))+'</p>')
    for label,body in (("实测记录",row.get("observed")),("推断",row.get("inferred")),
                       ("原档要求",spec.get("anchors",{}).get(str(tier))),
                       ("三档要求",spec.get("anchors",{}).get("3")),("本轮尝试",trial.get("action")),
                       ("复核方法",row.get("review") or row.get("follow"))):
        if body:
            details+=f"<h3>{label}</h3><p>{h(body)}</p>"
    if details:
        left.append('<details><summary>查看实测记录、推断和档位要求</summary>'+details+"</details>")
    if files:
        refs = []
        for name,label in files:
            kind = ("截图采样合成，不能作录屏" if report.video(name) and not visual.recording(name,label)
                    else Path(name).suffix[1:].upper())
            refs.append(f'<li><a target="_blank" rel="noopener" href="{url(root,state,name)}">{h(label)}</a>'
                        f'<small>{h(kind)} · {h(Path(name).name)}</small></li>')
        left.append(f'<details><summary>所有原件与定位材料 · {len(files)} 份</summary><ol>'+''.join(refs)+'</ol></details>')
    right = ""
    if media:
        right = '<div class="strip">'+''.join(picture(root,state,rid,k,v,k in extra) for k,v in media)+'</div>'
    facts = []
    for ref in data.get("extracts",[]):
        key,value = extract(root,row,ref)
        text = h(value) if value!="" else "<i>空字符串</i>"
        facts.append(f'<a href="{url(root,state,ref["file"])}" target="_blank" rel="noopener">'
                     f'<small>{h(ref["label"])} ↗</small><strong>{text}</strong><code>{h(key)}</code></a>')
    if facts:
        right += '<div class="values"><h3>原件摘录 · 按字段核对</h3>'+''.join(facts)+'</div>'
    elif not media and row.get("observed"):
        right = '<div class="values"><h3>执行方实测记录</h3><p>'+h(row["observed"])+"</p></div>"
    key = " ".join((rid,title,str(row.get("why","")),str(data.get("note",""))))
    return (f'<article id="{h(rid)}" data-kind="{flag}" data-missing="{int(missing)}" data-key="{h(key)}">'
            f'<div class="text">{"".join(left)}</div><div class="proof">{right}</div></article>')

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f3f5f4;color:#183238;font:15px/1.72 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;overflow-wrap:anywhere}
a{color:#006a65;text-underline-offset:4px}small,code{font-size:12px;color:#55716f}main,nav>div{max-width:1290px;margin:auto;padding:0 32px}
.hero{display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:40px 0 22px}h1,h2,h3,p{margin:0}h1{font-size:clamp(26px,3vw,40px);letter-spacing:-.02em;line-height:1.35}h2{font-size:21px;line-height:1.4}h3{font-size:14px;letter-spacing:.03em}
.hero strong{display:block;font:600 38px/1.15 ui-rounded,system-ui;color:#075e56;letter-spacing:-1px}.hero small{display:block;margin:5px 0}.hero>div:last-child{text-align:right}
.stats{display:grid;grid-template-columns:repeat(4,1fr);background:#063f41;color:#fff;border-radius:17px;padding:21px 0}.stats div{padding:0 24px;border-left:1px solid #ffffff38}.stats div:first-child{border:none}
.stats b{display:block;font:550 30px/1.25 system-ui}.stats span{font-size:13px;color:#d7ece6}.intro{font-size:14px;line-height:1.8;padding:16px 3px;color:#455f5f}
nav{position:sticky;top:0;z-index:4;background:#f3f5f4f5;border-bottom:1px solid #dce2e2}nav>div{display:flex;flex-wrap:wrap;align-items:center;gap:7px;padding-block:12px}
button,input{font:inherit;font-size:14px;color:#244c4e;background:white;border:1px solid #d6e0df;border-radius:30px;padding:6px 15px;cursor:pointer}input{cursor:text;margin-left:auto;width:180px}button:hover,button[aria-pressed=true]{background:#075c58;color:white}
article{display:grid;grid-template-columns:1fr 1fr;gap:28px;align-items:start;background:white;border:1px solid #dfe7e5;padding:27px;border-radius:17px;margin:20px 0;scroll-margin-top:110px}
[hidden]{display:none!important}article:target{outline:3px solid #599d91}.tags,header{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.tags{margin:12px 0}.tags span{background:#ecf3f1;font-size:12px;padding:2px 9px;border-radius:5px}
header b{color:#08776f;font:600 16px ui-monospace,monospace}em{margin-left:auto;color:#075754;background:#dbf1e9;border-radius:7px;padding:3px 10px;font-weight:600;font-style:normal}.reason{font-size:16px;margin-bottom:18px}
.capture-req{font-size:13px;color:#436263;background:#f1f6f6;padding:8px 12px;margin:12px 0}
.warn{background:#fff6e9;color:#754d16;font-size:14px;padding:11px 14px;border-left:3px solid #d59543;margin:14px 0}details{padding:10px 0;border-top:1px solid #e4ebe9}summary{cursor:pointer;color:#13645d;font-weight:500}details p,details li{font-size:14px;margin:6px 0 12px}details h3{margin-top:10px}ol{padding-left:24px}li small{display:block}
.proof,.text{min-width:0}.strip{display:flex;gap:13px;overflow:auto;scroll-snap-type:x proximity;padding:15px;background:#f1f5f4;border-radius:14px;scrollbar-width:thin}
figure{flex:0 0 calc((100% - 13px)/2);text-align:center;scroll-snap-align:start;margin:0;min-width:0}figure:only-child{flex-basis:100%}
figure img,video{width:100%;max-height:394px;object-fit:contain;display:block;border-radius:6px}figure img{cursor:zoom-in}figcaption{font-size:13px;color:#3b5959;padding:8px 0 3px}figcaption small{font-weight:600;color:#08776f}
.values{padding:18px 20px;border-radius:13px;background:#f0f5f4;margin-bottom:10px}.values a{display:block;text-decoration:none;border-top:1px solid #d7e4df;padding:9px 0}.values a:hover strong{text-decoration:underline}.values strong,.values code{display:block}.values strong{white-space:pre-wrap}.values h3{margin-bottom:8px}.values p{max-height:310px;overflow:auto;font-size:14px}
dialog{max-width:96vw;max-height:97vh;padding:12px;border:0;border-radius:14px}dialog::backdrop{background:#001e21c9}dialog img{max-width:87vw;max-height:78vh;display:block;object-fit:contain;margin:auto}dialog footer{display:flex;gap:14px;align-items:center;justify-content:space-between;padding-top:6px;font-size:13px;max-width:84vw}footer button{flex-shrink:0}
@media(max-width:850px){main,nav>div{padding-inline:13px}.stats{grid-template-columns:1fr 1fr;row-gap:12px}.stats div{padding:0 13px}.hero{padding-top:21px;flex-wrap:wrap}.hero strong{font-size:26px}article{grid-template-columns:1fr;padding:17px;gap:13px}input{width:140px;margin-left:0}nav{position:static}button{font-size:13px;padding:5px 10px}.strip{padding:10px}h2{font-size:19px}}
@media print{nav,dialog,details{display:none}article{break-inside:avoid}.strip{flex-wrap:wrap}.stats,.stats span{color:#193f41}}
"""
SCRIPT = """
const $=q=>document.querySelector(q), cards=[...document.querySelectorAll('article')];
let filter='all';
function apply(){
 const q=$('input').value.trim().toLowerCase();
 for(const card of cards){
   const d=card.dataset;
   card.hidden=!((filter==='all'||d.kind===filter||(filter==='missing'&&d.missing==='1'))&&d.key.toLowerCase().includes(q));
 }
 $('#count').textContent=cards.filter(c=>!c.hidden).length+' 项';
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{
 document.querySelectorAll('nav button').forEach(btn=>btn.setAttribute('aria-pressed',String(btn===b)));
 filter=b.dataset.filter;apply();$('nav').scrollIntoView();
});
$('input').oninput=apply;
const dlg=$('dialog');
if(dlg.showModal) document.querySelectorAll('.zoom').forEach(a=>a.onclick=e=>{
 if(e.metaKey||e.ctrlKey)return;
 e.preventDefault();
 const img=a.querySelector('img');$('dialog img').src=img.src;$('dialog img').alt=img.alt;
 $('dialog span').textContent=img.alt;$('dialog a').href=a.href;dlg.showModal()
});
$('dialog button').onclick=()=>dlg.close();dlg.onclick=e=>{if(e.target===dlg)dlg.close()};
"""

def compact_copy(root,state,specs,order,manifest,supp,picks,inventory,added,blank):
    """Lightweight alternative for local Markdown readers that limit HTML size or scripting."""
    clean = report.clean
    info = report.summary(state,specs)
    lines = ["# "+clean(state["model"])+" · 图文复核","",
             "**量表加权初评 "+(info["score"] or "—")+"**　·　[交互图文版](visual.html)　·　[原始报告与全部原件](review.md)","",
             "原判记录　"+visual.overview(inventory)+"。"]
    if info["revised_score"]:
        lines += ["","**人工修订后加权结果 "+info["revised_score"]+"**，其余项沿用初评。"]
    if state["_unavailable"]:
        lines += ["","**原件待核，已撤下失效引用**　"+"、".join(state["_unavailable"])]
    for key,message in (("no_screenshot","量表要求截图但尚未附图"),("unchecked","画面未逐件确认")):
        if inventory[key]:
            lines += ["",message+"　"+"、".join(inventory[key])]
    if added:
        lines += ["",f"**当前 {inventory['business']-len(blank)} 项可看画面**，含补充定位 {len(added)} 项。补充截图仅说明可见状态，未参与原判。"]
    if blank:
        lines += ["","仍无画面　"+"、".join(blank)+"。"]
    if inventory["no_recording"]:
        lines += ["","涉及录制或逐帧、未附连续视频　"+"、".join(inventory["no_recording"])+"。"]
    for rid in sorted(specs,key=order):
        spec = specs[rid]
        row = state["items"].get(rid,{})
        data = manifest.get(rid,{})
        extra = supp.get(rid,{})
        title = str(spec.get("rubric") or spec.get("title") or spec.get("action") or rid).split("：",1)[0]
        tier = row.get("tier")
        grade = grade_label(row,state,rid)
        lines += ["",f"## {rid}　{clean(title)} · {grade}","",clean(row.get("why") or row.get("gap") or "待核")]
        lines.extend(corrections(root,state,rid))
        if visual.picture_requirements(spec):
            lines += ["","**量表要求的截图**　"+clean("、".join(visual.picture_requirements(spec)))]
        if rid in inventory["unchecked"]:
            lines += ["","> 原件待执行方逐件目验。"]
        for note in (data.get("note"),row.get("visual_gap")):
            if note:
                lines += ["","> **核对提示**　"+clean(note)]
        focus,_ = visual.shortlist(row,extra,picks.get(rid,()))
        pictures,labels = [],[]
        for name,label in focus:
            target = url(root,state,name)
            caption = clean(label).replace("[","【").replace("]","】")
            if visual.still(name):
                pictures.append(f"[![{rid} 截图]({display(root,state,rid,name)})]({target})")
                labels.append(caption)
            elif visual.recording(name,label):
                lines += ["",f"[▶ {caption}]({display(root,state,rid,name)}) · [原件]({target})"]
        if pictures:
            def table(cells):
                return "| "+" | ".join(cells)+" |"
            lines += ["",table(labels),table(["---"]*len(labels)),table(pictures)]
        if data.get("extracts"):
            lines += ["","| 原件摘录 | 可见值 | 位置 |","|---|---|---|"]
            for ref in data["extracts"]:
                key,value = extract(root,row,ref)
                target = url(root,state,ref["file"])
                lines.append(f'| [{clean(ref["label"])}]({target}) | {clean(value) if value!="" else "空字符串"} | {clean(key)} |')
        elif not pictures and row.get("observed"):
            lines += ["","**实测记录**　"+clean(row["observed"])]
        if row.get("inferred") and not row.get("observed"):
            lines += ["","**推断**　"+clean(row["inferred"])]
        lines += ["",f"[查看 {rid} 其余画面、原件和判档记录](visual.html#{quote(rid)})"]
    return "\n".join(lines)+"\n"


def reviewed_extras(root,raw,view,labels,*,stage=True):
    """A bad archived supplement cannot hide good original material or block the text."""
    try:
        manifest = prepare(root,raw,labels)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        if labels is not None:
            raise
        publication.warn(view,"补充清单","screens.json")
        return {},{}
    pictures = {}
    for rid,data in manifest.items():
        if (not isinstance(data.get("images"),dict) or not isinstance(data.get("extracts",[]),list)
                or not isinstance(data.get("note",""),str)):
            if labels is not None:
                raise ValueError(f"{rid} 补充材料的图片、摘录或说明格式不符")
            publication.warn(view,rid,"补充清单")
            data.clear()
            continue
        for name,entry in data["images"].items():
            try:
                one = dict(data,images={name:entry})
                valid = visual.supplemental(root,raw,{rid:one},strict=True)
                if not valid.get(rid):
                    continue
                if raw.get("audit_version"):
                    from review_origin import check
                    check(root,raw,name,False)
                dest = publication.asset(root,name,entry["sha256"],stage)
                view["_media"][(rid,name)] = dest
                pictures.setdefault(rid,{}).update(valid[rid])
            except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
                if labels is not None:
                    raise
                publication.warn(view,rid,"补充图 "+name)
                data.pop("note",None)
        refs = []
        for ref in data.get("extracts",[]):
            try:
                extract(root,view["items"][rid],ref)
                refs.append(ref)
            except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError):
                if labels is not None:
                    raise
                publication.warn(view,rid,"字段摘录")
                data.pop("note",None)
        if labels is None:
            data["extracts"] = refs
    return manifest,pictures


def notice(root,body):
    """Replace both earlier entry points even if an archived gallery is rebuilt manually."""
    from mobile_review import write
    dest = root/"review/visual.html"
    title = body.splitlines()[0].lstrip("# ")
    text = "\n".join(body.splitlines()[1:]).strip()
    html = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>'+h(title)+'</title><style>body{margin:3rem auto;padding:0 1.5rem;max-width:48rem;'
            'font:16px/1.75 system-ui;color:#183238}h1{font-size:1.65rem;color:#8b3420}'
            'section{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#075e56}</style>'
            '<h1>'+h(title)+'</h1><p><a href="review.md">查看原稿与原件</a> · '
            '<a href="state.json">逐项记录与修订历史</a></p><section>'+h(text)+'</section></html>')
    write(dest,html)
    write(dest.with_suffix(".md"),body)
    return dict(read_first=str(root/"review/review.md"),notice=str(dest),compact=str(dest.with_suffix(".md")))


def generate(root,state,specs,labels=None,*,view=None):
    from mobile_review import write
    raw = state
    state = publication.project(root,raw,stage=True) if view is None else view
    if raw.get("halt"):
        body = report.stop_notice(root,state,specs)
        write(root/"review/review.md",body)
        result = notice(root,body)
        publication.published(root,state)
        return dict(result,unavailable=state["_unavailable"])
    manifest,supp = reviewed_extras(root,raw,state,labels)
    inventory = visual.summary(state,specs)
    added = [k for k in inventory["no_visual"] if k in supp]
    blank = [k for k in inventory["no_visual"] if k not in added]
    picks,_ = report.highlights(root,state)
    title = h(state["model"])+" · 图文复核"
    scores = report.summary(state,specs)
    score = scores["score"] or "—"
    revised = (f'<div><small>人工修订后加权结果</small><strong>{scores["revised_score"]}</strong></div>'
               if scores["revised_score"] else "")
    dest = root/"review/visual.html"
    when = datetime.fromtimestamp(state["updated"]).strftime("%Y-%m-%d %H:%M")
    overview = [(inventory['business'],"业务项"),(len(inventory["images"]),"原判附截图"),
                (len(inventory["recordings"]),"原判附连续视频"),(len(blank),"当前无画面")]
    metrics = "".join(f"<div><b>{n}</b><span>{description}</span></div>" for n,description in overview)
    details = "业务项按题计数，截图与录像可同时存在。"
    if supp:
        details += f"另有 {len(added)} 项从同轮原图补充定位。补充截图只说明图中可见状态，不计入原判。"
    if inventory["no_recording"]:
        details += "涉及录屏或逐帧采集、仍缺连续视频的项目为 " + "、".join(inventory["no_recording"])+"。"
    if inventory["no_screenshot"]:
        details += "量表要求截图但尚未附图　" + "、".join(inventory["no_screenshot"])+"。"
    if state["_unavailable"]:
        details += "原件待核，已撤下失效引用　" + "、".join(state["_unavailable"])+"。"
    details += "点击截图放大，左右滑动查看更多图。字段摘录可点回原件。"
    filters = [("all","全部"),("primary","原判有图或视频"),("extra","补充画面"),("text","无画面"),
               ("missing","缺连续视频"),("gate","硬门槛")]
    buttons = "".join(f'<button data-filter="{key}" aria-pressed="{str(key=="all").lower()}">{tag}</button>'
                      for key,tag in filters if (key!="extra" or added) and (key!="missing" or inventory["no_recording"]))
    def order(k):
        n = re.fullmatch(r"R(\d+)",k)
        return (bool(hard(specs[k]) or specs[k].get("hard_gate")),int(n[1]) if n else 999999)
    cards = "".join(card(root,state,k,specs[k],manifest.get(k,{}),supp.get(k,{}),inventory,picks.get(k,()))
                    for k in sorted(specs,key=order))
    stage = "已封稿" if state.get("closed") else "阶段快照"
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{title}</title><style>{STYLE}</style></head>
<body><main><div class="hero"><div><small>移动端测评　/　{stage}　·　{when}</small>
<h1>{title}</h1><small>{h(state['pkg'])}　·　<a href="review.md">原始报告 ↗</a>　·　<a href="rubric.json">冻结量表 ↗</a></small></div>
<div><small>量表加权初评</small><strong>{score}</strong></div>{revised}</div>
<div class="stats">{metrics}</div><p class="intro">{h(details)}</p></main>
<nav><div>{buttons}<input type="search" aria-label="查找题号或内容" placeholder="查找题号或内容">
<small id="count" aria-live="polite">{len(specs)} 项</small></div></nav>
<main>{cards}</main><dialog><img alt=""><footer><span></span><a target="_blank" rel="noopener">原件</a>
<button>关闭</button></footer></dialog><script>{SCRIPT}</script></body></html>"""
    compact = compact_copy(root,state,specs,order,manifest,supp,picks,inventory,added,blank)
    if labels is not None:
        write(root/"review/screens.json",manifest)
    write(dest,html)
    write(dest.with_suffix(".md"),compact)
    publication.published(root,state)
    return dict(gallery=str(dest),unavailable=state["_unavailable"],compact=str(dest.with_suffix(".md")),images=inventory["images"],recordings=inventory["recordings"],
                added=added,no_visual=blank,extracts=[k for k,rec in manifest.items() if rec.get("extracts")])
