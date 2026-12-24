"""The baseline must work in the exact same isolated tree as a damaged rule."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import mutation_check as checks


class Control(TestCase):
    def test_existing_receipt_and_new_blind_audit_work_without_the_source_checkout(self):
        with TemporaryDirectory() as folder:
            work=Path(folder).resolve()
            checks.prepare(work)
            for name in ("test_mobile_review.Review.test_base",
                         "test_review_verification.IndependentBrief.test_neutral_brief_and_final_sweep_have_enough_context_without_leaking_a_grade"):
                self.assertTrue(checks.passes(work,name))

    def test_missing_module_cannot_be_claimed_as_detection_of_a_mutation(self):
        with TemporaryDirectory() as folder:
            work=Path(folder).resolve()
            checks.prepare(work)
            (work/"review_attention.py").unlink()
            with self.assertRaisesRegex(RuntimeError,"review_attention"):
                checks.passes(work,"test_mobile_review.Review.test_base")

    def test_a_broken_baseline_must_abort_without_claiming_any_detection(self):
        with patch.object(checks,"passes",return_value=False) as run:
            with self.assertRaisesRegex(RuntimeError,"基线"):
                checks.main()
            self.assertEqual(run.call_count,1)
