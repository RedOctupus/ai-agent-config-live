"""Setup is allowed only before binding, and installation success means byte-for-byte readback."""
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
import mobile_review as m
from test_tier3_review import spec
from test_review_flow_tools import Managed


class Target:
    def __init__(self,kind="adb"):
        self.prefix=(kind,"-s" if kind=="adb" else "-t","dev")
        self.adb=kind=="adb"
        self.pkg="lab.test"
        self.present=False
        self.writes=[]
        self.installed=b""
        self.mismatch=False
        self.guard=lambda:None
        self.incomplete=False

    def shell(self,*parts,**kw):
        self.guard()
        if parts[:3]==("pm","list","packages"):
            return b"package:lab.test\n" if self.present else b""
        if parts==("bm","dump","-a"):
            return b"ID: 1: lab.test" if self.present else b"ID: 1: com.example"
        if not self.present or self.incomplete:
            raise RuntimeError("missing")
        if parts==("pm","path","lab.test"):
            return b"package:/data/app/target/base.apk\n"
        if parts==("bm","dump","-n","lab.test"):
            return b'{"bundlePath":"/data/app/test/entry.hap"}'
        raise AssertionError(parts)

    def run(self,*args,**kw):
        self.guard()
        selftest=args[:3]
        if selftest!=self.prefix:
            raise AssertionError(args)
        if args[3]=="install":
            self.writes.append(args)
            self.installed=Path(args[-1]).read_bytes()
            self.present=True
            return b"Success\n" if self.adb else b"install bundle successfully\n"
        if args[3] in ("pull","file"):
            Path(args[-1]).write_bytes(b"wrong" if self.mismatch else self.installed)
            return b""
        raise AssertionError(args)


class Setup(Managed,unittest.TestCase):
    def start_package(self,kind="adb"):
        self.user=Target(kind)
        self.app=self.base/("test.apk" if kind=="adb" else "entry.hap")
        if kind=="adb":
            self.app.write_bytes(b"real")
        else:
            with zipfile.ZipFile(self.app,"w") as archive:
                archive.writestr("module.json",'{"app":{"bundleName":"lab.test"}}')
        m.write(self.rub,[spec(1,"交付证明",type="hard-gate",rubric="安装与运行")])
        self.cli("init","--rubric",self.rub,"--model","demo","--pkg","lab.test","--serial","dev")

    def package(self,*,install=False,rc=0,name="lab.test"):
        def factory(device,state,guard):
            self.user.guard=guard
            return self.user
        from review_package import package_name
        with patch("review_device.Device",factory),patch("review_flow_io.ready",return_value={"ready":True}), \
                patch("review_package.package_name",return_value=name) if self.user.adb else patch(
                    "review_package.package_name",wraps=package_name):
            return self.cli("package",self.user.prefix[0],"--artifact",self.app,
                            *(["--install"] if install else []),rc=rc)

    def test_fresh_install_and_unmodified_repeat_only_read_back(self):
        self.start_package()
        result=self.package(install=True)
        self.assertTrue(result["match"])
        self.assertEqual(len(self.user.writes),1)
        self.assertFalse({"-r","-g","-d"} & set(self.user.writes[0]))
        again=self.package(install=True)
        self.assertTrue(again["match"])
        self.assertEqual(len(self.user.writes),1)
        self.cli("bind","--artifact",self.app,"--identity",again["identity"],"--raw",again["raw"])
        self.package(install=True,rc=1)
        self.assertEqual(len(self.user.writes),1)

    def test_output_success_without_matching_bytes_cannot_bind_or_replace_an_existing_install(self):
        self.start_package()
        self.user.mismatch=True
        outcome=self.package(install=True,rc=1)
        self.assertFalse(outcome["match"])
        self.assertTrue((self.root/outcome["raw"]).is_file())
        self.assertFalse(m.snapshot(self.root)[0].get("identity"))
        self.package(install=True,rc=1)
        self.assertEqual(len(self.user.writes),1)

    def test_wrong_package_and_takeover_never_issue_the_install(self):
        self.start_package()
        self.package(install=True,rc=1,name="other")
        self.cli("handoff","--user")
        self.package(install=True,rc=1)
        self.assertEqual(self.user.writes,[])

    def test_missing_install_acknowledgement_requires_readback_and_never_replays(self):
        self.start_package()
        self.user.incomplete=True
        self.package(install=True,rc=1)
        self.user.incomplete=False
        result=self.package()
        self.assertTrue(result["match"])
        self.assertEqual(len(self.user.writes),1)

    def test_a_hap_uses_its_own_manifest_and_the_device_copy(self):
        self.start_package("hdc")
        result=self.package(install=True)
        self.assertEqual(m.read(self.root/result["identity"])["identity"]["installed_sha"],m.sha(self.app))
        self.assertEqual(len(self.user.writes),1)
