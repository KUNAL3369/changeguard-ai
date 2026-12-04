"""Deterministically generate synthetic v1/v2/v3 replay recordings for the M5 demo (T34)."""

import hashlib
import json
import re
from pathlib import Path

from app.adapters.pdf import PypdfTextExtractor

SAMPLE_DIR = Path(__file__).resolve().parent
RECORDINGS_DIR = SAMPLE_DIR / "recordings"
GROUND_TRUTH = SAMPLE_DIR / "ground_truth.json"


def _find_quote(pages_text: list[str], value: str) -> tuple[int, str | None]:
    for idx, text in enumerate(pages_text, start=1):
        for line in text.splitlines():
            if value in line:
                return idx, line.strip()[:120]
    return 1, None


def _build_base_fields(case: dict, pages_text: list[str]) -> dict[str, dict[str, object]]:
    expected = case["expected"]
    is_layout_e = case["layout"] == "E"
    fields: dict[str, dict[str, object]] = {}
    for field_name, val in expected.items():
        if val is None:
            fields[field_name] = {"value": None, "page": None, "quote": None}
            continue
        page, quote = _find_quote(pages_text, val)
        if is_layout_e and field_name == "total_amount":
            page = 2
            if quote is None:
                quote = "Page 2"
        fields[field_name] = {"value": val, "page": page, "quote": quote}
    return fields


def _find_distractor_amount(pages_text: list[str], expected_total: str) -> str:
    for text in pages_text:
        for match in re.finditer(r"Amount due\s+([0-9,]+\.[0-9]{2})", text):
            candidate = match.group(1).replace(",", "")
            if candidate != expected_total:
                return candidate
    return "9999.99"


def generate() -> None:
    manifest = json.loads(GROUND_TRUTH.read_text(encoding="utf-8"))
    extractor = PypdfTextExtractor()

    v1_outputs: dict[str, str] = {}
    v2_outputs: dict[str, str] = {}
    v3_outputs: dict[str, str] = {}

    for case in manifest["cases"]:
        name = case["name"]
        pdf_bytes = (SAMPLE_DIR / case["file"]).read_bytes()
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        extracted = extractor.extract_pages(pdf_bytes)
        pages_text = [p.text for p in extracted.pages]

        base = _build_base_fields(case, pages_text)

        # v1: baseline — all critical pass, 3 intentional non-critical (high) failures
        v1_fields = {k: dict(v) for k, v in base.items()}
        if name == "inv-003":
            v1_fields["vendor_name"] = {"value": "Wrong Vendor Co.", "page": 1, "quote": None}
        elif name == "inv-007":
            v1_fields["vendor_name"] = {"value": "Placeholder Vendor", "page": 1, "quote": None}
        elif name == "inv-012":
            v1_fields["invoice_date"] = {"value": "not-a-date", "page": 1, "quote": None}

        # v2: broken candidate — improves inv-003 & inv-007 vendor_name, regresses inv-004 & inv-014 total_amount
        v2_fields = {k: dict(v) for k, v in v1_fields.items()}
        if name in ("inv-003", "inv-007"):
            v2_fields["vendor_name"] = dict(base["vendor_name"])
        if name in ("inv-004", "inv-014"):
            distractor = _find_distractor_amount(pages_text, str(case["expected"]["total_amount"]))
            v2_fields["total_amount"] = {
                "value": distractor,
                "page": 1,
                "quote": f"Amount due {distractor}",
            }

        # v3: improved candidate — fixes inv-003 vendor_name & inv-012 invoice_date, no critical regressions
        v3_fields = {k: dict(v) for k, v in v1_fields.items()}
        if name == "inv-003":
            v3_fields["vendor_name"] = dict(base["vendor_name"])
        elif name == "inv-012":
            v3_fields["invoice_date"] = dict(base["invoice_date"])

        v1_outputs[sha] = json.dumps({"fields": v1_fields}, separators=(",", ":"), sort_keys=True)
        v2_outputs[sha] = json.dumps({"fields": v2_fields}, separators=(",", ":"), sort_keys=True)
        v3_outputs[sha] = json.dumps({"fields": v3_fields}, separators=(",", ":"), sort_keys=True)

    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        (
            "v1.json",
            {
                "description": "Synthetic engineered baseline recording (v1): all critical fields pass; 3 intentional non-critical failures (inv-003, inv-007 vendor_name; inv-012 invoice_date).",
                "hand_authored": True,
                "synthetic_engineered_demo": True,
                "injected_fault": True,
                "changed_cases": {"inv-003": ["vendor_name"], "inv-007": ["vendor_name"], "inv-012": ["invoice_date"]},
            },
            v1_outputs,
        ),
        (
            "v2.json",
            {
                "description": "Synthetic engineered broken candidate (v2): improves inv-003 & inv-007 vendor_name, but introduces critical total_amount regressions on inv-004 & inv-014 (amount-due distractor).",
                "hand_authored": True,
                "synthetic_engineered_demo": True,
                "injected_fault": True,
                "changed_cases": {"inv-003": ["vendor_name"], "inv-007": ["vendor_name"], "inv-004": ["total_amount"], "inv-014": ["total_amount"]},
            },
            v2_outputs,
        ),
        (
            "v3.json",
            {
                "description": "Synthetic engineered improved candidate (v3): fixes inv-003 vendor_name & inv-012 invoice_date from v1 with zero new regressions.",
                "hand_authored": True,
                "synthetic_engineered_demo": True,
                "injected_fault": True,
                "changed_cases": {"inv-003": ["vendor_name"], "inv-012": ["invoice_date"]},
            },
            v3_outputs,
        ),
    ]
    for filename, meta, outputs in specs:
        payload = {"meta": meta, "outputs": dict(sorted(outputs.items()))}
        (RECORDINGS_DIR / filename).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    generate()
