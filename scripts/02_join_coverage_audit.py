from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import random
import sys
import time
from pathlib import Path
from decimal import Decimal, InvalidOperation


def find_csv(folder: Path, pattern: str) -> Path:
    matches = sorted(folder.rglob(pattern)) if folder.exists() else []
    if not matches:
        raise FileNotFoundError(f"No file matching {pattern!r} under {folder}\n"
                                "Check the raw/ folder arrangement and extracted filenames.")
    # For preferred patterns, these should uniquely select a single source.
    if len(matches) > 1:
        print(f"[WARNING] {len(matches)} files match {pattern!r}; using {matches[0].name}")
    return matches[0]


def csv_rows(path: Path):
    # Some long text fields can exceed csv's small default field limit.
    try:
        csv.field_size_limit(100_000_000)
    except OverflowError:
        csv.field_size_limit(1_000_000)
    with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as fp:
        reader = csv.reader(fp)
        header = next(reader)
        for row in reader:
            yield header, row


def require_cols(path: Path, required: tuple[str, ...]) -> dict[str, int]:
    with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as f:
        header = next(csv.reader(f))
    ix = {name: i for i, name in enumerate(header)}
    absent = [x for x in required if x not in ix]
    if absent:
        raise ValueError(f"Missing expected columns from {path.name}: {absent}")
    return ix


def val(row: list[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def progress(label: str, n: int) -> None:
    if n and n % 1_000_000 == 0:
        print(f"  {label}: {n:,} records scanned", flush=True)


def date_valid(v: str) -> bool:
    if not v:
        return False
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt.datetime.strptime(v, fmt)
            return True
        except ValueError:
            pass
    return False


def pct(num: int, den: int) -> str:
    return "" if not den else f"{num * 100 / den:.4f}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project-root', type=Path,
                        default=Path(__file__).resolve().parents[1])
    parser.add_argument('--sample-size', type=int, default=30_000)
    parser.add_argument('--limit', type=int, default=0,
                        help='Development-only max records scanned per source; 0 means ALL')
    args = parser.parse_args()
    if args.sample_size < 1 or args.limit < 0:
        parser.error('sample-size must be >=1, limit must be >=0')

    root = args.project_root.resolve()
    reports = root / 'reports'
    reports.mkdir(parents=True, exist_ok=True)

    general = find_csv(root / 'raw' / 'general_payments', 'OP_DTL_GNRL_PGYR2025*.csv')
    recipient = find_csv(root / 'raw' / 'recipient_profile', 'OP_CVRD_RCPNT_PRFL*.csv')
    nppes = find_csv(root / 'raw' / 'nppes', 'npidata_pfile*.csv')
    print('Project:', root)
    print('General Payments:', general.name)
    print('Recipient Profile:', recipient.name)
    print('NPPES:', nppes.name)
    if args.limit:
        print('\n[DEVELOPMENT MODE] Row limit enabled: results NOT suitable as full counts or join rates.\n')
    else:
        print('\n[FULL SCAN] This may take several minutes. It requires no extra Python packages.\n')

    gix = require_cols(general, (
        'Record_ID', 'Covered_Recipient_Profile_ID', 'Covered_Recipient_NPI',
        'Total_Amount_of_Payment_USDollars', 'Date_of_Payment', 'Covered_Recipient_Type'))
    pix = require_cols(recipient, ('Covered_Recipient_Profile_ID', 'Covered_Recipient_NPI'))
    nix = require_cols(nppes, ('NPI',))
    rng = random.Random(544)
    t0 = time.perf_counter()
    sample: list[tuple[str, str, str, str, str, str]] = []
    gcount = g_profile_missing = g_npi_missing = g_bad_width = 0
    print('Step 1/3: Scan all General Payments; select random payment sample.', flush=True)
    with general.open('r', newline='', encoding='utf-8-sig', errors='replace') as f:
        reader = csv.reader(f)
        head = next(reader)
        for row in reader:
            gcount += 1
            if len(row) != len(head):
                g_bad_width += 1
            profile_id = val(row, gix['Covered_Recipient_Profile_ID'])
            npi = val(row, gix['Covered_Recipient_NPI'])
            if not profile_id:
                g_profile_missing += 1
            if not npi:
                g_npi_missing += 1
            sample_row = (val(row, gix['Record_ID']), profile_id, npi,
                          val(row, gix['Total_Amount_of_Payment_USDollars']),
                          val(row, gix['Date_of_Payment']),
                          val(row, gix['Covered_Recipient_Type']))
            if len(sample) < args.sample_size:
                sample.append(sample_row)
            else:
                j = rng.randrange(gcount)
                if j < args.sample_size:
                    sample[j] = sample_row
            progress('General Payments', gcount)
            if args.limit and gcount >= args.limit:
                break
    print('  payments:', f'{gcount:,}', 'random sample:', f'{len(sample):,}', flush=True)

    required_profiles = {r[1] for r in sample if r[1]}
    required_npis = {r[2] for r in sample if r[2]}
    profile_hits: dict[str, str] = {}
    profile_duplicate_sample_id = 0
    profile_count = profile_blank_key = profile_blank_npi = profile_bad_width = 0
    print('Step 2/3: Scan all Recipient Profile records; match sampled payment Profile IDs.', flush=True)
    with recipient.open('r', newline='', encoding='utf-8-sig', errors='replace') as f:
        reader = csv.reader(f)
        head = next(reader)
        for row in reader:
            profile_count += 1
            if len(row) != len(head):
                profile_bad_width += 1
            p_id = val(row, pix['Covered_Recipient_Profile_ID'])
            p_npi = val(row, pix['Covered_Recipient_NPI'])
            if not p_id:
                profile_blank_key += 1
            if not p_npi:
                profile_blank_npi += 1
            if p_id in required_profiles:
                if p_id in profile_hits:
                    profile_duplicate_sample_id += 1
                else:
                    profile_hits[p_id] = p_npi
                    if p_npi:
                        required_npis.add(p_npi)
            progress('Recipient Profile', profile_count)
            if args.limit and profile_count >= args.limit:
                break
    print('  profiles:', f'{profile_count:,}',
          'unique requested Profile IDs found:', f'{len(profile_hits):,}', flush=True)

    nppes_count = nppes_blank_key = nppes_bad_width = 0
    nppes_hits: set[str] = set()
    print('Step 3/3: Scan all NPPES records; match sampled provider NPIs.', flush=True)
    with nppes.open('r', newline='', encoding='utf-8-sig', errors='replace') as f:
        reader = csv.reader(f)
        head = next(reader)
        for row in reader:
            nppes_count += 1
            if len(row) != len(head):
                nppes_bad_width += 1
            npi = val(row, nix['NPI'])
            if not npi:
                nppes_blank_key += 1
            if npi in required_npis:
                nppes_hits.add(npi)
            progress('NPPES', nppes_count)
            if args.limit and nppes_count >= args.limit:
                break
    print('  NPPES:', f'{nppes_count:,}',
          'unique requested NPIs found:', f'{len(nppes_hits):,}', flush=True)

    profile_eligible = sum(bool(r[1]) for r in sample)
    profile_match = sum(bool(r[1]) and r[1] in profile_hits for r in sample)
    npi_eligible = sum(bool(r[2]) for r in sample)
    npi_match = sum(bool(r[2]) and r[2] in nppes_hits for r in sample)
    profile_vs_payment_npi = sum(
        bool(r[1] and r[2]) and r[1] in profile_hits and
        bool(profile_hits[r[1]]) and profile_hits[r[1]] != r[2]
        for r in sample)
    both_npi_present = sum(
        bool(r[1] and r[2]) and r[1] in profile_hits and bool(profile_hits[r[1]])
        for r in sample)
    blank_sample_amount = sum(not r[3] for r in sample)
    invalid_sample_amount = 0
    negative_sample_amount = 0
    for r in sample:
        if r[3]:
            try:
                amount = Decimal(r[3].replace(',', ''))
                if not amount.is_finite():
                    invalid_sample_amount += 1
                elif amount < 0:
                    negative_sample_amount += 1
            except InvalidOperation:
                invalid_sample_amount += 1
    invalid_sample_date = sum(not date_valid(r[4]) for r in sample)
    invalid_sample_npi = sum(bool(r[2]) and not (len(r[2]) == 10 and r[2].isdigit())
                             for r in sample)

    metrics = [
        ('Full General Payments rows scanned', gcount, '', 'Full scan' if not args.limit else 'LIMITED'),
        ('Full Recipient Profile rows scanned', profile_count, '', 'Full scan' if not args.limit else 'LIMITED'),
        ('Full NPPES rows scanned', nppes_count, '', 'Full scan' if not args.limit else 'LIMITED'),
        ('General Payments without Profile ID', g_profile_missing, gcount, 'Full population count of blank values'),
        ('General Payments without NPI', g_npi_missing, gcount, 'Full population count of blank values'),
        ('Recipient Profile without Profile ID', profile_blank_key, profile_count, 'Full population count'),
        ('Recipient Profile without NPI', profile_blank_npi, profile_count, 'Full population count'),
        ('NPPES without NPI', nppes_blank_key, nppes_count, 'Full population count'),
        ('General Payments CSV bad-width rows', g_bad_width, gcount, 'Full population count'),
        ('Recipient Profile CSV bad-width rows', profile_bad_width, profile_count, 'Full population count'),
        ('NPPES CSV bad-width rows', nppes_bad_width, nppes_count, 'Full population count'),
        ('Payment sample Profile ID matched in Recipient Profile', profile_match, profile_eligible,
         'Random payment SAMPLE (only rows with Profile ID)'),
        ('Payment sample NPI matched in NPPES', npi_match, npi_eligible,
         'Random payment SAMPLE (only rows with NPI)'),
        ('Payment vs Recipient Profile NPI mismatch', profile_vs_payment_npi, both_npi_present,
         'Random payment SAMPLE; matched Profile IDs with nonblank NPIs'),
        ('Duplicate Recipient Profile records for sampled IDs', profile_duplicate_sample_id, '',
         'Across full Recipient Profile scan; only sampled IDs'),
        ('Sample blank payment amount', blank_sample_amount, len(sample), 'Random payment SAMPLE'),
        ('Sample non-numeric payment amount', invalid_sample_amount, len(sample), 'Random payment SAMPLE'),
        ('Sample negative payment amount', negative_sample_amount, len(sample), 'Random payment SAMPLE'),
        ('Sample invalid or unsupported payment date', invalid_sample_date, len(sample), 'Random payment SAMPLE; date parsing rule may need extending'),
        ('Sample non-10-digit NPI', invalid_sample_npi, npi_eligible, 'Random payment SAMPLE; only present NPIs'),
    ]
    path = reports / 'join_audit_summary.csv'
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['metric', 'count', 'denominator', 'percentage', 'scope_or_interpretation'])
        for name, n, den, scope in metrics:
            writer.writerow([name, n, den, pct(n, den) if den != '' else '', scope])

    report = {
        'generated_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'source_files': {'payments': str(general), 'recipient_profile': str(recipient), 'nppes': str(nppes)},
        'population_mode': 'LIMITED (not reportable)' if args.limit else 'Full source scans',
        'sampling_method': 'Fixed-seed reservoir sample across full General Payments scan',
        'random_seed': 544,
        'payment_sample_size': len(sample),
        'timings_seconds': round(time.perf_counter() - t0, 2),
        'warnings': [
            'Sample percentages are estimates, NOT full-population join rates.',
            'A missing individual Profile ID can be valid for teaching-hospital payment records.',
            'NPPES is a 2026 snapshot while payment transactions occurred in 2025; differences may reflect time.',
            'An unmatched NPI or non-applicable field is not automatically a dirty data error.',
            'This audit does not clean or modify original source files.',
            'To compute exact entire-population joins, build your relational warehouse/staging tables and query them.',
        ],
    }
    (reports / 'join_audit_metadata.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    print('\n'+'='*70)
    print('JOIN AUDIT FINISHED')
    print('='*70)
    print('General Payments source rows:', f'{gcount:,}')
    print('Recipient Profile source rows:', f'{profile_count:,}')
    print('NPPES source rows:', f'{nppes_count:,}')
    print('Random payment rows sampled:', f'{len(sample):,}')
    print(f'Profile ID match: {profile_match:,}/{profile_eligible:,} ({pct(profile_match,profile_eligible)}%)')
    print(f'NPI match: {npi_match:,}/{npi_eligible:,} ({pct(npi_match,npi_eligible)}%)')
    print('Reports:', path, 'and', reports / 'join_audit_metadata.json')
    print('Original raw CSVs unchanged.')
    if args.limit:
        print('WARNING: --limit was enabled. Do not use these rates in the report.')

if __name__ == '__main__':
    main()
