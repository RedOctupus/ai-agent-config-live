"""Task timers use disposable rubrics, time offsets and device doubles only."""
import contextlib
import fcntl
import io
import json
import sys
import time
import unittest
from unittest.mock import patch

import mobile_review as m
import progress_view
import review_guidance as guide
import review_task_time as timing
import review_device
import test_review_guidance as notes
import test_review_support as support
from test_review_segment import Job
from test_tier3_review import spec


class TaskTime(Job,unittest.TestCase):
    publish = notes.Guidance.publish
    support = support.Support.support

    def begin(self):
        self.init(spec(1,"启动",type="hard-gate"),spec(2,"核对计数"),spec(3,"复查开关"))
        self.put(R1=self.row(3,tier3=self.claim()))
        self.publish({"estimate_min":{"R1":4,"R2":2,"R3":6}})
        self.original=(self.frozen/"state.json").read_bytes()
        self.t=time.time()
        self.file=self.frozen/"task-time.json"

    def at(self,offset,*args,**opts):
        with patch.object(m,"now",return_value=self.t+offset):
            return self.cli(*args,**opts)["task_time"]

    def test_guide_assistant_and_fallback_cover_all_ids(self):
        self.begin()
        values=self.publish()["task_time"]["items"]
        self.assertEqual(set(values),{"R1","R2","R3"})
        self.assertEqual(values["R2"],dict(estimate_s=120,limit_s=120,source="量表预估"))
        # Only an already-open legacy case retains the old grace period.
        saved=self.at(0,"task")["items"]["R2"]
        self.assertEqual((saved["estimate_s"],saved["limit_s"]),(120,150))
        self.publish({"items":{"R2":{"quote":"计数"}}})
        self.assertEqual(self.publish()["task_time"]["items"],values)
        self.publish({"estimate_min":{"R2":1.5}})
        p=self.publish()
        self.assertEqual(p["items"]["R2"]["notes"]["quote"],"计数")
        self.assertEqual(p["task_time"]["items"]["R2"]["estimate_s"],90)
        self.assertEqual(p["task_time"]["items"]["R1"]["source"],"规则估算")
        self.assertEqual(self.original,(self.frozen/"state.json").read_bytes())

    def test_untrusted_minutes_rejected_not_published(self):
        self.begin()
        file=guide.location(self.rub,m.sha(self.rub))
        doc=file.read_bytes()
        for v in (True,0,-3,181,3.75,"4",{},None):
            self.publish({"estimate_min":{"R2":v}},status=1)
        self.publish({"estimate_min":{"R7":2}},status=1)
        self.assertEqual(file.read_bytes(),doc)
        file.write_text("{}")
        self.assertIn("warning",self.at(1,"task"))
        self.assertEqual(self.at(2,"task","--id","R3")["current"]["source"],"规则估算")

    def test_exact_boundaries_update_without_state_or_device(self):
        self.begin()
        self.at(0,"task","--id","R2")
        before=self.file.read_bytes()
        for when,zone in [(120,"预算内"),(121,"缓冲内"),(150,"缓冲内"),(151,"超时")]:
            result=self.at(when,"status")
            self.assertEqual(result["current"]["zone"],zone)
            self.assertEqual(result["current"]["used_s"],when)
        with patch.object(m,"now",return_value=self.t+165):
            view=progress_view.build_state(self.root)["review"]["task_time"]
            self.assertEqual(view["overdue"],["R2"])
            self.assertEqual(view["items"]["R2"]["over_s"],15)
            self.assertEqual(self.support("brief")["task_time"]["current"]["zone"],"超时")
        self.assertEqual(self.file.read_bytes(),before)
        self.assertEqual((self.frozen/"state.json").read_bytes(),self.original)

    def test_revisit_and_late_estimates_do_not_move_started_target(self):
        self.begin()
        self.at(0,"task","--id","R2")
        self.at(20,"task","--id","R2")
        self.publish({"estimate_min":{"R2":15,"R3":9}})
        r=self.at(50,"task","--id","R3")
        self.assertEqual(r["current"]["estimate_s"],540)
        self.at(75,"task","--pause")
        self.at(395,"task","--id","R2")
        t=self.at(420,"task")
        self.assertEqual(t["items"]["R2"]["used_s"],75)
        self.assertEqual(t["items"]["R2"]["visits"],2)
        self.assertEqual(t["items"]["R2"]["estimate_s"],120)
        self.assertEqual(t["items"]["R3"]["used_s"],25)

    def test_shared_work_only_debits_primary_id(self):
        self.start()
        self.t=time.time()
        with patch.object(m,"now",return_value=self.t):
            result=self.segment(dict(tap=self.pick),ids=("R3","R2"))
        self.assertEqual(result["task_time"]["active"],"R3")
        after=self.at(31,"task")
        self.assertIsNone(after["items"]["R2"]["used_s"])
        self.assertEqual(after["items"]["R3"]["used_s"],31)
        self.assertEqual(after["items"]["R3"]["visits"],1)

    def test_invalid_and_other_put_never_stop_active(self):
        self.begin()
        self.at(0,"task","--id","R2")
        self.assertEqual(self.at(17,"put",batch={"R3":self.row()})["active"],"R2")
        fail=self.at(23,"put",rc=1,batch={"R2":{"tier":3}})
        self.assertEqual(fail["active"],"R2")
        partial=self.at(65,"put",batch={"R2":self.row()})
        self.assertIsNone(partial["active"])
        self.assertEqual(partial["selected"]["R2"]["status"],"待复测")
        self.at(220,"task","--id","R2")
        ok=self.at(319,"put",batch={"R2":{"tier3":self.claim("反例")}})
        self.assertEqual(ok["selected"]["R2"]["used_s"],164)
        self.assertEqual(ok["finished_late"],1)
        self.assertEqual(ok["finished_timed"],1)
        self.assertEqual(ok["finished"],2)
        self.assertEqual(ok["overdue"],["R2"])
        self.assertEqual(self.at(400,"task")["items"]["R2"]["used_s"],164)
        self.assertIsNone(self.at(400,"task")["items"]["R1"]["used_s"])
        self.assertFalse(self.at(402,"put",batch={"R2":self.row()})["selected"]["R2"]["finished"])

    def test_takeover_stops_and_return_does_not_restart(self):
        self.begin()
        self.at(0,"task","--id","R2")
        self.cli("handoff","--user")
        t=self.at(450,"task")
        self.assertTrue(t["paused"])
        self.assertIsNone(t["active"])
        self.cli("task","--id","R2",rc=1)
        self.cli("handoff","--release")
        self.assertEqual(self.at(530,"task")["items"]["R2"]["used_s"],t["items"]["R2"]["used_s"])
        self.assertEqual((self.frozen/"state.json").read_bytes(),self.original)

    def test_suspended_deadline_and_post_close_freeze(self):
        self.begin()
        state,specs=m.snapshot(self.root)
        self.at(0,"task","--id","R3")
        a=timing.snapshot(self.root,state,specs,at=state["deadline"]+100)
        self.assertEqual(a["items"]["R3"]["used_s"],int(state["deadline"]-self.t))
        self.assertIsNone(a["active"])
        with patch.object(m,"now",return_value=self.t+65):
            self.cli("stop","--note","仅离线模拟用户叫停")
        t=self.at(520,"task")
        self.assertEqual(t["items"]["R3"]["used_s"],65)
        self.assertTrue(t["ended"])
        self.publish({"estimate_min":{"R3":22,"R2":12}})
        self.assertEqual(self.at(530,"task")["items"],t["items"])
        with patch.object(m,"now",return_value=self.t+530):
            self.cli("resume","--keep-deadline","--note","仅离线模拟已授权接续")
        self.at(550,"task","--id","R3")
        self.assertEqual(self.at(560,"task")["items"]["R3"]["used_s"],75)

    def test_tamper_and_lock_do_not_change_grading(self):
        self.begin()
        self.at(0,"task","--id","R2")
        data=m.read(self.file)
        data["scope"]="other"
        data["checksum"]=timing.digest({k:v for k,v in data.items() if k!="checksum"})
        m.write(self.file,data)
        self.assertIn("warning",self.at(1,"status"))
        self.assertTrue(self.put(R3=self.row())["task_time"]["warning"])
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R3"]["tier"],2)
        self.file.unlink()
        with self.file.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.cli("task","--id","R2",rc=1)
            self.assertFalse(self.file.exists())
        self.file.symlink_to(self.a)
        self.assertIn("warning",self.at(2,"task"))
        self.cli("task","--id","R2",rc=1)
        self.assertEqual(self.a.read_text(),"mock")

    def test_legacy_and_unknown_id_no_attribution(self):
        self.begin()
        self.cli("task","--id","R99",rc=1)
        self.assertFalse(self.file.exists())
        state,specs=m.snapshot(self.root)
        state.pop("task_clock")
        self.assertFalse(timing.snapshot(self.root,state,specs))
        timing.change(self.root,state,specs,["R1"])
        self.assertFalse(self.file.exists())
        self.assertEqual(timing.limits(30),30)
        self.assertEqual(timing.limits(3600),180)

    def test_inspection_clocks_first_id_even_before_a_tap(self):
        self.start()
        with patch.object(review_device,"Device",self.dev.make):
            result=self.cli("act","adb","--inspect","--id","R2","--id","R3")
        self.assertEqual(result["task_time"]["active"],"R2")
        self.assertEqual(self.cli("guide","--id","R3")["task_time"]["active"],"R2")
        self.assertEqual(self.cli("task")["task_time"]["items"]["R3"]["visits"],0)

    def test_run_timer_precedes_process_and_is_visible_while_grade_writer_busy(self):
        self.begin()
        command=["--root",str(self.root),"run","--id","R2","--node","clock","--",sys.executable,"-B","-c","pass"]
        captured=[]
        original=m.subprocess.Popen
        def start(*args,**kwargs):
            state,specs=m.snapshot(self.root)
            captured.append(timing.snapshot(self.root,state,specs)["active"])
            return original(*args,**kwargs)
        output=io.StringIO()
        with patch.object(m.subprocess,"Popen",side_effect=start),contextlib.redirect_stderr(output):
            self.assertEqual(m.main(command),0)
        self.assertEqual(captured,["R2"])
        self.assertEqual(json.loads(output.getvalue())["task_time"]["active"],"R2")

    def test_expired_active_timer_frozen_across_separate_windows(self):
        self.begin()
        self.at(0,"task","--id","R2")
        end=m.snapshot(self.root)[0]["deadline"]
        with patch.object(m,"now",return_value=end+100):
            self.assertTrue(self.cli("status")["closed"])
        with patch.object(m,"now",return_value=end+10000):
            self.cli("resume","--minutes","30","--note","模拟用户授权")
            self.cli("task","--id","R2")
        with patch.object(m,"now",return_value=end+10030):
            row=self.cli("task")["task_time"]["items"]["R2"]
            self.assertEqual(row["visits"],2)
            self.assertEqual(row["used_s"],int(end-self.t+30))

    def test_completed_zones_never_imply_an_untimed_success(self):
        self.begin()
        self.at(0,"task","--id","R2")
        self.at(130,"put",batch={"R2":self.row(3,tier3=self.claim())})
        self.at(148,"task","--id","R3")
        self.at(170,"put",batch={"R3":self.row(3,tier3=self.claim())})
        t=self.at(195,"task")
        self.assertEqual([t[k] for k in ("finished","finished_timed","finished_in_budget",
                         "finished_in_buffer","finished_late")],[3,2,1,1,0])
        self.assertEqual(t["items"]["R1"]["zone"],"未计时")

    def test_timing_error_cannot_repeat_action_or_prevent_acceptance(self):
        self.start()
        self.frozen.joinpath("task-time.json").write_text("[")
        result=self.segment(dict(tap=self.pick))
        self.assertEqual(result["sent"],1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertIn("warning",result["task_time"])
        self.assertEqual(self.put(R2=self.row())["judged"],2)

    def test_overbooked_guidance_warns_without_cutting_work(self):
        self.begin()
        p=self.publish({"estimate_min":{"R2":170,"R3":40}})
        self.assertGreater(p["task_time"]["estimate_s"],p["task_time"]["window_s"])
        self.assertTrue(p["task_time"]["observe_only"])
        # A job deliberately opened without flow still uses its original scheduling rules.
        t=self.at(5,"status")
        self.assertTrue(t["pressure"])
        self.assertIn("coverage_hint",t)
        self.assertTrue(self.at(20,"task","--id","R2")["current"]["estimate_s"]==10200)


if __name__=="__main__":
    unittest.main()
