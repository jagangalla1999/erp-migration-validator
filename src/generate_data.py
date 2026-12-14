"""Generate a synthetic legacy-ERP extract and a migrated target load.

Everything here is made up. The shape loosely follows a finance migration
(legacy vendor invoices -> cloud ERP AP invoices), and a known set of
defects is injected into the target so the validator has something to find.
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

FUNDS = ["110000", "120000", "210000", "310000", "410000"]
ORGS = ["1001", "1002", "2001", "2002", "3001", "4001"]
ACCOUNTS = ["6100", "6200", "6300", "7100", "7200"]
STATUSES = {"P": "PAID", "O": "OPEN", "C": "CANCELLED"}


def make_source(n: int, rng: random.Random) -> pd.DataFrame:
    start = date(2025, 7, 1)
    rows = []
    for i in range(1, n + 1):
        rows.append(
            {
                "INVOICE_ID": f"I{i:07d}",
                "VENDOR_ID": f"V{rng.randint(1, 400):05d}",
                "INVOICE_DATE": (start + timedelta(days=rng.randint(0, 364))).strftime("%d-%b-%Y").upper(),
                "FUND_CODE": rng.choice(FUNDS),
                "ORGN_CODE": rng.choice(ORGS),
                "ACCT_CODE": rng.choice(ACCOUNTS),
                "AMOUNT": round(rng.uniform(25, 25000), 2),
                "STATUS_IND": rng.choice(list(STATUSES)),
            }
        )
    return pd.DataFrame(rows)


def to_target(src: pd.DataFrame) -> pd.DataFrame:
    """Apply the intended mapping (what a correct load should look like)."""
    tgt = pd.DataFrame(
        {
            "invoice_num": src["INVOICE_ID"],
            "supplier_number": src["VENDOR_ID"].str.replace("V", "S", regex=False),
            "invoice_date": pd.to_datetime(src["INVOICE_DATE"], format="%d-%b-%Y").dt.strftime("%Y-%m-%d"),
            "segment_fund": src["FUND_CODE"],
            "segment_org": src["ORGN_CODE"],
            "segment_account": src["ACCT_CODE"],
            "invoice_amount": src["AMOUNT"],
            "invoice_status": src["STATUS_IND"].map(STATUSES),
        }
    )
    return tgt


def inject_defects(tgt: pd.DataFrame, rng: random.Random) -> tuple[pd.DataFrame, dict]:
    tgt = tgt.copy()
    idx = list(tgt.index)
    rng.shuffle(idx)
    take = lambda k: [idx.pop() for _ in range(k)]  # noqa: E731

    dropped = take(7)
    amount = take(9)
    status = take(5)
    nulls = take(4)
    fund = take(6)

    for i in amount:
        tgt.loc[i, "invoice_amount"] = round(tgt.loc[i, "invoice_amount"] * rng.choice([0.1, 10, 1.01]), 2)
    for i in status:
        tgt.loc[i, "invoice_status"] = "UNKNOWN"
    for i in nulls:
        tgt.loc[i, "supplier_number"] = None
    for i in fund:
        tgt.loc[i, "segment_fund"] = "999999"

    dupes = tgt.loc[take(3)]
    extra = pd.DataFrame(
        [{**tgt.iloc[0].to_dict(), "invoice_num": f"X{k:07d}"} for k in range(2)]
    )
    tgt = pd.concat([tgt.drop(index=dropped), dupes, extra], ignore_index=True)

    expected = {
        "missing_in_target": 7,
        "duplicate_keys": 3,
        "extra_in_target": 2,
        "amount_mismatch": 9,
        "status_mismatch": 5,
        "null_required": 4,
        "invalid_fund": 6,
    }
    return tgt, expected


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data")
    a = ap.parse_args()

    rng = random.Random(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    src = make_source(a.rows, rng)
    tgt, expected = inject_defects(to_target(src), rng)
    src.to_csv(out / "legacy_ap_invoices.csv", index=False)
    tgt.to_csv(out / "cloud_ap_invoices.csv", index=False)
    (out / "injected_defects.json").write_text(json.dumps(expected, indent=2))
    print(f"source={len(src)} target={len(tgt)} injected={expected}")


if __name__ == "__main__":
    main()
