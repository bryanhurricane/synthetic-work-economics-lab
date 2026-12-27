"""Unit tests for explicit outcome accounting and denominator rules."""

import sys
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.economics.outcomes import (
    cost_per_accepted_outcome,
    summarize_outcomes,
)
from synthetic_work_economics.models import OutcomeRecord, ValidationError


class OutcomeAccountingTests(unittest.TestCase):
    def test_all_outcome_stages_remain_distinguishable(self) -> None:
        record = OutcomeRecord(
            generated=100,
            submitted=98,
            reviewed=95,
            accepted=80,
            rejected=15,
            corrected=10,
            reworked=5,
            accepted_established=True,
        )
        summary = summarize_outcomes(record)
        self.assertEqual(summary["generated"], 100)
        self.assertEqual(summary["submitted"], 98)
        self.assertEqual(summary["reviewed"], 95)
        self.assertEqual(summary["accepted"], 80)
        self.assertEqual(summary["rejected"], 15)
        self.assertEqual(summary["corrected"], 10)
        self.assertEqual(summary["reworked"], 5)

    def test_denominator_uses_accepted_never_generated(self) -> None:
        record = OutcomeRecord(
            generated=100,
            submitted=100,
            reviewed=100,
            accepted=50,
            rejected=50,
            accepted_established=True,
        )
        cpa, reason = cost_per_accepted_outcome(Decimal("200"), record)
        self.assertIsNone(reason)
        self.assertEqual(cpa, Decimal("4"))

    def test_zero_accepted_outcomes_is_undefined(self) -> None:
        record = OutcomeRecord(generated=100, submitted=100, reviewed=100, accepted=0, rejected=100)
        cpa, reason = cost_per_accepted_outcome(Decimal("200"), record)
        self.assertIsNone(cpa)
        self.assertIn("zero accepted", reason)

    def test_unestablished_accepted_outcomes_refuses_denominator(self) -> None:
        record = OutcomeRecord(generated=100, accepted=0, accepted_established=False)
        cpa, reason = cost_per_accepted_outcome(Decimal("200"), record)
        self.assertIsNone(cpa)
        self.assertIn("not established", reason)

        with self.assertRaises(ValidationError):
            OutcomeRecord(generated=100, accepted=100, accepted_established=False)


if __name__ == "__main__":
    unittest.main()
