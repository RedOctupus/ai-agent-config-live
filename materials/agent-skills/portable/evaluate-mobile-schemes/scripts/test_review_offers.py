"""Only disposable documents, mock transport and inert code. No device or external calls."""
import os
import unittest
from unittest.mock import patch

import mobile_review as m
import review_workspace as book
import test_review_support as fixture


class Offers(unittest.TestCase):
    setUp=fixture.Support.setUp
    cli=fixture.Support.cli
    init=fixture.Support.init
    put=fixture.Support.put
    row=fixture.Support.row
    lead=fixture.Support.lead
    support=fixture.Support.support
    alert=fixture.Support.alert

    def prepare(self):
        self.lead(4,False)
        folder=book.home(self.root)
        (folder/"tools").mkdir(parents=True)
        (folder/"samples").mkdir()
        self.marker=folder/"executed"
        self.tool=folder/"tools/times.py"
        self.tool.write_text("open("+repr(str(self.marker))+",'x').close()")
        self.log=folder/"samples/trace.log"
        self.log.write_text("old matched\nvariant matched\nother blocked\n")
        self.f=folder/"offer.json"
        self.doc=dict(ids=["R2"],file="tools/times.py",log="samples/trace.log",artifact=m.sha(self.a),
                      tested_sha256=m.sha(self.tool),purpose="对齐请求和响应",limits="只读主机原件",
                      checks=dict(normal=1,variant=2,counter=3),reviewed=True)

    def publish(self,rc=0,**change):
        m.write(self.f,dict(self.doc,**change))
        return self.support("offer","--input",self.f,rc=rc)

    def test_only_disclose_to_matching_topic_and_never_execute(self):
        self.prepare()
        original=(self.frozen/"state.json").read_bytes()
        self.assertNotIn("manual_tools",self.cli("guide","--id","R2"))
        entry=self.publish()
        self.assertTrue(entry["review_required"])
        self.assertEqual(self.publish(),entry)
        with patch("subprocess.Popen",side_effect=AssertionError("unexpected execution")):
            self.assertEqual(self.cli("guide","--id","R2")["manual_tools"]["items"],[entry])
            self.assertEqual(self.cli("draft","--id","R2")["manual_tools"]["items"],[entry])
            self.assertNotIn("manual_tools",self.cli("guide","--id","R3"))
            self.assertNotIn("manual_tools",self.cli("status"))
            self.assertEqual(self.support("brief")["manual_tools"],[entry])
        self.assertFalse(self.marker.exists())
        self.assertEqual(original,(self.frozen/"state.json").read_bytes())
        self.support("withdraw",entry["file"],"stale",rc=1)
        self.support("withdraw",entry["file"],entry["version"])
        self.assertNotIn("manual_tools",self.cli("guide","--id","R2"))

    def test_wrong_case_unreviewed_unsupported_and_repeated_controls(self):
        self.prepare()
        for change in [dict(artifact="other"),dict(ids=["R1"]),dict(ids=["R9"]),dict(reviewed=1),
                       dict(file="../x.py"),dict(log="../samples/trace.log"),dict(tested_sha256="wrong"),
                       dict(cmd="run"),dict(checks=dict(normal=1,variant=1,counter=3)),
                       dict(checks=dict(normal=1,variant=2,counter=4))]:
            self.publish(rc=1,**change)
        self.log.write_text("matched\nmatched\ncounter\n")
        self.publish(rc=1)
        self.assertFalse(self.marker.exists())

    def test_drift_after_publication_and_stop(self):
        self.prepare()
        self.publish()
        self.log.write_text("different\nvariant\nnegative\n")
        data=self.cli("guide","--id","R2")
        self.assertNotIn("manual_tools",data)
        self.assertIn("manual_tool_warning",data)
        self.publish()
        self.tool.write_text("raise RuntimeError")
        self.assertNotIn("manual_tools",self.cli("guide","--id","R2"))
        self.log.write_text("ok\nchanged\nblocked\n")
        self.publish(tested_sha256=m.sha(self.tool))
        self.cli("handoff","--user")
        self.assertNotIn("manual_tools",self.cli("guide","--id","R2"))
        self.publish(rc=1,tested_sha256=m.sha(self.tool))

    def test_no_alias_paths_or_unsupported_payload_in_probe_or_grading(self):
        self.prepare()
        self.publish()
        twin=self.log.with_name("other.log")
        os.link(self.log,twin)
        self.assertNotIn("manual_tools",self.cli("guide","--id","R2"))
        twin.unlink()
        self.tool.rename(self.tool.with_suffix(".old"))
        self.tool.symlink_to(self.tool.with_suffix(".old"))
        self.publish(rc=1)
        self.put(R2=self.row(evidence={"../.mobile-support/job/tools/times.py":"控制"}),rc=1)
        self.assertFalse(self.marker.exists())

    def test_unrelated_yellow_no_interruption_and_red_always_visible(self):
        self.prepare()
        self.alert("R2","yellow")
        self.alert("R3","red")
        for row in [self.cli("guide","--id","R4"),self.put(R4=self.row())]:
            self.assertEqual([x["id"] for x in row["support"]["notes"]],["R3"])
            self.assertEqual(row["other_notes"]["count"],1)
        self.assertEqual([x["id"] for x in self.cli("draft","--id","R2")["support"]["notes"]],["R3","R2"])
        self.assertEqual(len(self.cli("status")["support"]["notes"]),2)


if __name__=="__main__":
    unittest.main()
