"""Assistant-side inventory. Inspect source as data, never import code from a run."""
import argparse
import ast
import copy
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

BASE = Path(__file__).resolve().parents[1]
SKILL = BASE/"skills/evaluate-mobile-schemes/scripts"
SKIP = {"__pycache__","node_modules",".venv","venv","workspace","build","vendor","evidence","official","source","package"}
SCRIPT = {".py",".sh",".bash",".zsh",".js",".mjs",".ts",".swift",".command",".java",".kt"}
# Hints for human functional review. Matching a word, shape, or filename cannot approve a method.
HINTS = {
    "locate": r"tap_id|find_by_id|find_node|bounds|locate_with_scroll|\.find\(|\bfind\(|refresh.*coord",
    "transition": r"tapv\(|await_state|expect\w*|verify|tap[-_ ]?(?:check|verify)|assert.*find|assert.*text|before.+after",
    "ime": r"keyboard|keymenu|kb_top|above_kb|inputmethod|软键盘",
    "snapshot": r"(?:session|snapshot|persist\w*)\.json|run-as|haps/entry|live_snap|def snap\(|\.snap\(|state_file",
    "race": r"fixture_server|delay|\brace\b|迟到|新回|old_response|ThreadingHTTPServer",
    "capture": r"screen(?:record|cap|shot)|record_clip|def shot\(|recording|录屏|连拍",
    "input": r"input_text|inputtext|keyevent|key_event|\.text_input\(|commitText|evalime|input[ '\",]+text",
    "selection": r"\bcheck(?:ed|able)\b|isChecked|勾选|预选",
    "gesture": r"\b(?:pinch|swipe|drag|sendevent|multi_touch)\b|捏合|拖动|拖拽",
}
def sha(data):
    return hashlib.sha256(data).hexdigest()


class Shape(ast.NodeTransformer):
    """Only suggest similar implementations. Keep attribute calls and operators."""
    def __init__(self):
        self.names = {}

    def symbol(self,s):
        return self.names.setdefault(s,"v"+str(len(self.names)))

    def visit_Name(self,node):
        node.id=self.symbol(node.id)
        return node

    def visit_arg(self,node):
        node.arg=self.symbol(node.arg)
        return node

    def visit_Constant(self,node):
        if isinstance(node.value,(bytes,str,int,float)) and type(node.value)!=bool:
            node.value=type(node.value).__name__
        return node


def functions(source):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
            yield node


def signature(node):
    node=copy.deepcopy(node)
    body=node.body
    if body and isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant):
        body=body[1:]
    if sum(1 for line in body for _ in ast.walk(line))<12:
        return None
    normal=Shape()
    args=normal.visit(node.args)
    return sha((ast.dump(args)+''.join(ast.dump(normal.visit(x)) for x in body)).encode())


def files(folder, skipped):
    if folder.is_symlink():
        skipped.append([str(folder),"跳过链接"])
        return
    if folder.is_file():
        yield folder
    elif folder.is_dir():
        for p in sorted(folder.iterdir()):
            if p.name.startswith(".") or p.name in SKIP:
                continue
            if p.is_symlink():
                skipped.append([str(p),"跳过链接"])
            elif p.is_dir():
                yield from files(p,skipped)
            elif p.is_file() and (p.suffix.lower() in SCRIPT or not p.suffix):
                yield p


def describe(p,raw):
    """The desk keeps only these source fingerprints. Never load a returned module."""
    text=raw.decode("utf-8-sig")
    result=dict(sha256=sha(raw),hints=[k for k,v in HINTS.items() if re.search(v,text,re.I)],functions=[])
    if p.suffix.lower()==".py":
        try:
            for node in functions(text):
                sig=signature(node)
                if sig:
                    result["functions"].append([sig,node.name+"@"+str(node.lineno)])
        except (SyntaxError,ValueError,RecursionError):
            result["warning"]="语法或深度无法解析，人工核对"
    return result


def default_libraries(base=BASE,skill=SKILL):
    templates=base/"templates"
    return [templates/"android-eval/probe_core.py",templates/"harmonyos-eval/ns_core.py"] + [
        p for p in sorted(skill.glob("*.py")) if not p.name.startswith(("test_","mutation_"))]


def audit(inputs,libraries):
    groups=defaultdict(list)
    shapes=defaultdict(list)
    matches=defaultdict(lambda:dict(library=[],returned=[]))
    index, warnings, seen=[],[],set()
    for origin,paths in (("library",libraries),("returned",inputs)):
        for folder in paths:
            if not folder.exists() and not folder.is_symlink():
                warnings.append([str(folder),"未找到输入"])
            for p in files(folder,warnings):
                key=p.absolute()
                if key in seen:
                    continue
                seen.add(key)
                try:
                    if p.stat().st_size>2_000_000:
                        raise ValueError("大文件需人工检查")
                    raw=p.read_bytes()
                    if not p.suffix and not raw.startswith(b"#!"):
                        continue
                    info=describe(p,raw)
                except (OSError,ValueError) as exc:
                    warnings.append([str(p),str(exc)])
                    continue
                label=str(p.absolute())
                fp=info["sha256"]
                groups[fp].append([origin,label])
                hints=info["hints"]
                for k in hints:
                    matches[k][origin].append(label)
                index.append(dict(path=label,sha256=fp,origin=origin,hints=hints))
                for sig,where in info["functions"]:
                    shapes[sig].append([origin,label+"#"+where])
                if "warning" in info:
                    warnings.append([label,info["warning"]])
    def overlap(groups):
        return [{"sha256":k,"sources":v} for k,v in groups.items()
                if len(v)>1 and any(o=="returned" for o,_ in v)]
    returned=[x for x in index if x["origin"]=="returned"]
    return dict(returned=len(returned),distinct=len({x["sha256"] for x in returned}),
                duplicates=overlap(groups),similar_functions=overlap(shapes),functional_review=matches,
                unclassified=[x["path"] for x in returned if not x["hints"]],warnings=warnings,
                inventory=index,decision="相同内容只审一份。结构和功能相近的保留差异，须核原件后人工决定，不自动采纳。")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sources",type=Path,nargs="+",help="执行方交回的脚本文件或目录，可多份")
    ap.add_argument("--library",type=Path,action="append",default=[],help="除两端模板与技能外，补充的现有方法库")
    args=ap.parse_args()
    result=audit(args.sources,default_libraries()+args.library)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 1 if result["warnings"] or not result["returned"] else 0


if __name__=="__main__":
    raise SystemExit(main())
