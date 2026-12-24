import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import mobile_review as m
import classify_deductive as pressure


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root/"review"
        self.state = self.folder/"state.json"
        self.report = self.folder/"review.md"
        self.rub = self.root/"rub.json"
        anchors = {str(i):"档"+str(i) for i in range(4)}
        m.write(self.rub,[dict(id="1",type="hard-gate",anchors=anchors),
                          dict(id="R2",anchors=anchors),dict(id="R3",anchors=dict(anchors,**{"4":"额外"}))])
        self.start = ["init","--model","one","--pkg","app","--serial","dev","--rubric",self.rub]
        self.call(*self.start)
        self.app = self.root/"sample.hap"
        self.app.write_bytes(b"package")
        digest = m.sha(self.app)
        self.ident = dict(pkg="app",serial="dev",identity=dict(match=True,eval_sha=digest,installed_sha=digest))
        self.idfile = self.root/"evidence/id.json"
        m.write(self.idfile,self.ident)
        self.raw = self.root/"evidence/install.log"
        self.raw.write_text("install dev app "+digest)
        self.bind = ["bind","--artifact",self.app,"--identity","evidence/id.json","--raw","evidence/install.log"]
        self.proof = self.root/"evidence/page 1.txt"
        self.proof.write_text("home")
        self.row = dict(tier=2,why="首页有三本书",evidence={"evidence/page 1.txt":"列表第一行"})
        self.finish = ["finish","--note","本轮模拟测试"]

    def call(self,*args,rc=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            actual = m.main(["--root",str(self.root),*map(str,args)])
        self.assertEqual(actual,rc,stream.getvalue())
        return json.loads(stream.getvalue())

    def put(self,items,rc=0):
        data = self.root/"batch.json"
        m.write(data,items)
        return self.call("put","--input",data,rc=rc)

    def stop_partial(self):
        # These regression fixtures deliberately omit one or more third-tier attempts.
        rejected = self.call(*self.finish,rc=1)
        self.assertFalse(rejected["closed"])
        self.assertTrue(rejected["tier3_gate"]["pending"])
        return self.call("stop","--note","用户明确要求停止本次模拟并交现稿")

    def test_mutable_proofs_share_one_version_and_keep_original_time(self):
        from progress_view import build_state
        self.call(*self.bind)
        first, other = "evidence/请求.jsonl", "evidence/results.json"
        for name in (first,other):
            (self.root/name).write_text('{"a":1}\n')
        def observed(key):
            return dict(self.row,observed="请求成功",evidence={key:"关键 · 第一行"})
        self.put(dict(R1=self.row,R2=observed(first),R3=observed(other)))
        state=m.read(self.state)
        self.assertIn("first_pass",state)
        key=next(iter(state["items"]["R2"]["hashes"]))
        self.assertTrue(key.startswith("evidence/snapshots/"))
        self.assertIn(key,state["items"]["R3"]["hashes"])
        self.assertIn("evidence/page 1.txt",state["items"]["R1"]["hashes"])
        (self.root/first).write_text('{"a":1}\n{"b":2}\n')
        (self.root/other).unlink()
        self.put(dict(R2=observed(first)))
        s=m.read(self.state)
        self.assertGreaterEqual(s["last_revisit"],s["first_pass"])
        self.assertNotIn(key,s["items"]["R2"]["hashes"])
        self.assertEqual(s["changes"][0][1]["hashes"],state["items"]["R2"]["hashes"])
        self.assertEqual(self.stop_partial()["judged"],3)
        item=build_state(self.root)["records"]["one"]["items"]["R3"]
        self.assertEqual(item["artifacts"][0]["path"],key)
        self.assertIn(key,self.report.read_text())
        self.call("verify")
        (self.root/key).write_text("changed snapshot")
        self.call("verify",rc=1)

    def test_selective_snapshot_detection(self):
        from review_snapshot import mutable
        for name in ("S014-results.jpeg", "N03-arrived.json", "tree-home.json", "UI-10.xml",
                     "session.mp4", "N001-status.txt", "snapshot-2.png"):
            self.assertFalse(mutable("evidence/"+name,"快照"),name)
        for name in ("fixture-requests.jsonl", "logs.txt", "dump.json", "results.json",
                     "latest-10.json", "latest.png"):
            self.assertTrue(mutable("evidence/"+name,"日志"),name)
        self.assertTrue(mutable("evidence/item-1.data", "固化 · 可复用槽"))

    def test_snapshot_does_not_launder_old_files_or_require_copies(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        name="evidence/on-device.log"
        row=dict(self.row,evidence={name:"日志"})
        p=self.root/name
        p.write_text("old")
        os.utime(p,(1,1))
        self.put(dict(R2=row),rc=1)
        self.assertFalse((p.parent/"snapshots").exists())
        p.write_text("new")
        (p.parent/"snapshots").symlink_to(self.root)
        self.put(dict(R2=row))
        self.assertIn("沿用原件",self.report.read_text())
        self.stop_partial()
        self.call("verify")

    def test_problem_summary_live_updates_and_user_priority(self):
        from progress_view import build_state
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        row=dict(self.row,tier=1, observed="按钮无反应", issue="点开帮助后无法访问支持页面。",cause="帮助")
        self.put(dict(R2=row,R3=dict(row,issue="同根因的现象。")))
        def view():
            return build_state(self.root)["review"]["issues"]
        self.assertEqual(view()[0]["ids"],["R2","R3"])
        self.assertNotIn("同根因的现象。",self.report.read_text())
        self.put(dict(R3=self.row))
        self.assertEqual(view()[0]["ids"],["R2"])
        self.stop_partial()
        self.call("feedback","--id","R2","--tier","2","--note","已能打开")
        self.assertEqual(view(),[])
        self.assertNotIn("## 核心问题",self.report.read_text())
        self.call("feedback","--id","R3","--tier","0","--note","切换无效","--file",self.proof)
        self.assertEqual(view()[0]["text"],"切换无效")
        self.assertIn("反证原件",self.report.read_text().split("## 录屏速查")[0])
        self.call("verify")

    def test_issue_caps_and_legacy(self):
        specs={str(i):{} for i in range(6)}
        state=dict(workflow="2.11",items={rid:dict(tier=1,why=f"问题 {rid}。",inferred="未实测") for rid in specs})
        state["items"]["0"]["issue"]=False
        state["items"]["1"]["issue"]="系统拒绝请求。"+"长"*120
        state["items"]["5"].update(issue="高影响问题。",tier=0)
        problems=m.report.issues(state,specs)
        self.assertEqual(len(problems),3)
        self.assertEqual(problems[0]["ids"],["5"])
        self.assertEqual(problems[1]["text"],"推测：系统拒绝请求。")
        self.assertTrue(all(p["text"].startswith("推测") and len(p["text"])<=100 for p in problems))
        del state["workflow"]
        self.assertFalse(m.report.issues(state,specs))

    def test_user_handoff_works_while_run_holds_lock(self):
        self.call(*self.bind)
        before=m.read(self.state)
        self.call("handoff","--restore","保留数据，复用回环服务")
        path=self.root/"ready"
        process=subprocess.Popen([sys.executable,m.__file__,"--root",self.root,"run","--node","long",
                                  "--seconds","8","--",sys.executable,"-c",
                                  'import time,pathlib; pathlib.Path("'+str(path)+'").touch(); time.sleep(10)'],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        for _ in range(150):
            if path.exists() or process.poll() is not None:
                break
            time.sleep(.02)
        self.assertTrue(path.exists())
        info=self.call("handoff","--user")
        self.assertTrue(info["user"])
        self.assertIn("保留",info["restore"])
        process.communicate(timeout=3)
        self.assertEqual(process.returncode,130)
        self.assertIn("skipped",self.call("record","adb"))
        self.call("run","--node","new","--","true",rc=1)
        self.assertEqual(before["deadline"],m.read(self.state)["deadline"])
        self.assertTrue(m.read(self.state)["runs"][-1]["handoff"])
        self.call("handoff","--release")
        self.call("run","--node","new","--","true")
        self.stop_partial()
        frozen=self.state.read_bytes()
        self.call("handoff","--user")
        self.assertEqual(self.state.read_bytes(),frozen)
        self.call("verify")

    def test_visual_coverage_preserve_rewrites_and_explicit_retirement(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        photo = "evidence/first.jpeg"
        clip = "evidence/legacy-burst.mp4"
        (self.root/photo).write_bytes(b"\xff\xd8\xfftest")
        (self.root/clip).write_bytes(b"not a recording")
        row = dict(self.row, observed="进入列表", evidence={**self.row["evidence"],clip:"采样"})
        coverage = self.put({"R2":row})["visual"]
        self.assertEqual(coverage["review_needed"],["R2"])
        self.assertEqual(coverage["recordings"],[])
        explained = self.put({"R2":{"visual_gap":"采样之间的状态未取得连续视频"}})
        self.assertEqual(explained["visual"]["review_needed"],[])
        self.assertEqual(explained["visual"]["no_visual"],["R2","R3"])
        self.put({"R2":{"add_media":{"evidence/page 1.txt":"无效"}}},rc=1)
        self.assertEqual(self.put({"R2":{"add_media":{photo:"库列表"}}})["visual"]["images"],["R2"])
        self.assertEqual(self.put({"R2":row})["visual"]["unchecked"],["R2"])
        self.assertEqual(self.put({"R2":{"checked_media":[photo]}})["visual"]["review_needed"],[])
        self.assertIn(photo,m.read(self.state)["items"]["R2"]["evidence"])
        data = self.put({"R2":dict(row,retire_media=[photo],visual_gap="主弹窗被权限保护，只有结果日志")})
        self.assertEqual(data["visual"]["images"],[])
        self.assertEqual(data["visual"]["explained"],["R2"])
        self.assertEqual(data["visual"]["review_needed"],[])
        self.assertFalse(m.verify_files(self.root,*m.snapshot(self.root,deep=True)))
        self.assertTrue((self.root/photo).is_file())

    def test_media_review_orders_every_original_before_and_after_regrade(self):
        import progress_view
        from review_visual import summary
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        media=["evidence/receipt.png","evidence/input.png","evidence/result.png","evidence/path.mp4"]
        for n in media:
            (self.root/n).write_bytes(n.encode())
        row=dict(self.row,observed="输入后提交",evidence=dict.fromkeys(media,"同轮画面"))
        initial=self.put({"R2":row})
        self.assertEqual(initial["visual"]["unchecked"],["R2"])
        for bad in ([],media[:1],media+[media[0]],media+["evidence/no.jpg"]):
            self.put({"R2":{"checked_media":bad}},rc=1)
        order=[media[1],media[2],media[3],media[0]]
        self.assertFalse(self.put({"R2":{"checked_media":order}})["visual"]["unchecked"])
        self.assertEqual([f["path"] for f in progress_view.build_state(self.root)["records"]["one"]["items"]["R2"]["artifacts"] if f["featured"]],order[:2])
        self.assertEqual(self.put({"R2":row})["visual"]["unchecked"],["R2"])
        self.assertFalse(self.put({"R2":dict(row,checked_media=order)})["visual"]["unchecked"])
        state,specs=m.snapshot(self.root,deep=True)
        self.assertEqual(m.verify_files(self.root,state,specs),{})
        req={"R2":dict(evidence=["输入/结果截图","操作录屏"])}
        video_only=dict(items={"R2":{"evidence":{media[-1]:"提交动作"}}})
        self.assertEqual(summary(video_only,req)["no_screenshot"],["R2"])
        self.assertEqual(summary(video_only,req)["review_needed"],["R2"])
        self.assertEqual(summary(video_only,req)["no_recording"],[])
        (self.root/media[-1]).write_bytes(b"other bytes")
        self.put({"R2":{"checked_media":order}},rc=1)

    def test_recording_and_finder(self):
        self.call(*self.bind)
        name = "evidence/测评 (1) #2.MP4"
        (self.root/name).write_bytes(b"video")
        row = dict(self.row, evidence={**self.row["evidence"], name: "切换 2–6 秒"})
        self.put({"R1": row})
        md = self.report.read_text()
        line = next(x for x in md.splitlines() if x.startswith("| **R1**"))
        self.assertLess(line.index("▶ 录屏"), line.index("列表第一行"))
        self.assertIn("测评%20%281%29%20%232.MP4", line)
        self.assertIn("`"+str(self.root/name)+"`", md)
        self.assertIn("切换 2–6 秒", md.split("## 逐项分数")[0])
        self.assertIn("`"+str(self.proof)+"`", md)

    def test_extra_clips_display_only(self):
        (self.root/"evidence/v.mp4").write_bytes(b"clip")
        (self.root/"outside.mp4").write_bytes(b"other")
        m.write(self.folder/"recordings.json", [dict(id="R1",file=n,label="示例")
                for n in ("v.mp4", "../outside.mp4", "missing.mp4")])
        self.assertEqual(m.report.extra_clips(self.root),
                         {"R1":{"evidence/v.mp4":"补充定位 · 示例"}})
        self.assertEqual(m.report.ordered(self.row), list(self.row["evidence"].items()))

    def test_partial_and_delivery(self):
        self.call(*self.bind)
        batch = dict(R1=self.row,R2=dict(gap="等待无变化",follow="核动作送达"),R3=dict(self.row,tier=4))
        self.assertEqual(self.put(batch)["pending"],["R2"])
        result = self.stop_partial()
        self.assertTrue(result["closed"])
        self.assertNotIn("未发现预检台账",(self.root/"experience/EVAL-EXPERIENCE.md").read_text())
        self.assertFalse(result["formal"])
        self.assertIn("page%201.txt",self.report.read_text())
        self.assertIn("已判 2/3",self.report.read_text())
        self.assertIn("档位要求 · 额外",self.report.read_text())
        self.call("verify")
        p = subprocess.run([sys.executable,Path(m.__file__).with_name("deliver_mobile.py"),"review","--root",
                            self.root,"verify"],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(json.loads(p.stdout)["formal"])
        self.put(batch,rc=1)
        self.proof.write_text("changed")
        self.call("verify",rc=1)

    def test_hints(self):
        for a in ("两轮", "三次", "10 遍", "连续三次重启", "并行下载", "延迟旧查询", "逐帧采集"):
            self.assertEqual(pressure.pressure_mode(a), "实测", a)
        self.assertEqual(pressure.pressure_mode("连续添加超过上限"), "边界")
        self.assertEqual(pressure.pressure_mode("反复筛选"), "核实可否推断")
        for a in ("第二次打开", "单次点击", "执行一次", "第3次", "打开详情"):
            self.assertIsNone(pressure.pressure_mode(a))
        s = m.rubric(self.rub)
        for spec in s.values():
            spec["anchors"]["3"] = "三轮"
        self.assertEqual(pressure.tier3_hints(s), {"若补三档·实测":["R1","R2"]})

    def test_classifier(self):
        labels = ["重复计算", "反复重启", "三次", "连续超过上限", "重复计算", "重复计算"]
        m.write(self.rub,[dict(id=f"R{i}",anchors={"3":a}) for i,a in enumerate(labels,1)])
        effects = self.root/"effects.json"
        m.write(effects,{str(i):dict(effect_path="pure_recompute",code_pointer="A.ets:3",
                                    argument="同输入同输出") for i in range(1,6)})
        for i in range(1,7):
            m.write(self.root/f"R{i}.json",dict(verdict=dict(tier=2),
                                              rubric_flags=["unreachable-sample"] if i==5 else []))
        ledger, errors = pressure.classify(self.rub,self.root,effects)
        self.assertFalse(errors)
        self.assertEqual([v["class"] for v in ledger.values()],
                         ["deductive","empirical","empirical","empirical","not-deducible-unreachable","empirical"])

    def upgrade(self):
        self.call(*self.bind)
        self.put(dict(R2=self.row,R1=self.row))
        extra = self.root/"evidence/extra.txt"
        extra.write_text("3")
        self.put(dict(R2=dict(tier=3,why="复核三轮",evidence={"evidence/extra.txt":"第三轮"})))
        self.assertEqual(len(m.read(self.state)["items"]["R2"]["hashes"]),2)
        return extra

    def test_partial_review(self):
        self.call(*self.bind)
        partial = dict(gap="已看到入口，详情未核",follow="打开详情",evidence=self.row["evidence"])
        result = self.put(dict(R1=self.row,R2=partial,R3=partial))
        self.assertIn("hint",result)
        self.assertEqual(result["business_judged"],0)
        done = self.stop_partial()
        self.assertEqual((done["judged"],done["business_total"],done["unrecorded"]),(1,2,0))
        self.assertEqual(done["assessment"],"业务项未判档")
        self.assertIn("用户叫停",done["phase"])
        self.assertIn("业务项已判 0/2",self.report.read_text())
        self.assertEqual(self.report.read_text().count("列表第一行"),6)  # table and per-item reading view
        self.call("verify")
        self.proof.write_text("lost")
        self.call("verify",rc=1)

    def test_partial_evidence_loss(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        self.put(dict(R2=dict(gap="只看到入口",follow="核对详情",evidence=self.row["evidence"])))
        self.proof.unlink()
        done = self.call(*self.finish,rc=1)
        self.assertIn("R2",done["errors"])
        self.assertFalse(done["closed"])
        self.call("stop","--note","用户要求保留未完成稿")
        self.assertIn("核对详情",self.report.read_text())
        self.assertEqual(done["assessment"],"无判档")
        self.call("verify")

    def test_zero_is_judged(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row,R2=dict(self.row,tier=0),R3=self.row))
        done = self.stop_partial()
        self.assertEqual((done["business_judged"],done["assessment"]),(2,"全部已判档"))

    def test_base(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        self.put(dict(R2=self.row))
        self.put(dict(R2=dict(review="时序未建立，补看请求日志")))
        self.put(dict(R2=dict(tier=3,why="上档失败",evidence={})),rc=1)
        self.stop_partial()
        self.call("verify")
        self.assertIn("时序未建立",self.report.read_text())
        self.assertEqual(m.read(self.state)["items"]["R2"]["tier"],2)

    def test_restore(self):
        self.upgrade().unlink()
        self.stop_partial()
        self.call("verify")
        rows = m.read(self.state)["items"]
        self.assertEqual(rows["R1"]["tier"],2)
        self.assertEqual(rows["R2"]["tier"],2)
        self.assertIn("三档原件失效",rows["R2"]["review"])

    def test_direct_third_and_no_extra_work(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        self.put(dict(R2=dict(self.row,tier=3)))
        self.stop_partial()
        self.call("verify")
        state = m.read(self.state)
        self.assertEqual(state["items"]["R2"]["tier"],3)
        self.assertFalse(state["runs"])
        self.assertNotIn("bases",state)

    def test_invalid_base(self):
        self.upgrade()
        self.proof.write_text("corrupted")
        self.stop_partial()
        self.assertIsNone(m.read(self.state)["items"]["R2"]["tier"])

    def test_no_resurrection(self):
        extra = self.upgrade()
        self.put(dict(R2=dict(gap="前提错误",follow="重核初态")))
        extra.unlink()
        self.stop_partial()
        self.assertIsNone(m.read(self.state)["items"]["R2"]["tier"])

    def test_isolation(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row,R2=dict(self.row,tier=4),R3=dict(self.row,evidence={})),rc=1)
        self.assertEqual(self.call("status")["pending"],["R2","R3"])
        self.assertIn("量表无对应档位",m.read(self.state)["items"]["R2"]["gap"])
        self.put(dict(R2=dict(self.row,tier=True)),rc=1)
        self.put(dict(R2=dict(self.row,evidence={"evidence/../sample.hap":"错误"})),rc=1)
        (self.root/"evidence/link").symlink_to(self.app)
        self.put(dict(R2=dict(self.row,evidence={"evidence/link":"错误"})),rc=1)
        self.put(dict(R3=dict(self.row,evidence={"evidence/other":"另一项"})),rc=1)
        (self.root/"evidence/other").write_text("different")
        self.put(dict(R3=dict(self.row,evidence={"evidence/other":"另一项"})))
        self.proof.write_text("drift")
        self.assertEqual(self.stop_partial()["pending"],["R1","R2"])
        self.call("verify")

    def test_identity(self):
        self.put(dict(R2=self.row),rc=1)
        self.app.write_bytes(b"different")
        self.assertIn("--artifact",self.call(*self.bind,rc=1)["blocked"])
        self.app.write_bytes(b"package")
        m.write(self.idfile,dict(self.ident,serial="other"))
        self.call(*self.bind,rc=1)
        m.write(self.idfile,dict(self.ident,identity=dict(self.ident["identity"],installed_sha="wrong")))
        self.call(*self.bind,rc=1)
        m.write(self.idfile,self.ident)
        self.call(*self.bind)
        self.call(*self.bind,rc=1)
        self.app.write_bytes(b"new")
        self.call(*self.finish,rc=1)

    def test_halt(self):
        self.call(*self.bind)
        self.put(dict(R1=dict(self.row,tier=1)),rc=2)
        self.assertIn("停手通知",self.report.read_text())
        from progress_view import build_state
        self.assertTrue(build_state(self.root)["gates"]["hard_gate"]["halt"])
        self.call(*self.finish,rc=1)
        self.call("run","--node","x","--","false",rc=1)
        self.assertFalse(m.read(self.state)["runs"])

    def test_deadline(self):
        self.call(*self.bind)
        state = m.read(self.state)
        end = state["deadline"]
        self.assertEqual(end-state["start"], 10800)
        self.call(*self.start,rc=1)
        with patch.object(m, "now", return_value=end-1199):
            self.assertEqual(self.call("status")["collect"], 1199)
            self.call("run","--node","late","--","true")
            os.utime(self.proof, (m.now(),m.now()))
            self.put(dict(R1=self.row))
        with patch.object(m, "now", return_value=end):
            done = self.call(*self.finish)
            self.assertTrue(done["expired"] and done["closed"])
            self.assertEqual(done["remaining"], 0)
            self.assertIn("等你决定是否继续",self.report.read_text())
            log = self.root/"experience/EVAL-EXPERIENCE.md"
            before = (self.report.read_bytes(), log.read_bytes())
            self.put(dict(R2=self.row),rc=1)
            self.call("run","--node","late","--","true",rc=1)
            self.call("status")
            self.call("verify")
            self.assertEqual(before,(self.report.read_bytes(), log.read_bytes()))
        m.write(self.state,dict(state,deadline=end+1))
        self.call("status",rc=1)

    def test_deadline_during_finish(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        state = m.read(self.state)
        deadline = state["deadline"]
        with patch.object(m,"now",return_value=deadline-2) as timer:
            def work(*_):
                timer.return_value = deadline+1
                return {"R1":"迟到的校验"}
            with patch.object(m,"verify_files",side_effect=work):
                self.assertTrue(self.call(*self.finish)["expired"])
        self.assertEqual(m.read(self.state)["items"], state["items"])
        self.assertIn("已到期",self.report.read_text())
        self.assertNotIn("迟到的校验",self.report.read_text())

    def test_legacy_clock_and_verification(self):
        state = m.read(self.state)
        state["format"] = m.LEGACY
        state.pop("tier3_plan")
        state.pop("tier3_gate")
        m.save(self.root, state, m.rubric(self.rub))
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        with patch.object(m, "now", return_value=state["deadline"]-1199):
            self.assertEqual(self.call("status")["collect"], 0)
            self.call("run","--node","late","--","true",rc=1)
            self.call(*self.finish)
            self.call("verify")
        self.assertEqual(m.read(self.state)["report_version"], 2)
        self.assertNotIn("人话版给分证据", self.report.read_text())

    def test_gate_before_install(self):
        fail = dict(self.row,tier=0,why="指定命令未构建出安装包。", cause="构建缺入口模块")
        self.put(dict(R1=dict(fail,inferred="推测不能安装")), rc=1)
        self.assertFalse(m.read(self.state).get("halt"))
        self.put(dict(R3=self.row,R1=fail),rc=2)
        self.assertNotIn("R3",m.read(self.state)["items"])
        self.assertIn("构建缺入口模块",self.report.read_text())
        self.assertIn("返场重新 rollout",self.report.read_text())
        self.call("resume","--minutes","5","--note","继续",rc=1)

    def test_root_after_subcommand_and_measured_caveat(self):
        p = subprocess.run([sys.executable,Path(m.__file__).with_name("deliver_mobile.py"),
                            "review","status","--root",self.root], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["total"], 3)
        self.put(dict(R1=dict(self.row, observed="干净安装成功。", inferred="只做了一轮。",
                              review="再测第二轮。")))
        r = m.read(self.state)["items"]["R1"]
        self.assertEqual(r["observed"],"干净安装成功。")
        self.assertNotIn("inferred", r)
        self.assertIn("只做了一轮。",r["review"])
        self.assertIn("再测第二轮。",r["review"])
        self.call(*self.bind)
        self.stop_partial()
        self.call("verify")

    def test_user_correction(self):
        from progress_view import build_state
        self.call(*self.bind)
        self.put(dict(R1=self.row,R2=self.row,R3=self.row))
        done = self.stop_partial()
        result = self.call("feedback","--id","R2","--note","实机可打开","--tier",3,"--file",self.proof)
        self.assertEqual(done["score"],result["score"])
        self.assertNotEqual(result["score"], result["revised_score"])
        self.assertIn("人工定档　3 档",self.report.read_text())
        self.assertIn("实机可打开",(self.root/"experience/EVAL-EXPERIENCE.md").read_text())
        d = build_state(self.root)["records"]["one"]["items"]["R2"]
        self.assertEqual((d["tier"],d["human_tier"]),(2,3))
        self.assertEqual(d["feedback"],["实机可打开"])
        self.assertEqual(d["feedback_paths"],[str(self.proof)])
        ideas = (self.root/"experience/EVAL-IMPROVEMENTS.md").read_text()
        self.assertNotIn("实机可打开", ideas)
        self.assertNotIn("用户定为 3 档", ideas)
        self.assertIn("用户定为 3 档",(self.root/"experience/EVAL-EXPERIENCE.md").read_text())
        self.call("verify")
        self.call("feedback","--id","R1","--note","实际缺入口","--tier","1",rc=2)
        self.assertIn("实际缺入口",self.report.read_text())

    def test_tier3_scope_survives_first_pass_and_note_only_edits(self):
        from progress_view import build_state
        self.call(*self.bind)
        self.assertNotIn("tier3_scope", self.put(dict(R1=self.row, R2=self.row)))
        result = self.put(dict(R3=self.row))
        # R1 is a gate, R3 goes up to 4. Covering the rubric says nothing about depth.
        self.assertEqual(result["tier3_scope"], ["R2"])
        self.assertIn("可测", result["hint"])
        self.assertEqual(m.read(self.state)["tier3_scope"], ["R2"])
        self.assertEqual(build_state(self.root)["review"]["tier3_scope"], ["R2"])
        self.call("handoff","--user")
        self.assertIn("停止",build_state(self.root)["review"]["hint"])
        self.call("handoff","--release")
        self.assertEqual(self.put(dict(R2=dict(review="建议再测一次")))["tier3_scope"], ["R2"])
        self.assertEqual(self.put(dict(R2=dict(self.row,tier=3,inferred="推断")))["tier3_scope"], ["R2"])
        self.assertNotIn("tier3_scope", self.put(dict(R2=dict(self.row,tier=3,observed="已核"))))
        self.put(dict(R2=self.row))
        closed = self.stop_partial()
        self.assertIn("用户叫停",closed["phase"])
        self.assertIn("未完成",closed["hint"])
        self.assertEqual(self.call("verify")["tier3_scope"],["R2"])
        self.assertNotIn("tier3_scope",self.call("feedback","--id","R2","--note","用户已核","--tier",2))

    def test_resume_same_deadline_retains_history_and_excludes_closed_gap(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row,R2=self.row))
        args = ["resume","--keep-deadline","--note","用户要求用剩余时间复查"]
        self.call(*args,rc=1)
        self.stop_partial()
        original, old = m.read(self.state), self.report.read_bytes()
        self.call("resume","--note","不得另开一轮",rc=1)
        self.call(*args,"--minutes","10",rc=1)
        self.call("resume","--keep-deadline","--note"," ",rc=1)
        self.assertEqual(original,m.read(self.state))
        t = original["closed_at"] + 300
        with patch.object(m,"now",return_value=t):
            result = self.call(*args)
            self.assertEqual(result["remaining"],int(original["deadline"]-t))
            resumed = m.read(self.state)
            for key in ("start","deadline","items","identity","first_pass","changes"):
                self.assertEqual(resumed.get(key),original.get(key))
            self.assertFalse(resumed.get("windows"))
            self.assertEqual(resumed["continuations"][-1]["minutes"],0)
            self.assertEqual((self.folder/"before-resume-1.md").read_bytes(),old)
            self.assertFalse(result["closed"])
            self.call(*args,rc=1)
            p = self.root/"evidence/during-pause.txt"
            p.write_text("收尾期间")
            os.utime(p,(t-1,t-1))
            self.put(dict(R2=dict(self.row,evidence={"evidence/during-pause.txt":"不采纳"})),rc=1)
            self.assertEqual(m.read(self.state)["items"],original["items"])
            self.put(dict(R2=dict(self.row,observed="核对旧证据")))
            self.stop_partial()
            self.call("verify")
            self.call(*args)
        with patch.object(m,"now",return_value=original["deadline"]):
            self.assertTrue(self.call("status")["expired"])
            self.call(*args,rc=1)
            self.call("resume","--minutes","5","--note","用户另准五分钟")
            self.assertTrue((self.folder/"before-resume-3.md").is_file())
            self.assertEqual((self.folder/"before-resume-1.md").read_bytes(),old)

    def test_no_same_window_resume_on_halt_or_after_deadline(self):
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        self.stop_partial()
        original = m.read(self.state)
        args = ["resume","--keep-deadline","--note","继续"]
        with patch.object(m,"now",return_value=original["deadline"]):
            self.call(*args,rc=1)
        self.call("feedback","--id","R1","--tier",1,"--note","硬门槛失败",rc=2)
        self.call(*args,rc=1)
        self.assertFalse((self.folder/"before-resume-1.md").exists())

    def test_idle_expiry_and_authorized_resume(self):
        import review_session
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        state = m.read(self.state)
        with patch.object(m,"now",return_value=state["deadline"]+30):
            review_session.settle(self.root)
            done = self.report.read_bytes()
            self.assertTrue(m.read(self.state)["expired"])
            self.call("resume","--minutes","0","--note","无",rc=1)
            resumed = self.call("resume","--minutes","15","--note","用户同意再测 15 分钟")
            self.assertEqual(resumed["remaining"],900)
            self.assertEqual(done,(self.folder/"before-resume-1.md").read_bytes())
            self.call("resume","--minutes","5","--note","重复",rc=1)
            bad = self.root/"evidence/pause.txt"
            bad.write_text("非测评期间")
            os.utime(bad,(m.now()-2, m.now()-2))
            self.put(dict(R2=dict(self.row,evidence={"evidence/pause.txt":"暂停期间"})),rc=1)
            self.put(dict(R2=self.row))
            self.stop_partial()
            self.call("verify")

    def test_explicit_continue_without_minutes(self):
        end = m.read(self.state)["deadline"]
        self.call("resume","--note","继续",rc=1)
        with patch.object(m,"now",return_value=end+1):
            self.assertTrue(self.call("status")["expired"])
            resumed = self.call("resume","--note","继续")
            self.assertEqual(resumed["remaining"],10800)
            self.assertFalse(resumed["expired"])

    def test_weighted_score(self):
        import review_report as report
        specs = m.rubric(self.rub)
        scores = {"R1":3,"R2":3,"R3":0}
        self.assertEqual(report.total(specs,scores),"66.67%")
        self.assertIsNone(report.total(specs,{"R1":3}))
        specs["R1"]["weight"]="1/4"
        self.assertIsNone(report.total(specs,scores))
        specs["R2"]["weight"]="25%"
        specs["R3"]["weight"]=0.5
        self.assertEqual(report.total(specs,scores),"50.00%")
        self.assertEqual(report.total(specs,dict(scores,R3=4)),"100.00%")

    def test_each_put_and_inferred(self):
        from progress_view import build_state
        self.call(*self.bind)
        o = dict(self.row, observed="进入设置页，显示了 10 组。")
        with patch.object(sys,"stdin",io.StringIO(json.dumps({"R1":o}))):
            first = self.call("put")
        self.assertEqual(first["latest"]["id"],"R1")
        self.assertIsNone(first["score"])
        x = dict(o, inferred="只显示文案，未点击，支持入口可能无法使用，暂给 1 档。", tier=1,
                 why="设置可用。字号生效。支持入口未验证。暂给一档。",review="点支持入口复核。")
        self.put(dict(R2=x))
        report = self.report.read_text()
        self.assertIn("人话版给分证据",report)
        self.assertIn("实测＋推测", report)
        self.assertIn(x["inferred"], report)
        self.assertIn(x["observed"], report)
        d = build_state(self.root)
        self.assertEqual(d["review"]["latest"]["tier"], 1)
        self.assertEqual(d["records"]["one"]["items"]["R2"]["basis"], "实测＋推测")
        pure = dict(self.row,inferred="从代码推测三轮行为一致，暂给 3 档。",tier=3)
        done = self.put(dict(R3=pure))
        self.assertEqual(done["kinds"],{"完整实测":1,"实测＋推测":1,"纯推测":1})
        self.assertEqual(done["score"],"58.33%")
        self.assertIn("加权初评 58.33%",self.report.read_text())
        changed = self.put(dict(R2=o))
        self.assertEqual(changed["latest"]["previous"],1)
        self.assertEqual(changed["latest"]["tier"],2)
        self.assertEqual(m.read(self.state)["changes"][0][1],dict(x,hashes=m.read(self.state)["items"]["R1"]["hashes"]))
        self.stop_partial()
        self.call("verify")

    def test_source_link_and_retention(self):
        import progress_view as pv
        source = self.root/"product"
        source.mkdir()
        code = source/"screen.ets"
        code.write_text("function read() {}")
        os.utime(code,(1,1))
        state = m.read(self.state)
        state.update(source=str(source),judge="evamux/qwen4-max")
        m.save(self.root,state,m.rubric(self.rub))
        self.call(*self.bind)
        self.put(dict(R1=self.row))
        row = dict(tier=1, inferred="从源码推测不可点击，未实测，初评 1 档。",
                   why="源码只展示文案。",evidence={"source/screen.ets":"源码第 1 行"})
        self.put(dict(R2=row))
        self.assertIn("evamux/qwen4-max",self.report.read_text())
        self.assertIn(str(code), self.report.read_text())
        rec = pv.build_state(self.root)["records"]["one"]["items"]["R2"]
        self.assertEqual(rec["artifacts"][0]["url"],"/api/review-source/R2/0")
        self.put(dict(R3=dict(row,evidence={"source/../sample.hap":"越界"})),rc=1)
        (source/"jump").symlink_to(self.app)
        self.put(dict(R3=dict(row,evidence={"source/jump":"链接"})),rc=1)
        self.stop_partial()
        self.call("verify")
        code.write_text("changed")
        self.call("verify",rc=1)

    def test_runtime(self):
        head=["run","--node","broken","--seconds",1,"--",sys.executable,"-c"]
        self.call(*head,"import time; time.sleep(12)",rc=124)
        self.call(*head,"raise SystemExit(4)",rc=4)
        self.call(*head,"pass",rc=1)
        self.call("run","--node","independent","--",sys.executable,"-c","pass")
        self.assertEqual(len(m.read(self.state)["runs"]),3)

    def test_review_progress(self):
        import progress_view as pv
        self.assertEqual(pv.build_state(self.root)["review"]["phase"], "核验身份")
        self.call(*self.bind)
        self.put(dict(R1=self.row,R2=dict(gap="时间不足",follow="核对截图")))
        self.put(dict(R1=dict(self.row,evidence={})),rc=1)
        before = {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        with patch.object(pv,"_ps_text",side_effect=AssertionError), patch.object(m,"proof_hash",side_effect=AssertionError):
            data = pv.build_state(self.root)
        self.assertEqual(before,{p:p.stat().st_mtime_ns for p in self.root.rglob("*")})
        summary = data["review"]
        self.assertEqual((summary["judged"],summary["gaps"],summary["unrecorded"]),(1,1,1))
        self.assertEqual(summary["pending"],["R2","R3"])
        self.assertEqual(data["pipeline"]["source"],"review")
        records = data["records"]["one"]["items"]
        self.assertEqual(records["R2"]["follow"],"核对截图")
        art = records["R1"]["artifacts"][0]
        self.assertIn("page%201.txt",art["url"])
        self.assertEqual(art["caption"],"列表第一行")
        self.assertTrue(data["report"]["url"].endswith("/review/review.md"))
        deadline = m.read(self.state)["deadline"]
        for offset, phase in ((-1199,"取证与判档"),(0,"已到期")):
            with patch.object(m,"now",return_value=deadline+offset):
                self.assertEqual(pv.build_state(self.root)["review"]["phase"],phase)
        self.stop_partial()
        self.assertEqual(pv.build_state(self.root)["review"]["remaining"],0)
        self.proof.unlink()
        self.assertEqual(pv.build_state(self.root)["alerts"][0]["kind"],"原件缺失")
        self.state.write_text("{}")
        self.assertIn("fatal_error",pv.build_state(self.root))

    def test_time_budget_and_clock(self):
        first=m.read(self.state)
        args=["--root",str(self.root/"other"),*map(str,self.start)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main([*args,"--minutes","181"]),1)
            self.assertEqual(m.main([*args,"--started-at",m.stamp(time.time()-10801)]),1)
        with patch.object(m,"now",return_value=first["start"]-90):
            self.call("status",rc=1)
        self.assertFalse((self.root/"other/review").exists())

    def test_frozen(self):
        self.call(*self.bind)
        os.utime(self.proof,(1,1))
        self.put(dict(R1=self.row),rc=1)
        (self.folder/"rubric.json").write_text(self.rub.read_text()+" ")
        self.call("status",rc=1)


if __name__ == "__main__":
    unittest.main()
