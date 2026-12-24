"""Local fixtures only. Never invokes device tools."""
import io
import contextlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mobile_review as m
import progress_view as pv
import review_capture as capture
import review_report as report


class Media(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root/"review"
        self.dir = self.root/"evidence"
        rub = self.root/"rubric.json"
        m.write(rub, [dict(id="R1", type="hard-gate", evidence=["录屏"], anchors={"1":"失败","2":"可用"}),
                      dict(id="R2", anchors={"1":"失败","2":"可用"})])
        self.init = self.call("init", "--serial", "fixture-only", "--model", "test", "--pkg", "example",
                              "--source", self.root, "--rubric", rub)
        self.bridge = self.root/"bridge"
        self.bridge.write_text("""#!/bin/sh
[ "$2" = fixture-only ] && { [ "$1" = -s ] || [ "$1" = -t ]; } || exit 3
base=$(dirname "$0")
shift 2
echo "$*" >> "$base/calls"
case "$*" in
  *screenrecord*) if [ "$DENIED" = yes ]; then echo "permission denied" >&2; exit 1; fi
    case "$*" in *--help*) echo "screenrecord not found" >&2; exit 1;; esac;;
  pull*) printf '....ftypisom' > "$3";;
  "file recv"*json*) echo '{"children":[]}' > "$4";;
  "file recv"*) cp "$base/sample.jpeg" "$4";;
esac
""")
        self.bridge.chmod(0o700)

    def call(self, *args, rc=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = m.main(["--root",str(self.root),*map(str,args)])
        self.assertEqual(status,rc,out.getvalue())
        return json.loads(out.getvalue())

    def test_shared_order_preserves_every_file_and_source_position(self):
        entries = {"evidence/page.png":"普通图", "source/app.ets":"关键 · 15 行",
                   "evidence/old.mp4":"补景","evidence/new-burst.mp4":"主证 · 1–3 秒拖动"}
        for name in entries:
            path = report.original(self.root, {"source":str(self.root)}, name)
            path.write_bytes(b"fixture")
        m.write(self.root/"row", {"R1":dict(tier=2,observed="看到首页",why="可运行",evidence=entries)})
        self.call("put","--input",self.root/"row")
        md = (self.folder/"review.md").read_text()
        line = next(l for l in md.splitlines() if l.startswith("| **R1**"))
        self.assertNotIn("连拍合成",line)
        self.assertIn("连拍合成（非原生录屏）",md)
        self.assertIn("1–3 秒",md)
        self.assertIn("普通图",line)
        self.assertIn('width="210"',md)
        self.assertIn("补景",line)
        self.assertIn("其余 2 份原件",md)
        for name in entries:
            self.assertIn(report.finder(report.original(self.root,{"source":str(self.root)},name)),md)
        art = pv.build_state(self.root)["records"]["test"]["items"]["R1"]["artifacts"]
        self.assertEqual([a["featured"] for a in art],[True,True,False,False])
        self.assertEqual(art[0]["path"],"evidence/old.mp4")
        self.assertEqual(art[1]["path"],"evidence/page.png")
        self.assertEqual(art[2]["url"],"/api/review-source/R1/1")
        self.assertEqual(art[2]["local_path"],str(self.root/"app.ets"))

    def test_extra_is_navigation_only(self):
        m.write(self.folder/"highlights.json", {"R1":["../../secret",1],"R2":"bad"})
        self.assertEqual(report.highlights(self.root, m.snapshot(self.root)[0]),({},{}))
        row = dict(evidence={"a":"首帧","b":"关键 · 终态","c":"过程"})
        main, other = report.selection(row, {"x.mp4":"补充定位 · 过程"}, ["../../secret"])
        self.assertEqual([k for k,_ in main], ["x.mp4","b"])
        self.assertEqual([k for k,_ in other],["a","c"])
        self.assertEqual(len(row["evidence"]),3)
        self.assertEqual(self.init["capture"]["items"],["R1"])

    def test_display_edit_is_invalidated_on_regrade(self):
        row = dict(tier=2,why="原始理由")
        state = dict(items={"R1":row})
        m.write(self.folder/"highlights.json", {"R1":dict(row_sha256=report.fingerprint(row),
                reason="展示用断句。",files=["evidence/first.png"])})
        self.assertEqual(report.highlights(self.root,state)[1]["R1"],"展示用断句。")
        self.assertEqual(row["why"],"原始理由")
        row["tier"] = 1
        self.assertEqual(report.highlights(self.root,state),({},{}))

    def test_legacy_reports_and_strict_tamper_detection(self):
        from test_review_audit import legacy_editions
        legacy_editions(self.root)
        self.call("finish",rc=1)
        self.call("stop","--note","模拟明确叫停，核验空稿")
        state, specs = m.snapshot(self.root)
        for opts in (dict(compact=False), dict(classic=True), {}):
            m.write(self.folder/"review.md",m.render(self.root,state,specs,**opts))
            self.call("verify")
        m.write(self.folder/"review.md","tampered")
        self.call("verify",rc=1)
        self.assertIn("skipped",self.call("record","adb"))
        self.assertFalse(list(self.dir.iterdir()))

    def run_worker(self, device="adb", denied="no"):
        folder = self.dir/"clip-local"
        folder.mkdir()
        with patch.dict(os.environ, {device.upper():str(self.bridge), "DENIED":denied}):
            capture.worker(folder,device,2,m.snapshot(self.root)[0]["start"])
        return m.read(folder/"capture.json")

    def test_native_stays_on_session_device(self):
        data = self.run_worker()
        self.assertEqual(data["video"],"evidence/clip-local/native.mp4")
        self.assertIn("screenrecord --time-limit 2",(self.root/"calls").read_text())
        self.assertEqual(m.snapshot(self.root)[0]["items"],{})

    def test_permission_failure_never_holds_delivery(self):
        data = self.run_worker(denied="yes")
        self.assertIn("permission denied",data["reason"])
        self.assertNotIn("screencap",(self.root/"calls").read_text())
        (self.dir/"start.txt").write_text("fixture launch ok")
        m.write(self.root/"row",{"R1":dict(tier=2,why="模拟启动成功",evidence={"evidence/start.txt":"启动记录"})})
        self.call("put","--input",self.root/"row")
        self.call("finish")
        self.call("verify")

    def test_user_takeover_stops_worker_before_next_device_command(self):
        original = self.bridge.read_text()
        self.bridge.write_text(original.replace('echo "$*" >> "$base/calls"',
            'echo "$*" >> "$base/calls"\ntouch "$base/review/.user-control"\nexec sleep 4'))
        data = self.run_worker()
        self.assertIn("用户接管",data["reason"])
        self.assertEqual(len((self.root/"calls").read_text().splitlines()),1)
        self.assertNotIn("video",data)

    def test_no_burst_on_unsupported_device_and_paired_capture(self):
        data = self.run_worker("hdc")
        self.assertIn("not found",data["reason"])
        self.assertNotIn("video",data)
        self.assertNotIn("snapshot_display",(self.root/"calls").read_text())
        self.assertFalse(list(self.dir.rglob("*.mp4")))
        (self.root/"sample.jpeg").write_bytes(b"\xff\xd8\xffjpeg\xff\xd9")
        with patch.dict(os.environ, {"HDC":str(self.bridge)}):
            shot = self.call("shot","hdc","--tree","--label","确认前")
            shot2 = self.call("shot","hdc","--label","确认后")
        self.assertNotEqual(shot["image"],shot2["image"])
        self.assertEqual(shot["evidence"][shot["image"]],"确认前")
        self.assertEqual(len(shot["evidence"]),2)
        self.assertIn("tree",shot)
        self.assertEqual(m.read(self.root/shot["tree"])["children"],[])
        self.assertNotIn("tree",shot2)
        self.assertIn("uitest dumpLayout -p /data/local/tmp/shot-",(self.root/"calls").read_text())
        self.assertFalse(m.snapshot(self.root)[0]["items"])

    def test_restricted_shot_and_invalid_reply(self):
        (self.root/"sample.jpeg").write_text("not an image")
        with patch.dict(os.environ,{"HDC":str(self.bridge)}):
            self.assertIn("未取得有效截图",self.call("shot","hdc",rc=1)["reason"])
            count = len((self.root/"calls").read_text())
            self.call("handoff","--user")
            self.assertIn("skipped",self.call("shot","hdc","--tree"))
            self.assertIn("skipped",self.call("record","window"))
            self.assertEqual(len((self.root/"calls").read_text()),count)
            self.call("handoff","--release")
            self.call("stop","--note","模拟明确叫停，禁止采集")
            self.assertIn("skipped",self.call("shot","hdc"))

    def test_window_requires_exact_device_process(self):
        lines = (f"11 {capture.EMULATOR} -start First -hdcPort 10004\n"
                 f"12 {capture.EMULATOR} -start Second -hdcPort 10005\n"
                 f"13 /tmp/fake -start Other -hdcPort 10005\n"
                 f"14 /usr/bin/echo {capture.EMULATOR} -start Other -hdcPort 10005\n")
        with patch.object(capture.sys,'platform','darwin'):
            self.assertEqual(capture.emulator_pid("127.0.0.1:10005",lines),12)
            for serial in ("127.0.0.1:1000","remote:10005","127.0.0.1:1","127.0.0.1:65536"):
                with self.assertRaises(ValueError):
                    capture.emulator_pid(serial,lines)
            with self.assertRaises(ValueError):
                capture.emulator_pid("127.0.0.1:10005",lines+lines)
        with patch.object(capture,"window_tool",side_effect=AssertionError("must not start")):
            data = self.run_worker("window")
        self.assertIn("机",data["reason"])

    def test_window_stream_waits_for_ack_and_rejects_wrong_window(self):
        helper=self.root/"helper"
        helper.write_text("""#!/bin/sh
echo '{"pid":42,"window_id":51,"ready":true}'
sleep 0.4
printf '....ftypisom' > "$4"
echo '{"duration":0.4,"decoded_width":20,"audio":false}'
""")
        helper.chmod(0o700)
        s = m.snapshot(self.root)[0]
        with patch.object(capture,"window_tool",return_value=helper),patch.object(capture,"emulator_pid",return_value=42):
            for win in (51,52):
                folder=self.dir/("clip-"+str(win))
                folder.mkdir()
                capture.worker(folder,"window",1,s["start"],window_id=win)
                data=m.read(folder/"capture.json")
                if win==51:
                    self.assertEqual(data['status'],"待回看")
                    self.assertEqual(data['video'],"evidence/clip-51/window.mp4")
                    self.assertFalse(data['audio'])
                else:
                    self.assertIn("回执不匹配",data["reason"])
                    self.assertNotIn("video",data)
            helper.write_text("#!/bin/sh\necho '无录制权限' >&2\nexit 1\n")
            data=self.run_worker('window')
            self.assertIn('无录制权限',data['reason'])
            self.assertNotIn("video",data)
            self.assertFalse((self.root/"calls").exists())

    def test_archive_gallery_hashes_and_excerpts(self):
        from test_review_audit import legacy_editions
        legacy_editions(self.root)
        import review_visual as v
        name = "evidence/sample.json"
        m.write(self.root/name,{"attributes":{"id":"count","text":"Tabs 1"}})
        m.write(self.root/"row", {"R1":dict(tier=2,observed="已读",why="a<b",evidence={name:"列表"})})
        self.call("put","--input",self.root/"row")
        name = next(iter(m.snapshot(self.root)[0]["items"]["R1"]["evidence"]))
        asset = "evidence/original.jpeg"
        (self.root/asset).write_bytes(b"\xff\xd8\xffok")
        result = self.call("finish")
        self.assertTrue(Path(result["gallery"]).is_file())
        before = {p:p.read_bytes() for p in self.folder.glob("*") if p.name in ("state.json","state.sha256","review.md")}
        m.write(self.root/"labels",{"R1":{asset:"对照 <a>", "@extracts":[dict(file=name,id="count",label="数量")]}})
        html=Path(self.call("gallery","--input",self.root/"labels")["gallery"]).read_text()
        self.assertIn("Tabs 1",html)
        self.assertIn("对照 &lt;a&gt;",html)
        self.assertIn("Tabs 1",(self.folder/"visual.md").read_text())
        self.assertIn("../evidence/original.jpeg",(self.folder/"visual.md").read_text())
        self.assertIn("data:image/jpeg;base64,",html)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(self.call("gallery")["extracts"],["R1"])
        state=m.snapshot(self.root)[0]
        self.assertIn("R1",v.supplemental(self.root,state))
        with self.assertRaises(ValueError):
            v.build_manifest(self.root,state,{"R1":{"evidence/../original.jpeg":"no"}})
        self.assertTrue(pv.build_state(self.root)["records"]["test"]["items"]["R1"]["artifacts"][0]['featured'])
        (self.root/asset).write_bytes(b"changed")
        self.assertFalse(v.supplemental(self.root,state))
        self.call("gallery",rc=1)
        self.call("verify")


if __name__ == "__main__":
    unittest.main()
