import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import eval_experience as exp


class Experience(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "experience"

    def test_resume_and_pause(self):
        exp.record(self.root, "开工", "完成")
        for name in (exp.EXPERIENCE, exp.IMPROVEMENTS):
            exp.append(self.folder/name, "\n人工复盘内容\n")
        exp.record(self.root, "暂停", "完成")
        exp.record(self.root, "开工", "完成")
        exp.record(self.root, "收尾", "完成")
        for name in (exp.EXPERIENCE, exp.IMPROVEMENTS):
            text = (self.folder/name).read_text()
            self.assertEqual(text.count("人工复盘内容"), 1)
            self.assertIn("暂停", text)
            self.assertIn("收尾", text)

    def test_interrupt(self):
        def stop():
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            exp.track(self.root, "smoke", stop)
        self.assertIn("smoke · 中断", (self.folder/exp.EXPERIENCE).read_text())

    def test_retry_snapshot(self):
        path = self.root / "preflight/attempts.jsonl"
        path.parent.mkdir()
        rows = []
        for ok in (False, True, True):
            rows += [dict(event="start", key="a"), dict(event="end", key="a", seconds=2, ok=ok)]
        path.write_text("".join(json.dumps(r)+"\n" for r in rows))
        self.assertIn("失败 1 次，重试 1 次", exp.snapshot(self.root))
        self.assertIn("6.0 秒", exp.snapshot(self.root))
        path.write_text("{")
        self.assertIn("未统计", exp.snapshot(self.root))

    def test_nonblocking(self):
        self.folder.write_text("keep")
        with contextlib.redirect_stderr(io.StringIO()) as out:
            for rc in [0, 1, 2, 42]:
                self.assertEqual(exp.track(self.root, "test", lambda: rc), rc)
        self.assertIn("采集失败", out.getvalue())
        self.assertEqual(self.folder.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
