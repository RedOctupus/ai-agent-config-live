"""One explicitly authorised Android lane. The chooser and all transports are doubles."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace

import mobile_review as m
import review_flow_io as io
import review_lane as lane
import review_workspace as ws
from review_objections import scope
from test_review_verification import AuditCase


class Rebind(AuditCase,TestCase):
    def setup_lane(self,role="lead"):
        from review_rebind import preflight
        self.begin()
        self.where=self.root if role=="lead" else ws.home(self.root)/"samples"
        self.where.mkdir(parents=True,exist_ok=True)
        self.state=dict(self.s,serial="dev" if role=="lead" else "assistant")
        self.path=self.where.parent/".mobile-capture"/(self.where.name+".json")
        self.path.parent.mkdir(exist_ok=True)
        self.source=dict(mode="single-task",serial=self.state["serial"],target="app",task=23,ticket="a"*48,
                         port=30303,sha="c"*64,pinch_sha="d"*64,root=str(self.where),scope=scope(self.state),
                         rebind=dict(label="港口",subject=self.s["identity"]["sha"],role=role,boot="dedicated",
                                     until=self.s["deadline"],control=0))
        m.write(self.path,self.source)
        self.dev=SimpleNamespace(adb=True,pkg="app",prefix=("adb","-s",self.state["serial"]),focus=lambda:None)
        self.check=lambda:preflight(self.where,self.state,self.dev,lambda:None)
        def stub(name,value=None):
            mock=patch("review_rebind."+name,return_value=value)
            self.addCleanup(mock.stop)
            return mock.start()
        self.front=stub("current_task",25)
        self.health=stub("healthy",False)
        self.identity=stub("verify_installed")
        self.acquire=stub("renew")
        self.acquire.side_effect=lambda dev,old,task,guard:dict(old,task=task,ticket="b"*48)
        self.probe=stub("probe",dict(audio=False,decoded=True,frames=3))
        self.crashed=stub("crashed",False)

    def check_series(self):
        for task in (25,27,29,31,33):
            self.front.return_value=task
            self.health.return_value=False
            result=self.check()
            self.assertEqual(result["task"],task)
            self.health.return_value=True
            self.assertEqual(self.check()["task"],task)
        self.assertEqual(self.acquire.call_count,5)
        self.assertEqual(self.probe.call_count,5)
        from review_rebind import history
        records=history(self.where)
        self.assertEqual([r["to"] for r in records],[25,27,29,31,33])
        self.assertNotIn("b"*48,str(records))

    def test_healthy_task_rechecks_the_machine_and_never_changes_role(self):
        from review_rebind import ensure
        self.setup_lane()
        self.front.return_value=23
        self.health.return_value=True
        self.identity.side_effect=ValueError("安装件变化")
        with self.assertRaisesRegex(ValueError,"安装件变化"):
            ensure(self.where,self.state,self.dev,lambda:None)
        self.identity.side_effect=None
        self.source["rebind"]["role"]="assistant"
        m.write(self.path,self.source)
        with self.assertRaises(ValueError):
            ensure(self.where,self.state,self.dev,lambda:None)
        self.acquire.assert_not_called()

    def test_idle_with_retained_encoded_frames_must_not_be_closed_or_reset(self):
        from review_rebind import healthy
        with patch("review_rebind.Projector") as client:
            client.return_value.status.return_value=dict(active=False,encoded=0)
            with self.assertRaisesRegex(ValueError,"中断片段"):
                healthy(dict(target="app",serial="dev"),lambda:None)
            client.return_value.request.assert_not_called()

    def test_bad_diagnostic_releases_only_the_verified_idle_new_connection(self):
        self.setup_lane()
        self.probe.side_effect=ValueError("短片未通过")
        with patch("review_rebind.Projector") as client:
            client.return_value.status.return_value=dict(active=False,partial=False)
            with self.assertRaisesRegex(ValueError,"短片未通过"):
                self.check()
            client.return_value.request.assert_called_once_with("close")
            self.assertEqual(client.call_args.args[0]["ticket"],"b"*48)
        self.assertEqual(lane.source(self.where,self.state),self.source)

    def test_lead_cold_restarts(self):
        self.setup_lane()
        self.check_series()

    def test_assistant_owns_only_its_lane(self):
        self.setup_lane("assistant")
        self.check_series()
        self.assertIsNone(lane.grant_version(self.root))
        with ws.edit(self.root,self.s,"exploration",live=True) as db:
            db["pending"]="old"
        self.front.return_value=35
        with self.assertRaises(ValueError):
            self.check()
        self.assertEqual(self.acquire.call_count,5)

    def test_missing_permission_wrong_artifact_serial_and_front_are_rejected(self):
        self.setup_lane()
        for extra in (dict(rebind=None),dict(mode="device"),dict(serial="other"),
                      dict(rebind=dict(self.source["rebind"],subject="d"*64)),
                      dict(rebind=dict(self.source["rebind"],until=m.now()-1))):
            m.write(self.path,dict(self.source,**extra))
            with self.assertRaises(ValueError):
                self.check()
        m.write(self.path,self.source)
        self.front.side_effect=ValueError("前台不明")
        with self.assertRaises(ValueError):
            self.check()
        self.front.side_effect=None
        self.identity.side_effect=ValueError("同包异版")
        with self.assertRaises(ValueError):
            self.check()
        self.acquire.assert_not_called()

    def test_recording_pending_protection_takeover_stop_and_deadline_fail_closed(self):
        self.setup_lane()
        self.health.side_effect=ValueError("录制中")
        with self.assertRaises(ValueError):
            self.check()
        self.health.side_effect=None
        with io.edit(self.root,self.s) as b:
            b.data["pending"]="w"
        with self.assertRaises(ValueError):
            self.check()
        with io.edit(self.root,self.s) as b:
            b.data["pending"]=None
            b.tasks["R6"].update(locks=["text:退出"],window=True,onsite=True)
        with self.assertRaises(ValueError):
            self.check()
        with io.edit(self.root,self.s) as b:
            b.tasks["R6"].update(locks=[],window=False,onsite=False)
        with patch.object(m,"now",return_value=self.s["deadline"]+1),self.assertRaises(ValueError):
            self.check()
        with patch.object(m,"manual_stop_pending",return_value=True),self.assertRaises(ValueError):
            self.check()
        (self.frozen/".user-control").touch()
        with self.assertRaises(ValueError):
            self.check()
        self.acquire.assert_not_called()

    def test_same_task_needs_crash_evidence_and_failure_does_not_repeat_the_chooser(self):
        self.setup_lane()
        self.front.return_value=23
        with self.assertRaises(ValueError):
            self.check()
        self.acquire.assert_not_called()
        self.crashed.return_value=True
        self.probe.side_effect=ValueError("无有效首帧")
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.check()
        self.acquire.assert_called_once()
        self.assertEqual(lane.source(self.where,self.state),self.source)

    def test_cannot_commit_after_revocation_mid_probe(self):
        self.setup_lane()
        def revoke(*args):
            (self.frozen/".user-control").touch()
            return dict(audio=False,decoded=True,frames=3)
        self.probe.side_effect=revoke
        with self.assertRaises(ValueError):
            self.check()
        self.assertEqual(lane.source(self.where,self.state),self.source)


class Rotation(TestCase):
    def test_startup_resize_may_reopen_only_the_same_healthy_inactive_sink_once(self):
        from review_projection import Projector
        for reason,healthy,tries in (("window resized",True,2),("window resized",False,1),
                                     ("target backgrounded",True,1),("owner stopped",True,1)):
            data=dict(mode="single-task",target="app",serial="dev",task=23,port=39991,ticket="a"*48,
                      rebind=dict(role="lead"))
            client=Projector(data,"app","dev",lambda:None)
            with patch.object(client,"attach",side_effect=ValueError(reason)) as send,patch.object(
                    client,"status",return_value=dict(active=False,initialized=True,visible=healthy,
                                                       reason=reason,width=2400,height=1080)):
                with self.assertRaises(ValueError):
                    client.start(photo=True)
                self.assertEqual(send.call_count,tries)


class ExitRecord(TestCase):
    def test_android35_real_exit_format_only_latest_own_new_process_crash(self):
        from datetime import datetime, timezone
        from review_rebind import crashed
        stamp=datetime(2026,12,24,10,52,14,tzinfo=timezone.utc).timestamp()
        def test(reason,process="cn.lab.projection",created=stamp-1):
            info=("ApplicationExitInfo #0:\n timestamp=2026-12-24 18:52:14.959 pid=4403\n"
                  f" process={process} reason={reason} subreason=0 status=11\n"
                  " ApplicationExitInfo #1: process=cn.lab.projection reason=5 (APP CRASH(NATIVE))")
            dev=SimpleNamespace(shell=lambda *x: b"+0800" if x[0]=="date" else info.encode())
            with patch.object(m,"now",return_value=stamp+2):
                return crashed(dev,dict(created=created))
        for kind in ("5 (APP CRASH(NATIVE))","4 (APP CRASH)","5 (CRASH_NATIVE)"):
            self.assertTrue(test(kind))
        self.assertFalse(test("10 (USER REQUESTED)"))
        self.assertFalse(test("5 (APP CRASH(NATIVE))","cn.lab.projection.other"))
        self.assertFalse(test("5 (APP CRASH(NATIVE))",created=stamp+1))


class StaticProbe(TestCase):
    def test_acquire_one_more_real_frame_only_for_static_diagnostic(self):
        from review_rebind import sample
        from unittest.mock import Mock
        for frames,refresh in (([3],0),([1,1,1,2],1),([1,1,1,1,1,1,1,1],1)):
            client=Mock()
            client.status.side_effect=[dict(encoded=n) for n in frames]
            import itertools
            clock=itertools.count(0,.3)
            with patch("review_rebind.time.monotonic",side_effect=lambda:next(clock)),patch("review_rebind.time.sleep"):
                sample(client,lambda:None)
            self.assertEqual(client.request.call_count,refresh)
            if refresh:
                client.request.assert_called_once_with("probe-frame")
            client.check.assert_called_once()
