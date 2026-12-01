from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import zipfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

try:
    csv.field_size_limit(100_000_000)
except (OverflowError, ValueError):
    pass

SOURCES = [
    ("general_payments", "raw/general_payments", ("OP_DTL_GNRL", "general")),
    ("recipient_profile", "raw/recipient_profile", ("OP_CVRD_RCPNT_PRFL", "recipient")),
    ("nppes", "raw/nppes", ("NPPES", "npidata")),
]
KEY_NAMES = {
    "general_payments": ("Record_ID", "Covered_Recipient_NPI", "Covered_Recipient_Profile_ID"),
    "recipient_profile": ("Covered_Recipient_Profile_ID", "Covered_Recipient_NPI", "NPI"),
    "nppes": ("NPI",),
}


def choose_file(folder: Path, hints: tuple[str, ...]) -> Path | None:
    if not folder.is_dir():
        return None
    candidates = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in {".csv", ".zip"}]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (p.suffix.lower() == ".csv", any(h.lower() in p.name.lower() for h in hints), p.stat().st_size), reverse=True)
    return candidates[0]


def choose_zip_member(z: zipfile.ZipFile, source: str) -> str:
    members = [m for m in z.namelist() if m.lower().endswith(".csv") and not m.startswith("__MACOSX")]
    if not members:
        raise ValueError("ZIP contains no CSV files")
    if source == "nppes":
        for m in members:
            if re.search(r"npidata_pfile", Path(m).name, re.I):
                return m
    members.sort(key=lambda m: ("npidata" in m.lower(), "npi" in m.lower(), z.getinfo(m).file_size), reverse=True)
    return members[0]


@contextmanager
def csv_rows(path: Path, source: str):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            member = choose_zip_member(z, source)
            with z.open(member) as binary:
                with io.TextIOWrapper(binary, encoding="utf-8-sig", errors="replace", newline="") as txt:
                    yield csv.reader(txt), f"{path.name} :: {member}", len([m for m in z.namelist() if m.lower().endswith('.csv')])
    else:
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as txt:
            yield csv.reader(txt), path.name, 1


def audit(path: Path, source: str, max_rows: int | None):
    with csv_rows(path, source) as (reader, opened_file, member_count):
        raw_header = next(reader, None)
        if raw_header is None:
            raise ValueError("Empty CSV")
        header = [h.strip() for h in raw_header]
        n = len(header)
        blank = Counter()
        extra_space = Counter()
        sample_keys = Counter()
        key = next((h for k in KEY_NAMES[source] for h in header if h.lower() == k.lower()), None)
        key_idx = header.index(key) if key else None
        row_count, width_errors, duplicates_in_scanned_rows = 0, 0, 0
        seen_keys: set[str] = set()
        for row in reader:
            if max_rows is not None and row_count >= max_rows:
                break
            row_count += 1
            if len(row) != n:
                width_errors += 1
            for i, v in enumerate(row[:n]):
                if not v.strip():
                    blank[i] += 1
                elif v != v.strip():
                    extra_space[i] += 1
            if key_idx is not None and key_idx < len(row):
                val = row[key_idx].strip()
                if val:
                    if val in seen_keys:
                        duplicates_in_scanned_rows += 1
                    else:
                        seen_keys.add(val)
                else:
                    sample_keys["missing_key"] += 1
        cols = [{
            "source": source,
            "column": name,
            "scanned_rows": row_count,
            "blank_or_null": blank.get(i, 0),
            "blank_percent": round(blank.get(i, 0) / row_count * 100, 3) if row_count else 0,
            "leading_trailing_spaces": extra_space.get(i, 0),
        } for i, name in enumerate(header)]
        return {
            "source": source,
            "file": opened_file,
            "mode": "full" if max_rows is None else "sample",
            "scanned_rows": row_count,
            "column_count": n,
            "join_or_primary_key_checked": key or "Not identified",
            "missing_key_values": sample_keys.get("missing_key", 0),
            "repeated_key_values": duplicates_in_scanned_rows,
            "uneven_column_count_rows": width_errors,
            "zip_csv_files_available": member_count,
        }, cols


def write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Profile downloaded CMS/NPPES CSV sources without loading them into memory")
    parser.add_argument("--full", action="store_true", help="Scan ALL records, potentially takes a long time")
    parser.add_argument("--sample-rows", type=int, default=20_000, help="Records to sample per source; default 20,000")
    args = parser.parse_args()
    if args.sample_rows <= 0:
        parser.error("--sample-rows must be greater than zero")
    root = Path(__file__).resolve().parent.parent
    report_dir = root / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    max_rows = None if args.full else args.sample_rows
    summary, column_stats, missing = [], [], []
    print(f"Project: {root}\nMode: {'FULL SCAN' if args.full else f'SAMPLE (first {max_rows:,} records per source)'}")
    for source, relative_dir, hints in SOURCES:
        folder = root / relative_dir
        path = choose_file(folder, hints)
        if not path:
            missing.append(f"{source}: no CSV or ZIP found inside {folder}")
            print(f"\n[MISSING] {source} — expected file in {folder}")
            continue
        print(f"\n[READING] {source} : {path.name}", flush=True)
        try:
            s, columns = audit(path, source, max_rows)
        except (OSError, ValueError, UnicodeError, csv.Error, zipfile.BadZipFile) as exc:
            missing.append(f"{source}: could not read {path.name}: {exc}")
            print(f"[ERROR] {exc}")
            continue
        summary.append(s)
        column_stats.extend(columns)
        print(f"[OK] {s['scanned_rows']:,} rows scanned | {s['column_count']} columns | key={s['join_or_primary_key_checked']}")
        print(f"     repeated nonempty key values within scan: {s['repeated_key_values']:,} (not necessarily errors)")
    if summary:
        write_csv(report_dir / "source_audit_summary.csv", summary, list(summary[0].keys()))
        write_csv(report_dir / "source_column_profiles.csv", column_stats, list(column_stats[0].keys()))
        with (report_dir / "source_columns.txt").open("w", encoding="utf-8") as f:
            for s in summary:
                f.write(f"\n[{s['source']}] {s['file']}\n")
                for col in column_stats:
                    if col["source"] == s["source"]:
                        f.write(col["column"] + "\n")
        print("\n[SAVED] reports/source_audit_summary.csv")
        print("[SAVED] reports/source_column_profiles.csv")
        print("[SAVED] reports/source_columns.txt")
    for msg in missing:
        print("[NOTICE] " + msg)
    print("\nIMPORTANT: Sample-mode row counts and null percentages are NOT full-dataset results.")
    print("A repeated profile/NPI key can be valid; do not automatically delete those rows.")
    print("Original raw files were not modified.")
    return 0 if summary else 1


if __name__ == "__main__":
    sys.exit(main())
