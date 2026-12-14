import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from generate_data import inject_defects, make_source, to_target  # noqa: E402
from validator import validate  # noqa: E402

MAPPING = json.loads((ROOT / "mapping" / "ap_invoices.json").read_text())


def run(src, tgt):
    checks, exc = validate(src.astype(str), tgt.astype("string"), MAPPING)
    return checks, exc


def test_clean_load_passes():
    src = make_source(500, random.Random(1))
    checks, exc = run(src, to_target(src))
    assert all(c.status == "PASS" for c in checks)
    assert exc.empty


def test_every_injected_defect_is_found():
    rng = random.Random(7)
    src = make_source(2000, rng)
    tgt, expected = inject_defects(to_target(src), rng)
    _, exc = run(src, tgt)
    counts = exc["check"].value_counts().to_dict()

    assert counts["missing_in_target"] == expected["missing_in_target"]
    assert counts["duplicate_key"] == expected["duplicate_keys"]
    assert counts["extra_in_target"] == expected["extra_in_target"]
    assert counts["null_required"] == expected["null_required"]
    assert counts["invalid_value"] == expected["invalid_fund"]
    mism = exc[exc["check"] == "value_mismatch"]["field"].value_counts()
    assert mism.get("invoice_status", 0) == expected["status_mismatch"]
    # an amount defect can land on a row that was also dropped, so allow <=
    assert 0 < mism.get("invoice_amount", 0) <= expected["amount_mismatch"]
