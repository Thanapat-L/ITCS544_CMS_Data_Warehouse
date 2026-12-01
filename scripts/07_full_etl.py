"""ITCS544 CMS 2025 two-source FULL ETL (SQL Server 2025).

Inputs:
  raw/general_payments/OP_DTL_GNRL_PGYR2025_*.csv   (16,131,856 transactions)
  raw/recipient_profile/OP_CVRD_RCPNT_PRFL_SPLMTL_*.csv (1,697,025 profiles)
SQL files: payment_quality.sql, recipient_scd2.sql, 08_full_dw_transform.sql
Writes: stg.*, dw.*, audit.* on an isolated database and a target-specific report.
NEVER changes raw CSVs. With --replace-demo, clears ONLY known 1,000-row
sample staging/warehouse contents (preserves audit history) after checking
counts, then begins a full load. Batches commit atomically. Rerunning resumes.

Commands:
  python scripts/07_full_etl.py --check
  python scripts/07_full_etl.py --database ITCS544_CMS_DEV  # Start or resume isolated load

Requires pyodbc, Microsoft SQL Server ODBC Driver 18, SQL Server running.
"""
from __future__ import annotations
import argparse
import csv
from contextlib import closing
from decimal import Decimal
import hashlib
import json
import shutil
import sys
import time
from datetime import date, datetime, timezone
from itertools import islice
from pathlib import Path

try:
    import pyodbc
except ImportError:
    raise SystemExit('Missing package: python -m pip install pyodbc')

DRIVER='ODBC Driver 18 for SQL Server'
SERVER='localhost'
DATABASE='ITCS544_CMS_DW'
ISOLATED_DATABASES = ("ITCS544_CMS_DEV", "ITCS544_CMS_TEST")
EXPECTED_PAYMENTS=16_131_856
EXPECTED_PROFILES=1_697_025
WAREHOUSE_SQL = Path(__file__).resolve().parents[1] / 'warehouse'
# Exact mappings already validated in the existing Step 05 sample test.
from importlib.util import spec_from_file_location, module_from_spec
spec = spec_from_file_location('step05', Path(__file__).with_name('05_test_staging_load.py'))
if spec is None or spec.loader is None:
    raise SystemExit('05_test_staging_load.py must be in the same scripts folder as this file.')
step05=module_from_spec(spec)
spec.loader.exec_module(step05)


def connect(database=DATABASE, autocommit=False):
    return pyodbc.connect(
        f'DRIVER={{{DRIVER}}};SERVER={SERVER};DATABASE={database};'
        'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;Connection Timeout=20;',
        autocommit=autocommit, timeout=0)


def scalar(cur, sql, *params):
    return cur.execute(sql,*params).fetchone()[0]


def counts(cur):
    return {
        name: int(scalar(cur,f'SELECT COUNT_BIG(*) FROM {table}'))
        for name,table in (
          ('stg_pay','stg.GeneralPayment'),('stg_profile','stg.RecipientProfile'),
          ('stg_product','stg.PaymentProduct'),('dw_fact','dw.FactPayment'),
          ('dw_bridge','dw.BridgePaymentProduct'))
    }


def source_file(folder,pattern):
    return step05.input_file(folder,pattern)


def signature(pay,profile):
    return f'QUALITY=1;PAY={pay.stat().st_size};PROFILE={profile.stat().st_size};FILES={pay.name}|{profile.name}'


def validate_layout(path, columns):
    with path.open('r',encoding='utf-8-sig',newline='') as f:
        h=next(csv.reader(f))
    cols=set(h)
    need=set(x[1] for x in columns)
    absent=sorted(need-cols)
    if absent: raise RuntimeError(f'{path.name} missing columns: {absent}')
    return h


def start_or_resume_stage(conn, sig, replace_demo):
    cur=conn.cursor()
    existing=cur.execute("""
       SELECT TOP 1 EtlRunID,RunStatus,RowsRead,Notes FROM audit.EtlRun
       WHERE RunMode='FULL_STAGE' ORDER BY EtlRunID DESC
    """).fetchone()
    if existing:
        run_id,status,prior,notes=existing
        if notes != sig: raise RuntimeError('Source files changed since full staging started. STOP; do not resume a changed file.')
        if status=='SUCCESS':
            print(f'[RESUME] Full staging already completed: Run {run_id}.')
            return int(run_id),True
        if status != 'RUNNING': raise RuntimeError(f'Unexpected staging status {status}; investigate before restarting.')
        print(f'[RESUME] Existing staging run {run_id}, committed payments={prior or 0:,}.')
        return int(run_id),False
    current=counts(cur)
    if any(current.values()):
        demo=dict(stg_pay=1000,stg_profile=964,stg_product=1343,dw_fact=1000,dw_bridge=1343)
        if not replace_demo:
            raise RuntimeError(f'Database contains sample/other data {current}. Use --replace-demo ONLY for the verified demo sample.')
        if current!=demo:
            raise RuntimeError(f'--replace-demo REFUSED: current counts {current} do not match the verified sample {demo}.')
        # Protect even against a change of data behind the same counts: require matching
        # completed demo audit and matching USD total, then clean only known demo tables.
        if not scalar(cur,"SELECT CASE WHEN EXISTS (SELECT 1 FROM audit.EtlRun WHERE RunMode='DEMO' AND RunStatus='SUCCESS') THEN 1 ELSE 0 END"):
            raise RuntimeError('Cannot find a successful DEMO audit row. Refusing to clear any tables.')
        demo_total=scalar(cur,'SELECT SUM(CONVERT(DECIMAL(38,2),PaymentAmountUSD)) FROM dw.FactPayment')
        if demo_total != Decimal('114374.92'):
            raise RuntimeError(f'Demo amount {demo_total} differs from verified $114374.92; refusing reset.')
        print('[RESET] Verified 1,000-payment demo found; clearing its staging and DW rows...')
        for table in ('mart.RecipientFeatures','dw.BridgePaymentProduct','dw.FactPayment',
                      'dw.DimProduct','dw.DimRecipient','dw.DimCompany','dw.DimDate',
                      'dw.DimGeography','dw.DimPaymentNature','dw.DimPaymentForm',
                      'stg.PaymentProduct','stg.GeneralPayment','stg.RecipientProfile'):
            cur.execute(f'DELETE FROM {table}')
        conn.commit()
        print('[RESET] Demo rows removed; audit history kept.')
    cur.execute("""
        INSERT INTO audit.EtlRun(RunMode,RunStatus,RowsRead,RowsAccepted,RowsRejected,Notes)
        OUTPUT INSERTED.EtlRunID
        VALUES ('FULL_STAGE','RUNNING',0,0,0,?)
    """,sig)
    row=cur.fetchone()
    run=int(row[0])
    conn.commit()
    print(f'[NEW] Full staging run {run}.')
    return run,False


def stream_rows(path,needed,already):
    f=path.open('r',encoding='utf-8-sig',newline='')
    reader=csv.reader(f)
    header=next(reader)
    if len(set(header))!=len(header):
        f.close(); raise RuntimeError(f'Duplicate CSV headers: {path}')
    idx={name:header.index(name) for name in needed}
    def gen():
        try:
            for _ in islice(reader,already):
                pass
            for row in reader:
                if len(row)!=len(header):
                    raise RuntimeError(f'{path.name}: bad-width CSV row after skipping {already:,} records')
                yield row,idx
        finally:
            f.close()
    return gen()


def convert(row,index,cols):
    return tuple(step05.nonblank(row[index[src]],src,maxlen) for _dst,src,maxlen in cols)


def insert_batch(conn,table,columns,data,run_id,fast=True):
    if not data:return
    cur=conn.cursor()
    cur.fast_executemany=fast
    cols=[c[0] if isinstance(c,tuple) else c for c in columns]+['EtlRunID']
    sql=(f'INSERT INTO {table} ('+', '.join(f'[{c}]' for c in cols)+') VALUES ('+
         ','.join(['?']*len(cols))+')')
    cur.executemany(sql,[tuple(v)+(run_id,) for v in data])
    cur.close()


def stage_profiles(conn,path,run_id,batchsize,fast):
    cur=conn.cursor()
    already=int(scalar(cur,'SELECT COUNT_BIG(*) FROM stg.RecipientProfile'))
    print(f'[PROFILES] Starting at {already:,}. Reading {path.name}')
    needed=[src for _,src,_ in step05.PROFILE_COLS]
    batch=[]; row_num=already; tick=time.monotonic()
    for row,idx in stream_rows(path,needed,already):
        row_num+=1
        try: val=convert(row,idx,step05.PROFILE_COLS)
        except ValueError as exc: raise RuntimeError(f'Profile row {row_num:,}: {exc}') from exc
        if val[0] is None: raise RuntimeError(f'Profile row {row_num:,} has empty ProfileID')
        batch.append(val)
        if len(batch)>=batchsize:
            try:
                insert_batch(conn,'stg.RecipientProfile',step05.PROFILE_COLS,batch,run_id,fast)
                conn.commit()
            except Exception:
                conn.rollback();raise
            batch.clear()
            if row_num % max(batchsize,25000)<batchsize:
                print(f'  profiles: {row_num:,}, elapsed {time.monotonic()-tick:.0f}s',flush=True)
    if batch:
        try:
            insert_batch(conn,'stg.RecipientProfile',step05.PROFILE_COLS,batch,run_id,fast)
            conn.commit()
        except Exception:conn.rollback();raise
    actual=int(scalar(cur,'SELECT COUNT_BIG(*) FROM stg.RecipientProfile'))
    print(f'[PROFILES OK] {actual:,}')
    return actual


def stage_payments(conn,path,run_id,batchsize,fast):
    cur=conn.cursor()
    already=int(scalar(cur,'SELECT RowsRead FROM audit.EtlRun WHERE EtlRunID=?',run_id) or 0)
    staged=int(scalar(cur,'SELECT COUNT_BIG(*) FROM stg.GeneralPayment'))
    if staged!=already:
        raise RuntimeError(f'Payment checkpoint mismatch: staging rows={staged:,}, audit.RowsRead={already:,}')
    print(f'[PAYMENTS] Starting at {already:,}. Reading {path.name}')
    needed=[src for _,src,_ in step05.PAYMENT_COLS]
    needed+= [pat.format(pos) for pos in range(1,6) for _,pat,_ in step05.PRODUCT_COLS]
    pay_cols=step05.PAYMENT_COLS+['PayloadSHA256']
    product_cols=['SourceRecordID','ProductPosition']+[x[0] for x in step05.PRODUCT_COLS]
    pays=[];products=[]; row_num=already; tick=time.monotonic()
    for row,idx in stream_rows(path,needed,already):
        row_num+=1
        try:
            payment=convert(row,idx,step05.PAYMENT_COLS)
            slots=[]
            for pos in range(1,6):
                vals=tuple(step05.nonblank(row[idx[pat.format(pos)]],pat.format(pos),limit)
                   for _,pat,limit in step05.PRODUCT_COLS)
                slots.append(vals)
                if payment[0] is not None and any(v is not None for v in vals):
                    products.append((payment[0],pos,*vals))
            payload=json.dumps((payment,slots),ensure_ascii=False,separators=(',',':'))
            pays.append((*payment,hashlib.sha256(payload.encode('utf-8')).hexdigest()))
        except ValueError as exc:raise RuntimeError(f'Payment row {row_num:,}: {exc}') from exc
        if len(pays)>=batchsize:
            try:
                insert_batch(conn,'stg.GeneralPayment',pay_cols,pays,run_id,fast)
                insert_batch(conn,'stg.PaymentProduct',product_cols,products,run_id,fast)
                cur.execute('UPDATE audit.EtlRun SET RowsRead=?,RowsAccepted=? WHERE EtlRunID=?',row_num,row_num,run_id)
                conn.commit()
            except Exception:conn.rollback();raise
            pays.clear();products.clear()
            if row_num%max(batchsize,50000)<batchsize:
                print(f'  payments: {row_num:,}, elapsed {time.monotonic()-tick:.0f}s',flush=True)
    if pays:
        try:
            insert_batch(conn,'stg.GeneralPayment',pay_cols,pays,run_id,fast)
            insert_batch(conn,'stg.PaymentProduct',product_cols,products,run_id,fast)
            cur.execute('UPDATE audit.EtlRun SET RowsRead=?,RowsAccepted=? WHERE EtlRunID=?',row_num,row_num,run_id)
            conn.commit()
        except Exception: conn.rollback();raise
    print(f'[PAYMENTS OK] {row_num:,}')
    return row_num


def complete_stage(conn,run_id,pay_expected,prof_expected):
    cur=conn.cursor(); found=counts(cur)
    if found['stg_pay']!=pay_expected or found['stg_profile']!=prof_expected:
        raise RuntimeError(f'Stage count mismatch: {found}, expected payments={pay_expected:,}, profiles={prof_expected:,}')
    blocked=scalar(cur, """
        DECLARE @Blocked BIT;
        EXEC stg.CheckPaymentQuality @RunID=?, @Blocked=@Blocked OUTPUT;
        SELECT @Blocked;
    """,run_id)
    profile_duplicates=scalar(cur, """
        SELECT COUNT_BIG(*) FROM (
            SELECT ProfileID FROM stg.RecipientProfile
            GROUP BY ProfileID HAVING COUNT_BIG(*) > 1
        ) AS D
    """)
    if profile_duplicates:
        record_quality(cur,run_id,'recipient_profile','duplicate_profile_keys',
                       profile_duplicates,0,'Repeated profile keys require source review.')
    if blocked or profile_duplicates:
        conn.commit()
        raise RuntimeError('Staging quality checks blocked the load. Review audit.PaymentException and audit.QualityMetric.')

    row=cur.execute("""
        SELECT
              COUNT_BIG(*) AS Accepted
            , COUNT_BIG(*) - COUNT_BIG(GP.ProfileID) AS MissingProfile
            , COUNT_BIG(*) - COUNT_BIG(GP.RecipientNPI) AS MissingNPI
            , COUNT_BIG(*) - COUNT_BIG(GP.RecipientType) AS MissingTypeBefore
            , COUNT_BIG(*) - COUNT_BIG(COALESCE(GP.RecipientType, RP.ProfileType)) AS MissingTypeAfter
            , COUNT_BIG(*) - COUNT_BIG(GP.RecipientSpecialty) AS MissingSpecialtyBefore
            , COUNT_BIG(*) - COUNT_BIG(COALESCE(RP.PrimarySpecialty, GP.RecipientSpecialty)) AS MissingSpecialtyAfter
            , SUM(CONVERT(DECIMAL(20,2), GP.AmountRaw)) AS AcceptedUSD
        FROM stg.GeneralPayment AS GP
        LEFT JOIN stg.RecipientProfile AS RP ON GP.ProfileID = RP.ProfileID
        WHERE GP.DuplicateOf IS NULL
    """).fetchone()
    accepted,missing_id,missing_npi,type_before,type_after,specialty_before,specialty_after,usd=row
    raw_usd=scalar(cur,'SELECT SUM(CONVERT(DECIMAL(20,2), AmountRaw)) FROM stg.GeneralPayment')
    duplicates,duplicate_usd=cur.execute("""
        SELECT COUNT_BIG(*), COALESCE(SUM(AmountUSD),0) FROM audit.PaymentException
        WHERE EtlRunID=? AND Issue='identical_duplicate'
    """,run_id).fetchone()
    if pay_expected != accepted + duplicates or raw_usd != usd + duplicate_usd:
        raise RuntimeError('Raw payment count or USD differs from canonical payments plus excluded duplicates.')
    for name,before,after,note in (
        ('payment_rows',pay_expected,accepted,'Payments after identical duplicates are excluded'),
        ('blank_profile_id',missing_id,missing_id,'Source identifiers preserved'),
        ('blank_npi',missing_npi,missing_npi,'Source identifiers preserved'),
        ('missing_recipient_type',type_before,type_after,'Fill from the same ProfileID when available'),
        ('missing_recipient_specialty',specialty_before,specialty_after,'Use specialty from the same ProfileID when available'),
    ):
        record_quality(cur,run_id,'general_payments',name,before,after,note)
    cur.execute("""
        UPDATE audit.EtlRun SET RunStatus='SUCCESS', FinishedAtUtc=SYSUTCDATETIME(),
               RowsAccepted=?,RowsRejected=? WHERE EtlRunID=?
    """,accepted,pay_expected-accepted,run_id)
    conn.commit()
    return {'source_payments':pay_expected,'accepted_payments':accepted,'source_profiles':prof_expected,
            'raw_amount_usd':str(raw_usd),'excluded_duplicate_usd':str(duplicate_usd),'staged_amount_usd':str(usd),
            'blank_profile_ids':missing_id,'blank_npis':missing_npi}


def record_quality(cur,run_id,dataset,name,before,after,note):
    cur.execute("""
        INSERT INTO audit.QualityMetric(EtlRunID,DatasetName,MetricName,BeforeCount,AfterCount,Explanation)
        SELECT ?,?,?,?,?,?
        WHERE NOT EXISTS (
            SELECT 1 FROM audit.QualityMetric WHERE EtlRunID=? AND DatasetName=? AND MetricName=?
        )
    """,run_id,dataset,name,before,after,note,run_id,dataset,name)


def resume_stage_details(conn, output, stage_run, status):
    if output.exists():
        saved=json.loads(output.read_text(encoding='utf-8'))
        if saved.get('stage_etl_run_id')==stage_run and 'staged_amount_usd' in saved['quality']:
            return saved['quality']
    cur=conn.cursor()
    accepted,raw_usd,staged_usd=cur.execute("""
        SELECT SUM(CASE WHEN DuplicateOf IS NULL THEN CONVERT(BIGINT,1) ELSE 0 END),
               SUM(CONVERT(DECIMAL(20,2),AmountRaw)),
               SUM(CASE WHEN DuplicateOf IS NULL THEN CONVERT(DECIMAL(20,2),AmountRaw) ELSE 0 END)
        FROM stg.GeneralPayment
    """).fetchone()
    return {'source_payments':status['stg_pay'],'source_profiles':status['stg_profile'],
            'accepted_payments':accepted,'raw_amount_usd':str(raw_usd),
            'excluded_duplicate_usd':str(raw_usd-staged_usd),'staged_amount_usd':str(staged_usd)}


def deploy_transform(conn,script):
    if not script.exists():raise RuntimeError(f'Missing transform SQL: {script}')
    import re
    sql=script.read_text(encoding='utf-8').removeprefix(':ON ERROR EXIT\n')
    chunks=re.split(r'(?im)^\s*GO\s*(?:--.*)?$',sql)
    conn.commit()
    old=conn.autocommit
    try:
        conn.autocommit=True
        for chunk in chunks:
            if chunk.strip():conn.cursor().execute(chunk)
    finally:
        conn.autocommit=old
    print(f'[SQL] Deployed {script.name}.')


def apply_recipient_snapshot(conn, path, effective):
    fields = {
        'RecipientBK': 100, 'RecipientType': 120, 'ProfileID': 30, 'RecipientNPI': 10,
        'FirstName': 160, 'LastName': 160, 'DisplayName': 500, 'PrimarySpecialty': 500,
        'Taxonomy1': 100,
    }
    records = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(records, list) or not records:
        raise ValueError('Recipient snapshot must be a nonempty JSON array.')
    for record in records:
        if (not isinstance(record, dict) or set(record) != fields.keys() | {'ProfileSourceMatched'}
                or not isinstance(record['RecipientBK'], str) or not record['RecipientBK'].strip()
                or type(record['ProfileSourceMatched']) is not bool):
            raise ValueError('Each snapshot row must explicitly list the business key and all recipient attributes.')
        for field, width in fields.items():
            value = record[field]
            if value is not None and (not isinstance(value, str) or len(value.encode('utf-16-le')) > 2 * width):
                raise ValueError(f'Invalid recipient snapshot value in {field}.')
            if value is not None and field in ('RecipientBK', 'ProfileID', 'RecipientNPI') and not value.isascii():
                raise ValueError(f'{field} must contain ASCII source identifiers.')
    cur=conn.cursor()
    cur.execute("""
        SET NOCOUNT ON;
        DECLARE @Snapshot dw.RecipientSnapshot, @EffectiveUtc DATETIME2(0) = ?;
        INSERT INTO @Snapshot
        SELECT RecipientBK, RecipientType, ProfileID, RecipientNPI, FirstName, LastName
             , DisplayName, PrimarySpecialty, Taxonomy1, ProfileSourceMatched
        FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) WITH (
              RecipientBK VARCHAR(100), RecipientType NVARCHAR(120), ProfileID VARCHAR(30)
            , RecipientNPI VARCHAR(10), FirstName NVARCHAR(160), LastName NVARCHAR(160)
            , DisplayName NVARCHAR(500), PrimarySpecialty NVARCHAR(500), Taxonomy1 NVARCHAR(100)
            , ProfileSourceMatched BIT
        );
        EXEC dw.ApplyRecipientSnapshot @Snapshot, @EffectiveUtc;
    """, effective.isoformat(),json.dumps(records))
    while cur.nextset():
        pass
    conn.commit()
    print(f'[RECIPIENT HISTORY] Processed {len(records):,} snapshot rows effective {effective}.')


def run_warehouse(conn, batchsize):
    cur=conn.cursor()
    stage_status=scalar(cur,"SELECT TOP 1 RunStatus FROM audit.EtlRun WHERE RunMode='FULL_STAGE' ORDER BY EtlRunID DESC")
    if stage_status!='SUCCESS':raise RuntimeError('Full staging has not been marked SUCCESS.')
    previous=cur.execute("SELECT TOP 1 EtlRunID,RunStatus,RowsRead,RowsAccepted FROM audit.EtlRun WHERE RunMode='FULL_DW' ORDER BY EtlRunID DESC").fetchone()
    if previous and previous[1]=='SUCCESS':
        print(f'[WAREHOUSE] Already finished in run {previous[0]}.')
        return int(previous[0])
    if previous:
        if previous[1]!='RUNNING':raise RuntimeError('Prior DW run is not resumable (unexpected status).')
        run_id=int(previous[0]);print(f'[DW RESUME] Run {run_id}, checkpoint staging key {previous[2]}, fact rows {previous[3]:,}.')
    else:
        current=counts(cur)
        if current['dw_fact'] or current['dw_bridge']:
            raise RuntimeError('DW fact or bridge is not empty, but no FULL_DW run exists. Refusing to double-load.')
        cur.execute("""INSERT INTO audit.EtlRun(RunMode,RunStatus,RowsRead,RowsAccepted,RowsRejected,Notes)
                       OUTPUT inserted.EtlRunID VALUES('FULL_DW','RUNNING',0,0,0,
                            'Full staging to DW in committed batches; RowsRead is last StagingRowKey')""")
        run_id=int(cur.fetchone()[0]);conn.commit()
        print(f'[DW] New run {run_id}, processing in {batchsize:,}-payment batches.')
    conn.commit()
    original_autocommit=conn.autocommit
    conn.autocommit=True
    total_time=time.monotonic();batch=0
    try:
        while True:
            c=conn.cursor()
            c.execute('DECLARE @Processed INT; EXEC dbo.usp_ITCS544_LoadBatch @RunID=?, @BatchSize=?, @RowsProcessed=@Processed OUTPUT; SELECT @Processed;',run_id,batchsize)
            n=int(c.fetchone()[0]);c.close()
            if not n:break
            batch+=1
            if batch<=3 or batch%10==0:
                print(f'  DW: completed {batch} batches (+{n:,} rows), elapsed {time.monotonic()-total_time:.0f}s',flush=True)
    finally:
        conn.autocommit=original_autocommit
    cur=conn.cursor()
    c=counts(cur)
    accepted=scalar(cur,'SELECT COUNT_BIG(*) FROM stg.GeneralPayment WHERE DuplicateOf IS NULL')
    products=scalar(cur,'''SELECT COUNT_BIG(*) FROM (
        SELECT DISTINCT SourceRecordID, ProductPosition FROM stg.PaymentProduct
    ) AS P''')
    if c['dw_fact']!=accepted or c['dw_bridge']!=products:
        raise RuntimeError(f'DW counts differ from staging: {c}')
    a=scalar(cur,'SELECT SUM(CONVERT(DECIMAL(20,2),AmountRaw)) FROM stg.GeneralPayment WHERE DuplicateOf IS NULL')
    b=scalar(cur,'SELECT SUM(CONVERT(DECIMAL(38,2),PaymentAmountUSD)) FROM dw.FactPayment')
    if a!=b:raise RuntimeError(f'USD reconciliation FAILED: staging {a} vs fact {b}')
    cur.execute("""UPDATE audit.EtlRun SET RunStatus='SUCCESS',FinishedAtUtc=SYSUTCDATETIME(),
                   RowsAccepted=? WHERE EtlRunID=?""",c['dw_fact'],run_id)
    cur.execute("""INSERT INTO audit.QualityMetric(EtlRunID,DatasetName,MetricName,BeforeCount,AfterCount,Explanation)
                   VALUES (?,?,?,?,?,?)""",run_id,'general_payments','fact_payment_rows',accepted,c['dw_fact'],
                   'One warehouse fact per canonical staged payment; USD totals reconciled')
    cur.execute("""INSERT INTO audit.QualityMetric(EtlRunID,DatasetName,MetricName,BeforeCount,AfterCount,Explanation)
                   VALUES (?,?,?,?,?,?)""",run_id,'general_payments','bridge_product_rows',c['stg_product'],c['dw_bridge'],
                   'Associated products in bridge rather than duplicating payment facts')
    conn.commit()
    print(f'[DW SUCCESS] Facts={c["dw_fact"]:,}, Products={c["dw_bridge"]:,}, USD={b}')
    return run_id


def main():
    ap=argparse.ArgumentParser(description='CMS full ETL: read-only CSV -> SQL staging -> dimensional warehouse')
    ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent)
    ap.add_argument('--database', choices=(DATABASE, *ISOLATED_DATABASES), default=DATABASE)
    ap.add_argument('--check',action='store_true',help='No database writes or CSV loads; checks setup')
    ap.add_argument('--replace-demo',action='store_true',help='Explicitly clear only verified 1000-row demo; then start full ETL')
    ap.add_argument('--batch-size',type=int,default=2000,help='CSV/ODBC insert batch size (default 2000)')
    ap.add_argument('--dw-batch-size',type=int,default=20000,help='Warehouse SQL batch size (default 20000)')
    ap.add_argument('--no-fast',action='store_true',help='Disable pyodbc fast_executemany if driver has problems')
    ap.add_argument('--min-free-gib',type=int,default=35,help='Minimum disk free space to begin (default 35 GiB)')
    ap.add_argument('--fixture',action='store_true',help='Load a small fixture in ITCS544_CMS_TEST only')
    ap.add_argument('--recipient-snapshot',type=Path,help='Apply a dated JSON recipient snapshot')
    ap.add_argument('--snapshot-effective',type=date.fromisoformat,help='Snapshot effective date in UTC (YYYY-MM-DD)')
    ap.add_argument('--snapshot-only',action='store_true',help='Apply a snapshot without loading source CSVs')
    args=ap.parse_args()
    if bool(args.recipient_snapshot) != bool(args.snapshot_effective) or (args.snapshot_only and not args.recipient_snapshot):
        ap.error('Snapshot operations require --recipient-snapshot and --snapshot-effective.')
    if args.check and args.recipient_snapshot:
        ap.error('--check does not apply snapshots.')
    if args.fixture and (args.database != 'ITCS544_CMS_TEST' or args.replace_demo):
        ap.error('--fixture requires ITCS544_CMS_TEST and cannot replace existing data.')
    if not args.check and args.database not in ISOLATED_DATABASES:
        ap.error('A write run requires --database ITCS544_CMS_DEV or ITCS544_CMS_TEST.')
    if not 100<=args.batch_size<=10000:ap.error('--batch-size must be 100..10000')
    if not 1000<=args.dw_batch_size<=100000:ap.error('--dw-batch-size must be 1000..100000')
    root=args.root.resolve();csv.field_size_limit(10_000_000)
    if args.snapshot_only:
        with closing(connect(args.database)) as conn:
            deploy_transform(conn,WAREHOUSE_SQL/'recipient_scd2.sql')
            apply_recipient_snapshot(conn,args.recipient_snapshot,args.snapshot_effective)
        return 0
    pay=source_file(root/'raw'/'general_payments','OP_DTL_GNRL_PGYR2025_*.csv')
    prof=source_file(root/'raw'/'recipient_profile','OP_CVRD_RCPNT_PRFL_SPLMTL_*.csv')
    checkcols=step05.PAYMENT_COLS+[(None,pat.format(i),size) for i in range(1,6) for _,pat,size in step05.PRODUCT_COLS]
    validate_layout(pay,checkcols)
    validate_layout(prof,step05.PROFILE_COLS)
    if DRIVER not in pyodbc.drivers():raise RuntimeError(f'ODBC driver {DRIVER} unavailable.')
    free=shutil.disk_usage(root).free/(1024**3)
    print(f'[INPUT] Payments: {pay.name}, {pay.stat().st_size/(1024**3):.2f} GiB')
    print(f'[INPUT] Profiles: {prof.name}')
    print(f'[DISK] Project drive free: {free:.1f} GiB (SQL data/log volume may use another drive)')
    if free<args.min_free_gib and not args.check and not args.fixture:
        raise RuntimeError(f'Need >= {args.min_free_gib} GiB free on project drive. Clear space or relocate SQL data/log files; do not bypass casually.')
    sig=signature(pay,prof)
    conn=connect(args.database)
    try:
        print('[DATABASE] Connected using Windows Authentication.')
        status=counts(conn.cursor());print('[CURRENT COUNTS]',status)
        if args.check:
            print('[CHECK ONLY] No SQL/data changes. Run --replace-demo only if counts match the 1000-row demo.');return 0
        out=root/'reports'/f'full_etl_result_{args.database.lower()}.json'
        deploy_transform(conn,WAREHOUSE_SQL/'payment_quality.sql')
        deploy_transform(conn,WAREHOUSE_SQL/'recipient_scd2.sql')
        stage_run,complete=start_or_resume_stage(conn,sig,args.replace_demo)
        if not complete:
            pcount=stage_profiles(conn,prof,stage_run,args.batch_size,not args.no_fast)
            if not pcount or (not args.fixture and pcount!=EXPECTED_PROFILES):
                raise RuntimeError(f'Profile count {pcount:,} != expected {EXPECTED_PROFILES:,}; verify source file. Staged rows retained for investigation.')
            paycount=stage_payments(conn,pay,stage_run,args.batch_size,not args.no_fast)
            if not paycount or (not args.fixture and paycount!=EXPECTED_PAYMENTS):
                raise RuntimeError(f'Payment count {paycount:,} != expected {EXPECTED_PAYMENTS:,}; investigate source. Stage retained.')
            details=complete_stage(conn,stage_run,paycount,pcount)
        else:
            details=resume_stage_details(conn,out,stage_run,status)
        if args.recipient_snapshot:
            apply_recipient_snapshot(conn,args.recipient_snapshot,args.snapshot_effective)
        deploy_transform(conn,Path(__file__).with_name('08_full_dw_transform.sql'))
        dw_run=run_warehouse(conn,args.dw_batch_size)
        final=counts(conn.cursor())
        report={'completed_utc':datetime.now(timezone.utc).isoformat(),'database':args.database,
                'stage_etl_run_id':stage_run,'dw_etl_run_id':dw_run,'tables':final,
                'sources':{'payments':str(pay),'profile':str(prof)},'quality':details,
                'note':'Full CSV source rows retained; no artificial payment records generated'}
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(f'[REPORT] {out}\n[SUCCESS] Full ETL completed, reconciled, and committed.')
        return 0
    finally:conn.close()


if __name__=='__main__':
    try:sys.exit(main())
    except KeyboardInterrupt:
        print('\n[INTERRUPTED] Completed batches remain committed; rerun same command to resume.');sys.exit(130)
    except Exception as e:
        print(f'\n[ERROR] {type(e).__name__}: {e}',file=sys.stderr)
        print('[RECOVERY] Source CSVs unchanged; committed prior batches remain. Investigate and rerun to resume.',file=sys.stderr)
        sys.exit(1)
