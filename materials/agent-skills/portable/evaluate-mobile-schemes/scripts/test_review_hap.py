"""A protected HAP needs a witnessed first installation, never a matching label."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import mobile_review as m
from test_review_flow_tools import Managed
from test_tier3_review import spec


class Target:
    adb=False
    pkg="lab.test"
    prefix=("hdc","-t","127.0.0.1:24512")

    def __init__(self):
        self.guard=lambda:None
        self.installed=False
        self.inputs=[]
        self.error=""
        self.ticks=iter((1000000000010,1000000000030))

    def shell(self,*cmd,**kw):
        self.guard()
        key=" ".join(cmd)
        if key=="bm dump -a":
            return b"ID: 100:\n\tcom.ohos.launcher\n"+(b"\tlab.test\n" if self.installed else b"")
        if key=="bm dump -n lab.test":
            if not self.installed:
                return b"no bundle"
            t=1000000000020
            d=dict(name=self.pkg,versionCode=712,uid=20010059,appIndex=0,firstInstallTime=t,installTime=t,updateTime=t,
                   hapModuleNames=["entry"],hapModuleInfos=[
                    dict(moduleName="entry",bundleName=self.pkg,mainElementName="Home",moduleType=1,
                         hapPath="/data/app/el1/bundle/public/lab.test/entry.hap")])
            if self.error=="version":
                d["versionCode"]+=1
            if self.error=="old":
                d["firstInstallTime"]-=100
            if self.error=="replaced":
                d["updateTime"]+=100
            if self.error=="split":
                d["hapModuleInfos"]*=2
            if self.error=="path":
                d["hapModuleInfos"][0]["hapPath"]="/other/entry.hap"
            return (self.pkg+":\n"+json.dumps(d)).encode()
        if key=="date +%s%3N":
            return str(next(self.ticks)).encode()
        if key=="sha256sum "+self.path:
            copy=b"changed" if self.installed and self.error=="swapped" else self.data
            return (hashlib.sha256(copy).hexdigest()+"  "+self.path+"\n").encode()
        if key=="bm install -p "+self.path:
            self.inputs.append(key)
            self.installed=True
            return b"unknown" if self.error=="noack" else b"install bundle successfully.\n"
        if key=="rm -f "+self.path:
            return b""
        raise AssertionError(cmd)

    def run(self,*cmd,**kw):
        self.guard()
        assert cmd[:3]==self.prefix
        if cmd[3:5]==("file","send"):
            self.path=cmd[-1]
            self.data=Path(cmd[-2]).read_bytes()
            return b"ok"
        if cmd[3:5]==("file","recv") and cmd[-2]==getattr(self,"path",None):
            Path(cmd[-1]).write_bytes(b"wrong" if self.error=="readback" else self.data)
            return b"ok"
        raise ValueError("installed private path is not readable")


class FirstInstall(Managed,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.t=Target()
        self.hap=self.base/"entry.hap"
        with zipfile.ZipFile(self.hap,"w") as z:
            z.writestr("module.json",json.dumps(dict(app=dict(bundleName="lab.test",versionCode=712),
                    module=dict(name="entry",type="entry",mainElement="Home"))))
        m.write(self.rub,[spec(1,"交付证明",type="hard-gate",rubric="安装与运行")])
        self.cli("init","--rubric",self.rub,"--model","test","--pkg",self.t.pkg,"--serial",self.t.prefix[-1])

    def package(self,rc=0):
        def factory(device,state,guard):
            self.t.guard=guard
            return self.t
        with patch("review_device.Device",factory),patch("review_flow_io.ready",return_value={"ready":True}):
            return self.cli("package","hdc","--artifact",self.hap,"--install",rc=rc)

    def bind(self,report,rc=0):
        return self.cli("bind","--artifact",self.hap,"--identity",report["identity"],"--raw",report["raw"],rc=rc)

    def test_fresh_proof_does_not_invent_an_installed_digest(self):
        r=self.package()
        ident=m.read(self.root/r["identity"])["identity"]
        self.assertIsNone(ident["installed_sha"])
        self.assertEqual(ident["method"],"hdc-fresh")
        self.assertEqual(ident["readback"],m.sha(self.hap))
        self.bind(r)
        self.assertEqual(m.snapshot(self.root)[0]["identity"]["sha"],m.sha(self.hap))
        self.assertEqual(len(self.t.inputs),1)

    def test_lost_cli_reply_recovers_the_same_witness_without_reinstall_or_trusting_a_new_package(self):
        a=self.package()
        b=self.package()
        self.assertEqual([b[k] for k in ("identity","raw")],[a[k] for k in ("identity","raw")])
        self.assertEqual(len(self.t.inputs),1)
        self.t.error="replaced"
        self.assertFalse(self.package(rc=1)["match"])
        self.assertEqual(len(self.t.inputs),1)

    def test_a_different_record_or_unwitnessed_claim_cannot_be_bound(self):
        r=self.package()
        original=(self.root/r["raw"]).read_bytes()
        (self.root/r["raw"]).write_bytes(original.replace(b"712",b"999"))
        self.bind(r,rc=1)
        (self.root/r["raw"]).write_bytes(original)
        doc=m.read(self.root/r["identity"])
        doc["identity"]["stamp"]["uid"]+=1
        m.write(self.root/r["identity"],doc)
        self.bind(r,rc=1)
        self.assertFalse(m.snapshot(self.root)[0].get("identity"))

    def test_no_overwrite_or_inference_from_an_existing_install(self):
        self.t.installed=True
        self.assertFalse(self.package(rc=1)["match"])
        self.assertFalse(self.t.inputs)

    def test_bad_bytes_cannot_reach_install(self):
        self.t.error="readback"
        self.assertFalse(self.package(rc=1)["match"])
        self.assertFalse(self.t.inputs)

    def test_good_copy_does_not_hide_a_different_device_outcome(self):
        from review_package import measure
        for failure in ("old","version","split","replaced","swapped","noack","path"):
            d=Target()
            d.error=failure
            with self.subTest(failure=failure),self.assertRaises(ValueError):
                measure(d,self.hap,True,lambda _:None,lambda *args:None)
            self.assertEqual(len(d.inputs),1)

    def test_a_later_update_voids_the_window_grant(self):
        from review_hap import confirm
        r=self.package()
        ident=m.read(self.root/r["identity"])["identity"]
        confirm(self.t,ident,m.sha(self.hap))
        self.t.error="replaced"
        with self.assertRaises(ValueError):
            confirm(self.t,ident,m.sha(self.hap))
