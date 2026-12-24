"""Admission checks for the managed foreground and short-window operations."""
import unittest
from unittest.mock import patch
from test_review_verification import AuditCase
import mobile_review as m
import review_flow_io as io


class Managed(AuditCase,unittest.TestCase):
    def test_only_an_exact_component_and_unambiguous_literal_extras(self):
        from review_launch import command
        self.assertEqual(command("app",".Main",{"fixture":"F-10"},True),
                         ["am","start","-W","-S","-n","app/.Main","--es","fixture","F-10"])
        for activity,extras in (("other/.Main",{}),("bad.New",{}),(".Main",{"x":"foo;id"}),
                                (".Main",{"--user":"all"}),(".Main",{"n":True})):
            with self.assertRaises(ValueError):
                command("app",activity,extras,True)

    def test_device_busy_preserves_offline_grading_and_blocks_a_second_writer(self):
        from review_ownership import reserve
        self.begin()
        with reserve(self.root,"script"):
            with self.assertRaises(ValueError):
                with reserve(self.root,"act"):
                    pass
            self.grade()
            self.assertEqual(m.snapshot(self.root)[0]["items"]["R6"]["tier"],2)
            self.assertFalse(self.cli("finish",rc=1)["closed"])
            self.assertEqual(self.cli("status")["attention"]["device_work"]["command"],"script")
            with patch("review_device.Device") as device:
                self.cli("launch","adb","--id","R6","--activity",".Main",rc=1)
                device.assert_not_called()
        self.assertIsNone(self.cli("status")["attention"]["device_work"])

    def test_never_reset_over_pending_or_protected_and_no_blind_replay(self):
        from review_launch import invoke
        self.begin()
        from types import SimpleNamespace
        args=SimpleNamespace(activity=".Main",cold=True,id="R6",why="冷启复测",extras=None,check=False)
        with patch("review_launch.verify_target"),patch("review_launch.Device") as device:
            bridge=device.return_value
            with io.edit(self.root,self.s) as b:
                b.tasks["R6"]["window"]=True
                b.tasks["R6"]["onsite"]=True
                b.tasks["R6"]["locks"]=["id:cost"]
            with self.assertRaises(ValueError):
                invoke(self.root,self.s,self.specs,args)
            bridge.shell.assert_not_called()
            with io.edit(self.root,self.s) as b:
                b.tasks["R6"].update(window=False,onsite=False,locks=[])
            bridge.shell.side_effect=RuntimeError("原命令已发，未读回")
            with patch("review_launch.front",return_value=23):
                with self.assertRaises(RuntimeError):
                    invoke(self.root,self.s,self.specs,args)
                with self.assertRaises(ValueError):
                    invoke(self.root,self.s,self.specs,args)
                self.assertEqual(bridge.shell.call_count,1)
                args.check=True
                with self.assertRaises(ValueError):
                    invoke(self.root,self.s,self.specs,args)
            with patch("review_launch.front",return_value=25):
                result=invoke(self.root,self.s,self.specs,args)
                self.assertEqual(result["task"],25)
            self.assertEqual(bridge.shell.call_count,1)
            self.assertFalse(self.read().data["pending"])

    def test_wrong_lane_or_unbound_command_is_refused_before_transport(self):
        from review_device import Device
        dev=Device("adb",{"serial":"dedicated-1","pkg":"app"},lambda:None)
        with patch("review_device.subprocess.Popen") as process:
            for args in (("adb","-s","another","shell","true"),("sh","-c","adb kill-server"),
                         (*dev.prefix,"-s","another","shell","true"),(*dev.prefix,"reboot")):
                with self.assertRaises(ValueError):
                    dev.run(*args)
            process.assert_not_called()
