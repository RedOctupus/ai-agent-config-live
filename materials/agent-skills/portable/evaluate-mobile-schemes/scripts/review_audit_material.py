"""The archive index is a second source, never a redacted or relabelled lead note."""
from pathlib import Path
import hashlib
import json
import os
import tempfile
import zipfile

import mobile_review as m
import review_workspace as ws


def inventory(root,state):
    """Read the directory only, with no member extraction, execution, or opinion."""
    identity=state.get("identity") or {}
    package=Path(identity.get("artifact") or "")
    if package.suffix.lower() not in {".apk",".hap",".aab",".app",".zip",".apks",".ipa"}:
        return
    m.need(package.is_absolute() and package.resolve()==package and package.is_file()
           and m.sha(package)==identity["sha"],"交付包身份已变，停用原清单")
    try:
        with zipfile.ZipFile(package) as z:
            listing=[dict(path=x.filename,bytes=x.file_size) for x in z.infolist()]
    except (zipfile.BadZipFile,UnicodeError,NotImplementedError):
        return  # The original is still reviewable, but not as an independent index.
    m.need(m.sha(package)==identity["sha"],"核对时交付包发生变化")
    body=json.dumps(dict(artifact_sha=identity["sha"],entries=listing),ensure_ascii=False,
                    indent=2).encode()
    sha=hashlib.sha256(body).hexdigest()
    folder=ws.home(root)/"audit-material"
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    alias=folder/(sha+".json")
    m.need(alias.resolve()==alias,"清单路径被重定向")
    if not alias.exists():
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
            try:
                f.write(body)
                f.flush()
                os.replace(f.name,alias)
            finally:
                Path(f.name).unlink(missing_ok=True)
    m.need(alias.is_file() and m.sha(alias)==sha,"交付包清单副本有变")
    return dict(form="inventory",ref=sha,path=str(alias),
                scope="由已绑定包独立列出全部条目与大小。未核内容、嵌套包、外部附件或应用内状态。")


def organize(b,key):
    v=b.data["verification"]
    claim=v["claims"][key]
    keys=[key]+(list(claim["linked"]) if claim["record"]["outcome"]=="prerequisite" else [])
    records=[]
    delivery=False
    for k in keys:
        delivery|=b.tasks[k]["condition"].get("kind")=="delivery"
        records.extend(v["claims"][k]["evidence"]["records"])
    # Never guess which sentences are opinions. Separate entire side notes from
    # the first look. When notes are all we have, flag the review as informed.
    originals=[r for r in records if r["form"]!="file"]
    notes=[r for r in records if r["form"]=="file"]
    return originals,notes,delivery


def prior_questions(root,state):
    """In the same workspace delivery is serialized with observation under .support.lock."""
    received=ws.read(root,state,"requests")
    return {row["event"]["task"].split(".")[0] for ref,row in received.items()
            if ref!="recipient" and row.get("delivered") and
            row.get("event",{}).get("kind") not in (None,"audit","estimate")}
