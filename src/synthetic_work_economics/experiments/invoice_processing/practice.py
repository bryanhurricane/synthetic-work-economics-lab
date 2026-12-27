"""Separate practice fixtures and authored reference answers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .contracts import InvoiceInput, ReferenceAnswer

PRACTICE_ROOT = Path(__file__).resolve().parents[4] / "practice" / "invoice_processing"
INVOICE_ROOT = PRACTICE_ROOT / "invoices"
REFERENCE_ROOT = PRACTICE_ROOT / "reference_answers"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def practice_case_ids() -> tuple[str, ...]:
    return tuple(sorted(path.stem for path in INVOICE_ROOT.glob("*.json")))


def load_practice_invoice(case_id: str) -> InvoiceInput:
    return InvoiceInput.from_dict(_load(INVOICE_ROOT / f"{case_id}.json"))


def load_practice_reference(case_id: str) -> ReferenceAnswer:
    return ReferenceAnswer.from_dict(_load(REFERENCE_ROOT / f"{case_id}.json"))


def load_practice_invoices() -> dict[str, InvoiceInput]:
    return {case_id: load_practice_invoice(case_id) for case_id in practice_case_ids()}


def load_practice_references() -> dict[str, ReferenceAnswer]:
    return {case_id: load_practice_reference(case_id) for case_id in practice_case_ids()}
