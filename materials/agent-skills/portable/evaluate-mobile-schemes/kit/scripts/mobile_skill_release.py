"""Offline, local-only SOP selector for this self-contained workspace."""
import argparse
import hashlib
import json
from pathlib import Path

PROJECT=Path(__file__).resolve().parent.parent
NAME="evaluate-mobile-schemes"
SOURCE=PROJECT/"skills"/NAME
VERSION="v3.3.1"
SOP_FILES={"agents":"AGENTS.md", "manager":"docs/memory/FLOW.md",
           "contract":"docs/memory/FRAMEWORK.md", "lead":"templates/mobile-review/LEAD.md",
           "assistant":"templates/mobile-review/ASSISTANT.md", "shell":"templates/mobile-review/lead.sh"}
SOP_HELPERS={"report":"scripts/review_help.py", "desk":"scripts/review_desk.py",
             "reads":"scripts/lead_reads.py","bridge":"scripts/lead_reads.js"}


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def canonical(root):
    require(root.resolve()==root and not root.is_symlink(),"请提供真实目录 "+str(root))


def original_case(root,version):
    canonical(root)
    folder=root/"review"
    data=folder/"state.json"
    digest=folder/"state.sha256"
    for path in (data,digest):
        canonical(path)
        require(path.is_file(),"未找到本单开工记录，请核原目录")
    raw=data.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==digest.read_text().strip(),"本单记录摘要不符，请重核")
    state=json.loads(raw)
    require(isinstance(state,dict) and state.get("root")==str(root) and state.get("workflow")=="2.11",
            "本单目录或轮次不符，保留原委托")
    started=state.get("workflow_release")
    mode=state.get("flow")
    require(version==VERSION and started==VERSION[1:] and mode in ("observe","enforce"),
            "分发版只接同版工作区。请保留原始委托和时钟")
    return dict(started=VERSION,mode=mode)


def select_sop(case=None):
    version=VERSION
    run=original_case(case,version) if case is not None else {}
    target=source=SOURCE
    base=PROJECT
    paths={key:base/name for key,name in SOP_FILES.items()}
    if version==VERSION:
        paths["route"]=base/"templates/mobile-review/route.sh"
        paths["assistant_shell"]=base/"templates/mobile-review/assist.sh"
        for key,path in (paths|{k:base/name for k,name in SOP_HELPERS.items()}).items():
            canonical(path)
            marker=f"mobile-sop:{VERSION}:{key}"
            line="<!-- "+marker+" -->" if path.suffix==".md" else ("// " if path.suffix==".js" else "# ")+marker
            require(path.is_file() and line in path.read_text().splitlines()[:3],
                    "项目未配齐 v3 SOP，检查 "+key)
        tech=source/"scripts/review_technical.py"
        require("# 移动端测评 · "+VERSION in (source/"SKILL.md").read_text().splitlines()[:12]
                and (source/"scripts/review_attention.py").is_file()
                and tech.is_file() and f'RELEASE="{VERSION[1:]}"' in tech.read_text().splitlines(),
                "技能版本与 v3 SOP 不符")
    return dict(version=version,workspace=str(PROJECT),project=str(base),skill=str(target/"SKILL.md"),
                scripts=str(target/"scripts"),**{k:str(p) for k,p in paths.items()},**run)



def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=("status","sop"),nargs="?",default="sop")
    ap.add_argument("--root",type=Path)
    args=ap.parse_args()
    files=json.loads((PROJECT/"release-files.json").read_text())
    for key,value in files.items():
        file=PROJECT/key
        require(file.is_relative_to(PROJECT) and file.resolve()==file and file.is_file() and
                hashlib.sha256(file.read_bytes()).hexdigest()==value,"工作区文件缺失或变化 "+key)
    print(json.dumps(select_sop(case=args.root),ensure_ascii=False))

if __name__=="__main__":
    main()
