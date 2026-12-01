"""Load synthetic CMS CSVs and check the isolated development ETL."""
import argparse
import csv
import json
import subprocess
import sys
from importlib import import_module
from datetime import date
from pathlib import Path

etl = import_module("07_full_etl")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = "ITCS544_CMS_TEST"


def write_csv(path, mappings, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow([source for _, source, _ in mappings])
        writer.writerows([row.get(field, "") for field, _, _ in mappings] for row in rows)


def make_sources(root):
    payments = []
    profiles = []
    for number in range(1, 25):
        profile = f"FIX-{number}"
        profiles.append(dict(ProfileID=profile, ProfileType="Physician", PrimarySpecialty="Neurology"))
        payments.append(dict(
            SourceRecordID=f"P-{number}", ProfileID=profile, CompanyID="FIX-COMPANY",
            RecipientState="CA" if number % 2 else "NY", AmountRaw=str(number * 10),
            PaymentDateRaw="2025-01-20", ProgramYearRaw="2025", PaymentsIncludedRaw="1",
            NatureName="Food and Beverage" if number % 2 else "Consulting Fee",
            ProductCategory1="Fixture category",
        ))
    payments.extend([
        dict(payments[0], SourceRecordID="P-OLD", PaymentDateRaw="2025-01-10", AmountRaw="-5"),
        dict(payments[1], SourceRecordID="P-HIGH", AmountRaw="100000"),
        dict(payments[2], SourceRecordID="P-ZERO", ProfileID="", AmountRaw="0"),
        dict(payments[0]),
    ])
    product_columns = [
        (f"{field}{position}", source.format(position), size)
        for position in range(1, 6) for field, source, size in etl.step05.PRODUCT_COLS
    ]
    write_csv(root / "raw/general_payments/OP_DTL_GNRL_PGYR2025_FIXTURE.csv",
              etl.step05.PAYMENT_COLS + product_columns, payments)
    write_csv(root / "raw/recipient_profile/OP_CVRD_RCPNT_PRFL_SPLMTL_FIXTURE.csv",
              etl.step05.PROFILE_COLS, profiles)


def write_snapshot(path, specialty, profile="FIX-1"):
    record = dict(
        RecipientBK=f"PROFILE:{profile}", RecipientType="Physician", ProfileID=profile,
        RecipientNPI=None, FirstName=None, LastName=None, DisplayName=None,
        PrimarySpecialty=specialty, Taxonomy1=None, ProfileSourceMatched=True,
    )
    path.write_text(json.dumps([record]), encoding="utf-8")


def verify_load(cur):
    rows = cur.execute("""
        SELECT FP.Record_ID, FP.RecipientKey, DR.PrimarySpecialty, DR.IsCurrent
        FROM dw.FactPayment AS FP
        INNER JOIN dw.DimRecipient AS DR ON DR.RecipientKey = FP.RecipientKey
        WHERE FP.Record_ID IN ('P-OLD', 'P-1')
        ORDER BY FP.Record_ID
    """).fetchall()
    assert len(rows) == 2 and rows[0][1] != rows[1][1]
    assert tuple(rows[0])[2:] == ("Cardiology", True)
    assert tuple(rows[1])[2:] == ("Neurology", False)
    assert etl.scalar(cur, """
        SELECT COUNT_BIG(*) FROM dw.DimRecipient
        WHERE RecipientBK = 'PROFILE:FIX-1' AND IsCurrent = 0
          AND EffectiveFromUtc = '20250101' AND EffectiveToUtc = '20250120'
    """) == 1
    assert etl.scalar(cur, """
        SELECT COUNT_BIG(*) FROM dw.DimRecipient WHERE RecipientBK = 'PROFILE:FIX-1'
    """) == 2
    assert etl.counts(cur) == dict(stg_pay=28, stg_profile=24, stg_product=28, dw_fact=27, dw_bridge=27)
    total = etl.scalar(cur, "SELECT SUM(PaymentAmountUSD) FROM dw.FactPayment")
    assert total == 102995
    metrics = {
        name: (before, after) for name, before, after in cur.execute("""
            SELECT MetricName, BeforeCount, AfterCount FROM audit.QualityMetric
            WHERE MetricName IN ('missing_recipient_type', 'missing_recipient_specialty',
                'blank_profile_id', 'blank_npi', 'identical_duplicate', 'negative_payment_retained',
                'zero_payment_retained', 'high_payment_retained')
        """)
    }
    assert metrics == {
        "missing_recipient_type": (27, 1), "missing_recipient_specialty": (27, 1),
        "blank_profile_id": (1, 1), "blank_npi": (27, 27),
        "identical_duplicate": (1, 0), "negative_payment_retained": (1, 1),
        "zero_payment_retained": (1, 1), "high_payment_retained": (1, 1),
    }
    raw, excluded = cur.execute("""
        SELECT SUM(CONVERT(DECIMAL(20,2), GP.AmountRaw)),
               SUM(CASE WHEN GP.DuplicateOf IS NOT NULL THEN CONVERT(DECIMAL(20,2), GP.AmountRaw) ELSE 0 END)
        FROM stg.GeneralPayment AS GP
    """).fetchone()
    assert raw == 103005 and excluded == 10 and raw - excluded == total
    assert etl.scalar(cur, "SELECT COUNT_BIG(*) FROM dw.DimRecipient WHERE RecipientNPI IS NOT NULL") == 0
    assert etl.scalar(cur, """
        SELECT COUNT_BIG(*) FROM dw.DimRecipient
        WHERE RecipientBK = 'PROFILE:FIX-2' AND RecipientType = 'Physician' AND PrimarySpecialty = 'Neurology'
    """) == 1
    return {"raw_payments": 28, "canonical_payments": 27, "product_associations": 27,
            "recipient_history": {"versions": 2, "late_arriving_payment_uses_historical_key": True},
            "raw_usd": str(raw), "excluded_duplicate_usd": str(excluded),
            "payment_usd": str(total), "quality_counts_before_after": metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    make_sources(output)
    payments = next((output / "raw/general_payments").glob("*.csv"))
    profiles = next((output / "raw/recipient_profile").glob("*.csv"))
    with etl.connect(DATABASE) as conn:
        cur = conn.cursor()
        run = cur.execute("""
            SELECT TOP (1) Notes FROM audit.EtlRun WHERE RunMode = 'FULL_STAGE' ORDER BY EtlRunID DESC
        """).fetchone()
        if (run and run[0] != etl.signature(payments, profiles)) or (not run and any(etl.counts(cur).values())):
            raise RuntimeError("The test database contains a different load.")
    old = output / "old.json"
    new = output / "new.json"
    write_snapshot(old, "Neurology")
    write_snapshot(new, "Cardiology")
    command = [sys.executable, "-B", str(ROOT / "scripts/07_full_etl.py"), "--database", DATABASE]
    seed = command + ["--snapshot-only", "--recipient-snapshot", str(old), "--snapshot-effective", "2025-01-01"]
    load = command + ["--root", str(output), "--fixture", "--recipient-snapshot", str(new),
                      "--snapshot-effective", "2025-01-20"]
    for step in (seed, load, seed, load):
        subprocess.run(step, check=True)
    with etl.connect(DATABASE) as conn:
        results = verify_load(conn.cursor())
        backdated = output / "backdated.json"
        write_snapshot(backdated, "Cardiology", profile="FIX-2")
        try:
            etl.apply_recipient_snapshot(conn, backdated, date(2025, 1, 19))
        except etl.pyodbc.Error as exc:
            conn.rollback()
            if "(51076)" not in str(exc):
                raise
        else:
            raise AssertionError("A backdated snapshot could change the meaning of an existing fact key.")
        results["recipient_history"]["backdated_change_blocked"] = True
    (output / "load_validation.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print("PASS: CSV staging, deduplication, imputation, unusual payments, historical keys, totals and replay")


if __name__ == "__main__":
    main()
