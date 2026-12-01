#!/usr/bin/env python3
"""Read-only quality audit of the TWO original CMS CSV files, before Python cleaning.

Save as C:\\ITCS544_CMS\\scripts\\09_raw_preclean_audit.py
Run from C:\\ITCS544_CMS:
    python .\\scripts\\09_raw_preclean_audit.py

No SQL connection required; input CSV files are not modified. Standard library only.
The scan may take time because the General Payments file has >16 million records.
"""
from __future__ import annotations
import argparse
import csv
import json
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

try:
    csv.field_size_limit(100_000_000)
except (OverflowError, ValueError):
    pass

PAYMENT_FIELDS = [
    "Record_ID", "Covered_Recipient_Profile_ID", "Covered_Recipient_NPI",
    "Total_Amount_of_Payment_USDollars", "Date_of_Payment",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name",
    "Nature_of_Payment_or_Transfer_of_Value", "Form_of_Payment_or_Transfer_of_Value",
]
PROFILE_FIELDS = [
    "Covered_Recipient_Profile_ID", "Covered_Recipient_NPI",
    "Covered_Recipient_Profile_First_Name", "Covered_Recipient_Profile_Last_Name",
]
PRODUCT_PATTERNS = [
    "Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{}",
    "Product_Category_or_Therapeutic_Area_{}",
    "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{}",
    "Associated_Drug_or_Biological_NDC_{}",
    "Associated_Device_or_Medical_Supply_PDI_{}",
]

def find_one(folder: Path, pattern: str) -> Path:
    matches = sorted(folder.glob(pattern))
    if len(matches) != 1:
        raise FileNotFoundError(f"Expected exactly one {pattern} in {folder}; found {len(matches)}")
    return matches[0]


def source_reader(path: Path, required: list[str]):
    f = path.open("r", encoding="utf-8-sig", newline="")
    try:
        reader = csv.reader(f)
        header = next(reader)
        missing = sorted(set(required) - set(header))
        if missing:
            raise ValueError(f"Missing expected columns in {path.name}: {missing}")
        yield reader, {name: i for i, name in enumerate(header)}, len(header)
    finally:
        f.close()


def valid_date(value: str) -> bool:
    if not value:
        return False
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            datetime.strptime(value, fmt)
            return True
        except ValueError:
            continue
    return False


def audit_payments(path: Path, limit: int) -> dict:
    needed = PAYMENT_FIELDS + [pat.format(n) for n in range(1, 6) for pat in PRODUCT_PATTERNS]
    stats = Counter()
    amount_total = Decimal("0")
    gen = source_reader(path, needed)
    reader, idx, width = next(gen)
    try:
        for row in reader:
            stats["payment_rows"] += 1
            if len(row) != width:
                stats["bad_csv_width_rows"] += 1
                continue
            val = lambda name: row[idx[name]]
            if not val("Record_ID").strip():
                stats["blank_record_id"] += 1
            if not val("Covered_Recipient_NPI").strip():
                stats["blank_npi"] += 1
            if not val("Covered_Recipient_Profile_ID").strip():
                stats["blank_profile_id"] += 1
            amount = val("Total_Amount_of_Payment_USDollars").strip()
            try:
                money = Decimal(amount.replace(",", ""))
                if not money.is_finite():
                    raise InvalidOperation("nonfinite")
                amount_total += money
            except (InvalidOperation, ValueError):
                stats["invalid_amounts"] += 1
            if not valid_date(val("Date_of_Payment").strip()):
                stats["invalid_dates"] += 1
            # Measure Python-cleanable issues in representative fields.
            # The actual ETL trims ALL selected fields (not just this sample of fields).
            for name in PAYMENT_FIELDS:
                raw = val(name)
                if raw != raw.strip():
                    stats["fields_needing_outer_trim"] += 1
                if raw and not raw.strip():
                    stats["whitespace_only_fields"] += 1
            # Product count mirrors 07_full_etl.py: one link per nonempty 1..5 slot.
            for n in range(1, 6):
                if any(val(pat.format(n)).strip() for pat in PRODUCT_PATTERNS):
                    stats["product_links"] += 1
            if stats["payment_rows"] % 1_000_000 == 0:
                print(f"General Payments: {stats['payment_rows']:,} rows read", flush=True)
            if limit and stats["payment_rows"] >= limit:
                break
    finally:
        gen.close()
    result = dict(stats)
    result["amount_total_usd"] = str(amount_total)
    result["note"] = (
        "Missing means blank or whitespace-only. Does not measure duplicate original Record_IDs; "
        "the staging SQL check covers duplicates after Python."
    )
    return result


def audit_profiles(path: Path, limit: int) -> dict:
    stats = Counter()
    gen = source_reader(path, PROFILE_FIELDS)
    reader, idx, width = next(gen)
    try:
        for row in reader:
            stats["profile_rows"] += 1
            if len(row) != width:
                stats["bad_csv_width_rows"] += 1
                continue
            v = lambda name: row[idx[name]]
            if not v("Covered_Recipient_Profile_ID").strip():
                stats["blank_profile_id"] += 1
            if not v("Covered_Recipient_NPI").strip():
                stats["blank_npi"] += 1
            for name in PROFILE_FIELDS:
                raw = v(name)
                if raw != raw.strip():
                    stats["fields_needing_outer_trim"] += 1
                if raw and not raw.strip():
                    stats["whitespace_only_fields"] += 1
            if limit and stats["profile_rows"] >= limit:
                break
    finally:
        gen.close()
    return dict(stats)


def main():
    ap = argparse.ArgumentParser(description="Audit original CMS files before Python cleaning")
    ap.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--limit", type=int, default=0, help="Preview only; NOT reportable full counts")
    args = ap.parse_args()
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    root = args.project_root.resolve()
    pay = find_one(root / "raw" / "general_payments", "OP_DTL_GNRL_PGYR2025*.csv")
    prof = find_one(root / "raw" / "recipient_profile", "OP_CVRD_RCPNT_PRFL*.csv")
    print("Reading original files without modifying them:")
    print("  ", pay)
    print("  ", prof)
    result = {
        "source": "Original CMS CSV (pre-Python cleaning)",
        "mode": "SAMPLE" if args.limit else "FULL",
        "general_payments": audit_payments(pay, args.limit),
        "recipient_profile": audit_profiles(prof, args.limit),
    }
    out_dir = root / "reports"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / ("raw_preclean_sample.json" if args.limit else "raw_preclean_full.json")
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"\nReport saved to: {out}")
    print("No CSV files or SQL Server tables were modified.")

if __name__ == "__main__":
    main()
