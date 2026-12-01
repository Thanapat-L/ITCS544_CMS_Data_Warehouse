"""ITCS544 CMS: small, guarded, REAL-CSV staging ETL test.

WHY: prove Python can extract both CMS sources, match recipient profiles, and
     insert into the 3 existing stg tables, before attempting 16M payments.
INPUT: raw/general_payments/OP_DTL_GNRL_PGYR2025_*.csv
       raw/recipient_profile/OP_CVRD_RCPNT_PRFL_SPLMTL_*.csv
DATABASE: localhost / ITCS544_CMS_DW via Windows Authentication.
WRITES: stg.GeneralPayment, stg.RecipientProfile, stg.PaymentProduct;
        audit.EtlRun and audit.QualityMetric;
        reports/staging_demo_result.json AFTER successful DB commit.
DOES NOT: alter original CSVs, dimensions, fact, or mining tables.
SAFETY: refuses to insert if any staging table is already populated;
        SQL inserts are one transaction and rolled back on error.
NOTE: 1,000 INITIAL payment rows are a convenient demonstration sample,
      NOT a representative random sample or a full data-quality audit.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    import pyodbc
except ImportError:
    print("[ERROR] Missing pyodbc. Run: python -m pip install pyodbc")
    raise SystemExit(1)

SERVER = "localhost"
DATABASE = "ITCS544_CMS_DW"
DRIVER = "ODBC Driver 18 for SQL Server"

# Each target column is paired with an EXACT CMS source CSV header and SQL
# NVARCHAR/VARCHAR length. Strings that exceed the target length cause a clear
# error, rather than silently truncating source values.
PAYMENT_COLS = [
    ("SourceRecordID", "Record_ID", 40),
    ("ProfileID", "Covered_Recipient_Profile_ID", 30),
    ("RecipientNPI", "Covered_Recipient_NPI", 10),
    ("RecipientType", "Covered_Recipient_Type", 120),
    ("TeachingHospitalID", "Teaching_Hospital_ID", 40),
    ("TeachingHospitalName", "Teaching_Hospital_Name", 400),
    ("RecipientFirstName", "Covered_Recipient_First_Name", 160),
    ("RecipientLastName", "Covered_Recipient_Last_Name", 160),
    ("RecipientSpecialty", "Covered_Recipient_Specialty_1", 500),
    ("RecipientCity", "Recipient_City", 200),
    ("RecipientState", "Recipient_State", 120),
    ("RecipientCountry", "Recipient_Country", 150),
    ("CompanyID", "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID", 40),
    ("CompanyName", "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name", 500),
    ("CompanyState", "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State", 120),
    ("CompanyCountry", "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country", 150),
    ("AmountRaw", "Total_Amount_of_Payment_USDollars", 70),
    ("PaymentDateRaw", "Date_of_Payment", 70),
    ("PaymentsIncludedRaw", "Number_of_Payments_Included_in_Total_Amount", 30),
    ("NatureName", "Nature_of_Payment_or_Transfer_of_Value", 350),
    ("FormName", "Form_of_Payment_or_Transfer_of_Value", 350),
    ("ProgramYearRaw", "Program_Year", 15),
    ("DisputeStatus", "Dispute_Status_for_Publication", 100),
    ("ChangeType", "Change_Type", 100),
]
PROFILE_COLS = [
    ("ProfileID", "Covered_Recipient_Profile_ID", 30),
    ("RecipientNPI", "Covered_Recipient_NPI", 10),
    ("ProfileType", "Covered_Recipient_Profile_Type", 120),
    ("FirstName", "Covered_Recipient_Profile_First_Name", 160),
    ("LastName", "Covered_Recipient_Profile_Last_Name", 160),
    ("PrimarySpecialty", "Covered_Recipient_Profile_Primary_Specialty", 500),
    ("Taxonomy1", "Covered_Recipient_Profile_OPS_Taxonomy_1", 100),
    ("City", "Covered_Recipient_Profile_City", 200),
    ("StateCode", "Covered_Recipient_Profile_State", 120),
    ("CountryName", "Covered_Recipient_Profile_Country_Name", 150),
]
PRODUCT_COLS = [
    ("ProductType", "Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{}", 160),
    ("ProductCategory", "Product_Category_or_Therapeutic_Area_{}", 500),
    ("ProductName", "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{}", 600),
    ("ProductNDC", "Associated_Drug_or_Biological_NDC_{}", 180),
    ("ProductPDI", "Associated_Device_or_Medical_Supply_PDI_{}", 180),
]


def nonblank(value: str | None, col: str, max_len: int) -> str | None:
    if value is None or value.strip() == "":
        return None
    # Minimal staging normalization: trim outer whitespace, retain source text.
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValueError(
            f"Column {col!r}: {len(cleaned)} characters exceed SQL limit "
            f"{max_len}. Nothing has been committed."
        )
    return cleaned


def input_file(folder: Path, pattern: str) -> Path:
    if not folder.is_dir():
        raise FileNotFoundError(f"Source folder missing: {folder}")
    paths = sorted(folder.glob(pattern))
    if len(paths) != 1:
        raise FileNotFoundError(
            f"Expected exactly 1 file matching {folder / pattern}; found {len(paths)}. "
            "Keep old copies out of the raw source folder."
        )
    return paths[0]


def check_headers(reader: csv.DictReader, required: set[str], path: Path) -> None:
    actual = set(reader.fieldnames or ())
    missing = sorted(required - actual)
    if missing:
        raise ValueError(f"Missing expected columns in {path.name}: {missing}")


def get_demo_payments(path: Path, limit: int):
    results = []
    products = []
    keys = set()
    duplicates = 0
    blank_profile_ids = 0
    missing_amounts = 0
    print(f"[READ] General Payments: first {limit:,} transactions from {path.name}")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rdr = csv.DictReader(f)
        needed = {src for _dst, src, _max in PAYMENT_COLS}
        needed.update(pat.format(pos) for pos in range(1, 6) for _, pat, _ in PRODUCT_COLS)
        check_headers(rdr, needed, path)
        for row in rdr:
            if len(results) >= limit:
                break
            values = tuple(nonblank(row.get(src), src, m) for _dst, src, m in PAYMENT_COLS)
            record_id = values[0]
            profile_id = values[1]
            if not record_id:
                raise ValueError("Encountered a blank Record_ID in the demo sample; refusing to load.")
            if record_id in keys:
                duplicates += 1
                raise ValueError(
                    f"Duplicate Record_ID {record_id!r} in demo sample. "
                    "Stop and investigate rather than silently dropping rows."
                )
            keys.add(record_id)
            if profile_id is None:
                blank_profile_ids += 1
            if values[16] is None:  # AmountRaw
                missing_amounts += 1
            results.append(values)
            for pos in range(1, 6):
                fields = [nonblank(row.get(pat.format(pos)), pat.format(pos), m)
                          for _dst, pat, m in PRODUCT_COLS]
                if any(v is not None for v in fields):
                    products.append((record_id, pos, *fields))
    if not results:
        raise ValueError(f"No payments available in {path}.")
    return results, products, blank_profile_ids, missing_amounts, duplicates


def get_linked_profiles(path: Path, sample_profile_ids: set[str]):
    found = {}
    scanned = 0
    print(f"[SCAN] Recipient Profile: finding {len(sample_profile_ids):,} sample IDs in {path.name}")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rdr = csv.DictReader(f)
        check_headers(rdr, {src for _, src, _ in PROFILE_COLS}, path)
        for row in rdr:
            scanned += 1
            profile_id = (row.get("Covered_Recipient_Profile_ID") or "").strip()
            if profile_id not in sample_profile_ids:
                continue
            if profile_id in found:
                raise ValueError(
                    f"Duplicate matched Profile ID {profile_id!r} in profile source. "
                    "Cannot safely make a one-to-one lookup."
                )
            found[profile_id] = tuple(nonblank(row.get(src), src, m)
                                      for _, src, m in PROFILE_COLS)
    return list(found.values()), scanned


def connection_string():
    return (
        f"DRIVER={{{DRIVER}}};SERVER={SERVER};DATABASE={DATABASE};"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
        "Connection Timeout=10;"
    )


def insert_rows(cur, table: str, cols: list[str], records: list[tuple], run_id: int):
    if not records:
        return
    names = ", ".join(f"[{c}]" for c in cols + ["EtlRunID"])
    sql = f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' for _ in cols + ['EtlRunID'])})"
    for i in range(0, len(records), 200):
        batch = records[i:i + 200]
        cur.executemany(sql, [tuple(r) + (run_id,) for r in batch])


def run_sql_load(payments, profiles, products, blank_profile_ids, missing_amounts, scanned_profiles):
    if DRIVER not in pyodbc.drivers():
        raise RuntimeError(f"{DRIVER} was not found. Available: {pyodbc.drivers()}")
    conn = pyodbc.connect(connection_string(), autocommit=False, timeout=30)
    run_id = None
    try:
        cur = conn.cursor()
        # Avoid accidentally mixing sample and full staging data.
        cur.execute("""
            SELECT
                (SELECT COUNT_BIG(*) FROM stg.GeneralPayment),
                (SELECT COUNT_BIG(*) FROM stg.RecipientProfile),
                (SELECT COUNT_BIG(*) FROM stg.PaymentProduct)
        """)
        current = tuple(cur.fetchone())
        if any(current):
            raise RuntimeError(
                f"Staging already has rows (payments, profiles, products)={current}. "
                "Refusing to duplicate or replace existing data. "
                "Ask for the controlled cleanup/full-load step."
            )

        cur.execute("""
            INSERT INTO audit.EtlRun (RunMode, RunStatus, RowsRead, RowsAccepted, RowsRejected, Notes)
            OUTPUT inserted.EtlRunID
            VALUES ('DEMO', 'RUNNING', ?, 0, 0, ?)
        """, len(payments), "Staging-only smoke test: first N payments and their matched profiles")
        run_id = int(cur.fetchone()[0])
        payment_cols = [dst for dst, _src, _m in PAYMENT_COLS]
        profile_cols = [dst for dst, _src, _m in PROFILE_COLS]
        product_cols = ["SourceRecordID", "ProductPosition"] + [dst for dst, _pat, _m in PRODUCT_COLS]

        insert_rows(cur, "stg.GeneralPayment", payment_cols, payments, run_id)
        insert_rows(cur, "stg.RecipientProfile", profile_cols, profiles, run_id)
        insert_rows(cur, "stg.PaymentProduct", product_cols, products, run_id)

        # Guard against row multiplication from joined recipient profiles.
        cur.execute("""
            SELECT
              COUNT_BIG(*) AS JoinedRows,
              SUM(CASE WHEN p.ProfileID IS NOT NULL AND r.ProfileID IS NULL THEN 1 ELSE 0 END)
                AS UnmatchedNonblankIDs
            FROM stg.GeneralPayment p
            LEFT JOIN stg.RecipientProfile r
              ON p.ProfileID = r.ProfileID AND p.EtlRunID = r.EtlRunID
            WHERE p.EtlRunID = ?
        """, run_id)
        joined_rows, unmatched = cur.fetchone()
        joined_rows = int(joined_rows)
        unmatched = int(unmatched or 0)
        if joined_rows != len(payments):
            raise RuntimeError(
                f"Join multiplied payment rows: input={len(payments)}, joined={joined_rows}. "
                "Rolling back everything."
            )

        measurements = [
            ("general_payments", "sample_payment_rows", len(payments), len(payments),
             "First N source rows; not a random or representative sample"),
            ("general_payments", "blank_profile_id", blank_profile_ids, blank_profile_ids,
             "Nullable for some recipient types; no imputation"),
            ("general_payments", "blank_payment_amount", missing_amounts, missing_amounts,
             "Raw amount retained as text; value conversion happens in DW ETL"),
            ("general_payments", "profile_id_not_matched", unmatched, unmatched,
             "LEFT JOIN keeps unmatched payment rows"),
            ("general_payments", "payment_product_links", len(products), len(products),
             "Unpivoted applicable Product 1-5 fields; payment amount not duplicated"),
            ("recipient_profile", "linked_profiles_loaded", len(profiles), len(profiles),
             f"Matched within {scanned_profiles:,} recipient profile source rows"),
        ]
        for ds, metric, before, after, detail in measurements:
            cur.execute("""
                INSERT INTO audit.QualityMetric
                    (EtlRunID, DatasetName, MetricName, BeforeCount, AfterCount, Explanation)
                VALUES (?, ?, ?, ?, ?, ?)
            """, run_id, ds, metric, before, after, detail)
        cur.execute("""
            UPDATE audit.EtlRun SET FinishedAtUtc = SYSUTCDATETIME(),
                RunStatus = 'SUCCESS', RowsAccepted = ?, RowsRejected = 0
            WHERE EtlRunID = ?
        """, len(payments), run_id)
        conn.commit()
        return {
            "etl_run_id": run_id,
            "payments_loaded": len(payments),
            "profiles_loaded": len(profiles),
            "product_links_loaded": len(products),
            "blank_payment_profile_ids": blank_profile_ids,
            "unmatched_nonblank_profile_ids": unmatched,
            "blank_payment_amounts": missing_amounts,
            "joined_rows_after_left_join": joined_rows,
            "profiles_scanned": scanned_profiles,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Safe real-data CMS staging ETL smoke test")
    parser.add_argument("--root", type=Path,
                        default=Path(__file__).resolve().parent.parent,
                        help="CMS project root, default: parent of scripts/")
    parser.add_argument("--limit", type=int, default=1000,
                        help="First N payment rows, 1 to 10000 (default 1000)")
    args = parser.parse_args()
    if not 1 <= args.limit <= 10_000:
        parser.error("--limit must be between 1 and 10000")
    root = args.root.resolve()
    print("ITCS544 - small staging ETL test")
    print(f"Project root: {root}")
    print("Mode: INSERT up to N REAL CMS payments and their matching profiles")
    print("Does not modify raw CSVs, DW dimension/fact tables, or mining tables")
    print("Safety: refuse non-empty staging; rollback entire database batch on error\n")
    try:
        pay_path = input_file(root / "raw" / "general_payments", "OP_DTL_GNRL_PGYR2025_*.csv")
        prof_path = input_file(root / "raw" / "recipient_profile", "OP_CVRD_RCPNT_PRFL_SPLMTL_*.csv")
        payments, products, blank_ids, blank_amounts, _duplicates = get_demo_payments(pay_path, args.limit)
        sample_ids = {p[1] for p in payments if p[1] is not None}
        profiles, scanned = get_linked_profiles(prof_path, sample_ids)
        print(f"[PREPARED] Payments={len(payments):,}, matching profiles={len(profiles):,}, product links={len(products):,}")
        result = run_sql_load(payments, profiles, products, blank_ids, blank_amounts, scanned)
        print("\n[SUCCESS] SQL transaction committed:")
        for key, value in result.items():
            print(f"  {key}: {value:,}" if isinstance(value, int) else f"  {key}: {value}")
        out_path = root / "reports" / "staging_demo_result.json"
        report = {
            "completed_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "First N General Payments rows; staging ETL test only",
            "sample_is_representative": False,
            "source_payments": str(pay_path),
            "source_recipient_profiles": str(prof_path),
            "database": DATABASE,
            "run_status": "SUCCESS",
            **result,
        }
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[SAVED] {out_path}")
        except OSError as report_exc:
            print(f"[WARNING] SQL was COMMITTED but JSON report could not be saved: {report_exc}")
        print("[NEXT] Verify counts in SSMS; then develop the full dimension/fact ETL.")
    except (OSError, ValueError, RuntimeError, pyodbc.Error, csv.Error) as exc:
        print(f"\n[ERROR] {exc}")
        print("The original CMS CSVs were not changed.")
        print("Any changes from this failed SQL transaction were rolled back.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
