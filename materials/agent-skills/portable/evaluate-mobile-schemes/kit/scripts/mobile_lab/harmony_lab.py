"""Physical, single-app media calibration, kept separate from the double review."""
import json
import os
from pathlib import Path
import re
import subprocess
import time

from assignment import m
from harmony_build import SUBJECT, COMPANION
from lab import require
from review_device import Device
import review_harmony as recording


def verify_agent(machine):
    """Never fall back to an attached emulator, including one on a reused port."""
    pid=machine["process"]
    port=machine["serial"].removeprefix("127.0.0.1:")
    name=machine["name"]
    home=Path(machine["directory"])
    require(machine["serial"]=="127.0.0.1:"+port and port.isdigit() and
            11000<int(port)<65000 and type(pid) is int and pid>1 and home.resolve()==home and
            re.fullmatch("Mv32[A-Za-z0-9]+",name),"仅允许新建的专用本机测试实例")
    cmd=subprocess.check_output(["ps","-p",str(pid),"-o","command="],text=True,timeout=3)
    require(cmd.startswith(machine["emulator"]+" -start "+name+" -instancePath "+str(home)+" ") and
            (" -hdcPort "+port+" ") in cmd and (" -imageRoot "+machine["image"]+" ") in cmd,
            "专用模拟器进程变更")


def verify_port(machine):
    verify_agent(machine)
    port=machine["serial"].split(":")[-1]
    owners=subprocess.check_output(["lsof","-nP","-iTCP:"+port,"-sTCP:LISTEN","-t"],text=True,timeout=5)
    require(owners.strip()==str(machine["process"]),"机位端口属于其他进程")
