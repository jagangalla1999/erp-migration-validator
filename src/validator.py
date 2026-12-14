"""Source-to-target validation for ERP data migrations.

Driven by a JSON mapping spec, so the same engine checks any object
(invoices, suppliers, GL balances...) without new code.

Checks:
  1. Row counts and control totals
  2. Key completeness: missing in target, extra in target, duplicate keys
  3. Field-level comparison after applying the documented transform
  4. Required-field nulls and allowed-value (domain) checks

Output: an exceptions CSV (one row per failed check) and an HTML summary.
"""
from __future__ import annotations

import argparse
import html
import json
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd


# ---------- transforms ----------

def apply_transform(series: pd.Series, spec: str) -> pd.Series:
    kind, _, arg = spec.partition(":")
    if kind == "none":
        return series.astype("string")
    if kind == "number":
        return pd.to_numeric(series, errors="coerce")
    if kind == "replace":
        old, new = arg.split(":")
        return series.astype("string").str.replace(old, new, regex=False)
    if kind == "date":
        src_fmt, tgt_fmt = arg.split(":", 1)
        return pd.to_datetime(series, format=src_fmt, errors="coerce").dt.strftime(tgt_fmt).astype("string")
    if kind == "map":
        pairs = dict(p.split("=") for p in arg.split(","))
        return series.astype("string").map(pairs).astype("string")
    raise ValueError(f"Unknown transform: {spec}")


# ---------- results ----------

@dataclass
class Check:
    name: str
    failed: int
    total: int

    @property
    def status(self) -> str:
        return "PASS" if self.failed == 0 else "FAIL"


def validate(src: pd.DataFrame, tgt: pd.DataFrame, mapping: dict) -> tuple[list[Check], pd.DataFrame]:
    sk, tk = mapping["source_key"], mapping["target_key"]
    exceptions: list[dict] = []
    checks: list[Check] = []

    def log(check: str, key, field: str = "", expected="", actual=""):
        exceptions.append(
            {"check": check, "key": key, "field": field, "expected": expected, "actual": actual}
        )

    # 1. keys
    dup_mask = tgt[tk].duplicated(keep="first")
    for k in tgt.loc[dup_mask, tk]:
        log("duplicate_key", k)
    checks.append(Check("Duplicate keys in target", int(dup_mask.sum()), len(tgt)))

    tgt_u = tgt.loc[~dup_mask]
    src_keys, tgt_keys = set(src[sk]), set(tgt_u[tk])
    missing, extra = sorted(src_keys - tgt_keys), sorted(tgt_keys - src_keys)
    for k in missing:
        log("missing_in_target", k)
    for k in extra:
        log("extra_in_target", k)
    checks.append(Check("Source rows missing in target", len(missing), len(src)))
    checks.append(Check("Target rows with no source", len(extra), len(tgt_u)))

    # 2. field level, on matched keys only
    joined = src.merge(tgt_u, left_on=sk, right_on=tk, how="inner")
    for f in mapping["fields"]:
        exp = apply_transform(joined[f["source"]], f["transform"])
        act = joined[f["target"]]
        if f["transform"] == "number":
            act = pd.to_numeric(act, errors="coerce")
            bad = (exp - act).abs() > f.get("tolerance", 0)
        else:
            act = act.astype("string")
            bad = exp.fillna("<null>") != act.fillna("<null>")
        if f.get("required"):
            null_bad = act.isna()
            for k in joined.loc[null_bad, sk]:
                log("null_required", k, f["target"])
            checks.append(Check(f"Required: {f['target']} not null", int(null_bad.sum()), len(joined)))
            bad &= ~null_bad  # don't double count
        if "allowed" in f:
            dom_bad = act.notna() & ~act.isin(f["allowed"])
            for k, v in zip(joined.loc[dom_bad, sk], act[dom_bad]):
                log("invalid_value", k, f["target"], "one of allowed list", v)
            checks.append(Check(f"Allowed values: {f['target']}", int(dom_bad.sum()), len(joined)))
            bad &= ~dom_bad
        for k, e, a in zip(joined.loc[bad, sk], exp[bad], act[bad]):
            log("value_mismatch", k, f["target"], e, a)
        checks.append(Check(f"Value match: {f['source']} -> {f['target']}", int(bad.sum()), len(joined)))

    # 3. control totals
    for ct in mapping.get("control_totals", []):
        s_tot = round(pd.to_numeric(src[ct["source"]]).sum(), 2)
        t_tot = round(pd.to_numeric(tgt_u[ct["target"]], errors="coerce").sum(), 2)
        diff = round(t_tot - s_tot, 2)
        if abs(diff) > 0.01:
            log("control_total", "ALL", ct["target"], s_tot, t_tot)
        checks.append(Check(f"Control total {ct['source']} (diff {diff:,.2f})", int(abs(diff) > 0.01), 1))

    return checks, pd.DataFrame(exceptions, columns=["check", "key", "field", "expected", "actual"])


# ---------- report ----------

def html_report(checks: list[Check], exc: pd.DataFrame, meta: dict) -> str:
    rows = "".join(
        f"<tr class='{c.status.lower()}'><td>{html.escape(c.name)}</td><td>{c.failed:,}</td>"
        f"<td>{c.total:,}</td><td>{c.status}</td></tr>"
        for c in checks
    )
    sample = exc.head(25).to_html(index=False, border=0, classes="exc") if len(exc) else "<p>No exceptions.</p>"
    passed = sum(c.status == "PASS" for c in checks)
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Migration validation report</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;color:#1d2433}}table{{border-collapse:collapse;margin:1rem 0}}
td,th{{padding:.35rem .7rem;border-bottom:1px solid #e3e6ee;text-align:left}}tr.fail td:last-child{{color:#b42318;font-weight:600}}
tr.pass td:last-child{{color:#067647;font-weight:600}}.kpi{{display:inline-block;margin-right:2rem}}.kpi b{{font-size:1.6rem;display:block}}</style>
</head><body><h1>{html.escape(meta['name'])}</h1>
<div class='kpi'><b>{meta['source_rows']:,}</b>source rows</div><div class='kpi'><b>{meta['target_rows']:,}</b>target rows</div>
<div class='kpi'><b>{passed}/{len(checks)}</b>checks passed</div><div class='kpi'><b>{len(exc):,}</b>exceptions</div>
<div class='kpi'><b>{meta['seconds']:.2f}s</b>run time</div>
<h2>Checks</h2><table><tr><th>Check</th><th>Failed</th><th>Checked</th><th>Status</th></tr>{rows}</table>
<h2>Exception sample (first 25)</h2>{sample}</body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description="Validate a migrated table against its source")
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--out", default="reports")
    a = ap.parse_args()

    t0 = time.perf_counter()
    mapping = json.loads(Path(a.mapping).read_text())
    src = pd.read_csv(a.source, dtype=str)
    tgt = pd.read_csv(a.target, dtype=str)
    checks, exc = validate(src, tgt, mapping)
    secs = time.perf_counter() - t0

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    exc.to_csv(out / "exceptions.csv", index=False)
    meta = {"name": mapping["name"], "source_rows": len(src), "target_rows": len(tgt), "seconds": secs}
    (out / "validation_report.html").write_text(html_report(checks, exc, meta))

    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"{c.name:<{width}}  {c.status}  {c.failed:>5} / {c.total}")
    print(f"\n{len(exc)} exceptions written to {out / 'exceptions.csv'}")


if __name__ == "__main__":
    main()
