# ERP Migration Validator

**Config-driven source-to-target validation for ERP data migrations.** You point it at a legacy extract, the migrated load, and a JSON mapping spec. It tells you exactly which records didn't make it across correctly, and why.

![Validation report](reports/report_screenshot.png)

## Why I built this

In my current role I validate a finance-side ERP migration (legacy Banner data moving to Oracle Cloud ERP). Each conversion cycle meant reconciling **42 tables and about 3.2 million records**. Done by hand, that took most of a day. Scripted checks in Python and Oracle SQL got a cycle down from **about 6 hours to about 20 minutes**, and caught **118 mapping errors before cutover**.

This repo is a clean-room, open version of that approach. It runs on **synthetic data only**: no employer code, schemas or records.

## What it checks

| Layer | Check | Catches |
|---|---|---|
| Keys | Missing in target, extra in target, duplicate keys | Dropped rows, double loads, orphan test rows |
| Fields | Value match **after** applying the documented transform | Wrong mappings, bad date/number conversions, broken code maps |
| Rules | Required-field nulls, allowed-value domains | Missing suppliers, invalid chart-of-accounts segments |
| Totals | Control totals (source vs target sums) | Amount drift that row checks alone can miss |

Every failure is written to `reports/exceptions.csv` (check, key, field, expected, actual), so the business team can work the list directly. An HTML summary goes to `reports/validation_report.html`.

## Mapping spec

The engine knows nothing about invoices. Everything comes from [`mapping/ap_invoices.json`](mapping/ap_invoices.json):

```json
{"source": "STATUS_IND", "target": "invoice_status",
 "transform": "map:P=PAID,O=OPEN,C=CANCELLED", "required": true}
```

Supported transforms: `none`, `number` (with tolerance), `replace:old:new`, `date:src_fmt:tgt_fmt`, `map:a=b,...`. A new object (suppliers, GL balances, grants) is a new JSON file, not new code.

## Run it

```bash
pip install pandas pytest
python src/generate_data.py --rows 50000      # synthetic legacy + migrated data, with known defects injected
python src/validator.py --source data/legacy_ap_invoices.csv \
                        --target data/cloud_ap_invoices.csv \
                        --mapping mapping/ap_invoices.json
pytest -q                                      # proves every injected defect is found and a clean load passes
```

On 50,000 rows it finds all 37 injected defects in about 0.3 seconds.

## Design notes

- **Transform first, compare second.** Comparing raw source to raw target creates thousands of false mismatches (date formats, code values). The spec's transform encodes what "correct" means.
- **No double counting.** A null or out-of-domain value is reported once, under its rule, not again as a value mismatch.
- **Duplicates are resolved before field checks.** This keeps the field-level counts honest.
- **Tests use injected defects with known counts.** The validator is itself validated.

**Stack:** Python · pandas · pytest · HTML reporting
