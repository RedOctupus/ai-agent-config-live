"""Offline handoff between actions, per-item evidence candidates and ordinary put."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import mobile_review as m
import test_review_guidance as g
from test_review_segment import Job


class Bundle(Job,unittest.TestCase):
    publish=g.Guidance.publish

    def prepare(self):
        self.start()
        self.publish(dict(items=dict(R2=dict(quote="再拖同一卡",sequence=["改父级","改父级","撤销","再拖"],
                                                   same=[2,4],continuous=True,each=True)),
                          groups=[dict(ids=["R2","R3"],kind="near")]))

    def bundle(self,*opts,batch=None,rc=0,ids=("R2",)):
        args=[x for rid in ids for x in ("--id",rid)]
        args.extend(opts)
        if batch is not None:
            args.extend(["--input","-"])
        before={p:p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch("review_objections.read",side_effect=AssertionError):
            out=self.cli("bundle",*args,batch=batch,rc=rc)
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        return out

    def seq(self):
        return [dict(tap=self.pick,event="改父级"),dict(tap=self.pick,event="改父级"),
                dict(tap=self.go,event="撤销")]

    def test_missing_last_and_matching_reference_still_need_primary_evidence(self):
        self.prepare()
        earlier=self.segment(*self.seq())
        self.assertEqual(earlier["summary"]["R2"]["missing"],["再拖"])
        self.assertEqual([r["event"] for r in earlier["actions"]],["改父级","改父级","撤销"])
        later=self.segment(dict(tap=self.pick,event="再拖"))
        self.assertIn("改父级",later["summary"]["R2"]["missing"])
        self.assertEqual(len(self.bundle()["parts"]),2)
        wrong=self.segment(*self.seq(),dict(tap=self.go,event="再拖"))
        self.assertFalse(wrong["summary"]["R2"]["same_locator"])
        right=self.segment(*self.seq(),dict(tap=self.pick,event="再拖"))
        summary=right["summary"]["R2"]
        self.assertTrue(summary["same_locator"])
        self.assertFalse(summary["missing"])
        self.assertEqual(summary["no_expect_lines"],[1,2,3,4])
        self.assertNotIn("outcome",summary)
        self.assertIn("同一卡",summary["anchor"])
        self.assertEqual(right["sent"],4)
        self.assertNotIn("tier",self.bundle("--part",right["part"])["parts"][0])

    def test_preparation_read_first_failure_and_other_question_are_not_proof(self):
        self.prepare()
        self.dev.active=False
        a=self.segment(dict(ensure=self.pick,checked=True,event="改父级"),
                       dict(read=self.pick,field="checked",event="改父级"),
                       dict(tap=self.go,ids=["R3"],event="交替"),
                       dict(tap=self.pick,ids=["R2"],event="改父级",expect=[[self.pick,"checked",True]]),
                       ids=("R2","R3"),rc=1)
        self.assertEqual(a["sent"],3)
        self.assertEqual(a["summary"]["R2"]["action_lines"],[4])
        self.assertEqual(a["summary"]["R2"]["issues"],[4])
        self.assertEqual(a["summary"]["R2"]["missing"],["改父级","改父级","撤销","再拖"])
        out=self.bundle("--part",a["part"])
        self.assertEqual([e["line"] for e in out["parts"][0]["events"]],[1,2,4])
        self.assertIn("逐次记录",a["summary"]["R3"]["anchor"])

    def test_cross_question_shared_log_is_one_file_with_separate_labels(self):
        self.start()
        seg=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]]),
                         dict(tap=self.go,ids=["R3"]),ids=("R2","R3"))
        out=self.bundle(ids=("R2","R3"))
        refs={v["path"]:k for k,v in out["files"].items()}
        alias=refs[seg["log"]]
        self.assertEqual(out["files"][alias]["ids"],["R2","R3"])
        self.assertNotIn("R2",out["files"][refs[seg["last"]["after"]]]["ids"])
        rows=dict(R2=self.row(evidence={alias:"第 1 行核勾选"}),R3=self.row(evidence={alias:"第 2 行核提交"}))
        self.assertEqual(self.bundle(batch={"R2":rows["R2"]})["draft"]["R2"]["evidence"],
                         {seg["log"]:"第 1 行核勾选"})
        bad=self.bundle(batch=rows,ids=("R2","R3"))
        self.assertNotIn("checked_media",str(bad["draft"]))
        self.assertEqual(bad["draft"],self.bundle("--emit",batch=rows,ids=("R2","R3")))
        self.put(**bad["draft"])
        self.assertTrue({"R2","R3"}<=set(self.cli("status")["tier3_gate"]["pending"]))
        self.assertGreaterEqual(len(self.bundle("--from-id","R2",ids=("R3",))["files"]),2)

    def test_one_bad_item_keeps_valid_draft_and_no_act_of_put(self):
        self.start()
        a=self.segment(dict(tap=self.pick),ids=("R2","R3"))
        out=self.bundle(ids=("R2","R3"))
        alias=next(k for k,v in out["files"].items() if v["path"]==a["log"])
        rows=dict(R2=self.row(evidence={alias:"第 1 行核观察"}),R3=self.row(evidence={"unknown":"错原件"}))
        preview=self.bundle(batch=rows,ids=("R2","R3"),rc=1)
        self.assertEqual(set(preview["draft"]),{"R2"})
        self.assertIn("R3",preview["errors"])
        self.assertNotIn("R2",self.bundle("--emit",batch=rows,ids=("R2","R3"),rc=1))
        self.assertEqual(set(m.read(self.frozen/"state.json")["items"]),{"R1"})
        preview=self.bundle(batch=dict(R2=self.row(evidence={alias:"X"},why="")),rc=1)
        self.assertIn("依据",preview["errors"]["R2"])

    def test_changed_trees_logs_and_edited_index_rejected(self):
        self.start()
        for where in ("tree","log","index"):
            part=self.segment(dict(tap=self.pick))
            p=dict(log=self.root/part["log"],tree=self.root/part["last"]["after"],
                   index=self.frozen/"segments"/(part["part"]+".json"))[where]
            if where=="index":
                m.write(p,dict(m.read(p),sent=22))
            else:
                p.write_text("{}\n")
            self.bundle("--part",part["part"],rc=1)
        valid=self.segment(dict(tap=self.pick))
        self.assertEqual([p["part"] for p in self.bundle()["parts"]],[valid["part"]])
        self.assertTrue(self.bundle()["warnings"])
        self.bundle("--part","../elsewhere",rc=1)
        self.bundle("--part",valid["part"],ids=("R3",),rc=1)

    def test_final_receipt_required_and_only_confirmed_media_in_draft(self):
        self.start()
        clip=self.ev/"clip-abcdefgh"
        clip.mkdir()
        name=str((clip/"capture.json").relative_to(self.root))
        movie=clip/"native.mp4"
        movie.write_bytes(b"dummy contents")
        info=dict(status="已发起设备录屏",pkg="app",serial="dev",device="adb",started=m.now(),seconds=30)
        m.write(self.root/name,info)
        seg=self.segment(dict(tap=self.pick),clip=name)
        waiting=self.bundle()
        self.assertTrue(waiting["warnings"])
        self.assertNotIn("native.mp4",str(waiting["files"]))
        self.bundle("--file",str(movie.relative_to(self.root)),rc=1)
        info.update(status="待回看",video=str(movie.relative_to(self.root)))
        m.write(self.root/name,info)
        done=self.bundle("--part",seg["part"])
        alias=next(k for k,v in done["files"].items() if v["path"]==info["video"])
        self.assertNotIn(name,[v["path"] for v in done["files"].values()])
        r=self.row(evidence={alias:"画面中点选对象"})
        self.assertNotIn("checked_media",str(self.bundle(batch=dict(R2=r))["draft"]))
        r.update(checked_media=[alias])
        draft=self.bundle("--emit",batch=dict(R2=r))
        self.assertEqual(draft["R2"]["checked_media"],[info["video"]])
        self.put(**draft)
        info.update(serial="other")
        m.write(self.root/name,info)
        self.bundle("--file",name,rc=1)
        self.assertNotIn("native.mp4",str(self.bundle()["files"]))

    def test_manual_files_work_without_action_script_and_tier3_is_user_supplied(self):
        self.start()
        opts=["--file","evidence/run.log"]
        data=self.bundle(*opts)
        alias,=data["files"]
        row=self.row(evidence={alias:"日志第 2 行"},tier3=self.claim("反例"))
        row["tier3"]["checks"][0].update(file=alias)
        payload=self.bundle(*opts,"--emit",batch=dict(R2=row))
        self.assertEqual(payload["R2"]["tier3"]["checks"][0]["file"],opts[1])
        self.put(**payload)
        self.assertNotIn("R2",self.cli("status")["tier3_gate"]["pending"])
        self.bundle("--file","evidence/../review/state.json",rc=1)
        self.bundle("--file","evidence/install.log",rc=1)
        self.bundle("--file","evidence/id.json",rc=1)
        self.bundle("--file","evidence/run.log",ids=("R1",),rc=1)
        (self.ev/"run.log").write_text("changed")
        self.bundle(*opts,batch=dict(R2=row),rc=1)

    def test_replaced_after_preview_or_stale_item_cannot_be_silently_accepted(self):
        self.start()
        name="evidence/extra.log"
        source=self.root/name
        source.write_text("original")
        opts=["--file",name]
        key,=self.bundle(*opts)["files"]
        row=self.row(evidence={key:"第一行对照"})
        draft=self.bundle(*opts,"--emit",batch=dict(R2=row))
        source.write_text("replacement")
        out=self.put(rc=1,**draft)
        self.assertIn("R2",out["errors"])
        self.assertNotIn("R2",m.read(self.frozen/"state.json")["items"])
        source.write_text("original")
        self.put(R2=self.row(tier=1))
        self.put(rc=1,**draft)
        self.assertEqual(m.read(self.frozen/"state.json")["items"]["R2"]["tier"],1)

    def test_edited_previous_original_not_exposed_as_valid_candidate(self):
        self.start()
        self.put(R2=self.row())
        rec=m.read(self.frozen/"state.json")["items"]["R2"]
        name,=rec["evidence"]
        (self.root/name).write_bytes(b"bad")
        out=self.bundle()
        self.assertTrue(out["warnings"])
        self.assertFalse(out["files"])

    def test_repeated_actions_report_effects_first_issue_and_unverified_cycles(self):
        self.start()
        a=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]],independent=True),
                       ids=("R3",),repeat=6,rc=1)
        self.assertEqual(a["summary"]["R3"]["issues"],[2,4,6])
        self.assertEqual(a["profile"]["actions_by_type"],{"tap":6})
        self.assertEqual(a["actions"][1]["values"],[False])
        self.assertEqual(a["actions"][2]["cycle"],3)
        self.assertGreaterEqual(a["profile"]["elapsed_s"],0)
        self.assertTrue("rounds" in a["summary"]["R3"])

    def test_command_without_event_is_unlabelled_not_missing(self):
        self.start()
        self.publish(dict(items=dict(R2=dict(quote="再提交",sequence=["提交"],each=True))))
        part=self.segment(dict(tap=self.go),dict(read=self.pick,field="checked"),dict(read=self.go))
        data=part["summary"]["R2"]
        self.assertNotIn("missing",data)
        self.assertEqual(data["unlabelled_lines"],[1])
        self.assertEqual(data["no_expect_lines"],[1])
        self.assertEqual(data["read_lines"],[2,3])
        self.assertEqual(data["anchor2"],"达标")
        self.assertIn("未标记",data["notice"])
        self.assertEqual(part["reads"],2)
        self.assertEqual(self.bundle()["parts"][0]["summary"]["R2"],data)

    def test_preflight_warns_when_a_counterclaim_depends_on_a_guess(self):
        self.start()
        opts=["--file","evidence/run.log"]
        data=self.bundle(*opts)
        alias,=data["files"]
        row=self.row(tier=1,evidence={alias:"L2 核回读"},tier3=self.claim("前提失败"),
                     inferred="根据按钮文案猜测业务预期是只剩一条")
        out=self.bundle(*opts,batch=dict(R2=row))
        self.assertTrue(out["warnings"])
        self.assertIn("锚点",out["warnings"][0])
        self.assertEqual(out["draft"]["R2"]["tier"],1)
        self.assertFalse(out["errors"])

    def test_per_question_errors_never_suppress_an_independent_submission(self):
        self.start()
        for k in (2,3):
            (self.ev/f"extra{k}.txt").write_text(str(k))
        opts=["--file","evidence/extra2.txt","--file","evidence/extra3.txt"]
        data=self.bundle(*opts,ids=("R2","R3"))
        a,b=data["files"]
        rows={k:self.row(evidence={alias:"本题可见状态"}) for k,alias in (("R2",a),("R3",b))}
        draft=self.bundle(*opts,"--emit",batch=rows,ids=("R2","R3"))
        (self.ev/"extra2.txt").write_text("replaced")
        out=self.put(rc=1,**draft)
        self.assertEqual(set(out["errors"]),{"R2"})
        self.assertEqual(set(m.read(self.frozen/"state.json")["items"]),{"R1","R3"})


if __name__=="__main__":
    unittest.main()
