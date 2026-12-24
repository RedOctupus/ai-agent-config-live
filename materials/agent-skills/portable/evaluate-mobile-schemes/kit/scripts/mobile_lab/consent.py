"""Single-app system chooser. The lab installer accepts only new, unassigned emulators."""
import argparse
import json
from pathlib import Path
import socket
import time
import sys

from lab import Pair, HERE, build, PACKAGE, require, fingerprint

# Use exactly the same fail-closed chooser at initial approval and recovery.
sys.path.insert(0,str(HERE.parents[1]/"skills/evaluate-mobile-schemes/scripts"))
from review_consent import (COMPANION, confirm_task, grant, projection_active, recorder_ready,
                            remote, single_app, top)


def prepare(pair,role="lead",*,pkg=PACKAGE,label="港湾工坊",compile=True,apk=None):
    require(pair.owned(role) and pair.devices[role].get("apk") and not pair.data.get("assessment"),
            "仅可为尚未交付的新实验机准备单应用授权")
    pair.ready(role)
    folder=pair.root
    adb=lambda *args:pair.adb(role,*args)
    if compile:
        apk=build(folder/("rec"+str(time.time_ns())),sources=HERE/"projector",
                  filename="review.apk",signing=folder/"projector-key")
    require(apk is not None and apk.resolve().is_relative_to(folder),"只安装本机编译的测试辅助包")
    require("Success" in adb("install","--no-incremental","-r","-t",str(apk)),"辅助包未安装")
    data=grant(adb,pair.devices[role]["serial"],pkg,label,apk)
    path=folder/("consent.json" if role=="lead" else "aid-consent.json")
    with path.open("x") as stream:
        path.chmod(0o600)
        json.dump(data,stream)
    return path


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("pair",type=Path)
    p.add_argument("--role",choices=["lead","aid"],default="lead")
    a=p.parse_args()
    print(prepare(Pair(a.pair),a.role))
