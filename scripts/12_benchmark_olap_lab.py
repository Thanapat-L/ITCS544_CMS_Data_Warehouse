"""Run and resume the approved full-size OLAP experiments on the isolated lab."""

import argparse
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from importlib import import_module
import json
from pathlib import Path
import shutil
from statistics import median
from threading import Event, Thread
import time
import xml.etree.ElementTree as ET

import pyodbc


base = import_module("11_benchmark_olap")
LAB = "ITCS544_CMS_OLAP_LAB"
OUTPUT = base.ROOT / "reports/olap_optimization_full"
STAGES = ("baseline", "columnstore", "rowstore", "partition_control", "partitioned")
GIB = 1024 ** 3
DISK_FLOOR_GIB = 154


def connect(query_timeout=900):
    conn = pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={LAB};Trusted_Connection=yes;Encrypt=yes;"
        "TrustServerCertificate=yes;APP=ITCS544 OLAP Lab;",
        autocommit=True, timeout=5,
    )
    if conn.execute("SELECT DB_NAME()").fetchone()[0] != LAB:
        conn.close()
        raise RuntimeError("Unexpected database for lab work.")
    conn.timeout = query_timeout
    return conn


def resources(cursor):
    lab_log, used_log = cursor.execute(
        "SELECT total_log_size_mb, active_log_size_mb FROM sys.dm_db_log_stats(DB_ID())"
    ).fetchone()
    tempdb_allocated, tempdb_free = cursor.execute(
        "SELECT SUM(total_page_count)/128.0, SUM(unallocated_extent_page_count)/128.0 "
        "FROM tempdb.sys.dm_db_file_space_usage"
    ).fetchone()
    busy = cursor.execute(
        "SELECT COUNT(*) FROM sys.dm_exec_requests "
        "WHERE session_id > 50 AND database_id = DB_ID(N'ITCS544_CMS_DW')"
    ).fetchone()[0]
    return (datetime.now(timezone.utc).isoformat(), shutil.disk_usage(OUTPUT).free / GIB,
            base.memory_status()[1], float(lab_log), float(used_log),
            float(tempdb_allocated), float(tempdb_free), busy)


@contextmanager
def resource_monitor(worker, stage):
    stopped, checked = Event(), Event()
    failures = []

    def poll():
        try:
            with closing(connect(10)) as conn, closing(conn.cursor()) as cursor:
                path = OUTPUT / "resources.csv"
                with path.open("a", encoding="utf-8", newline="") as stream:
                    writer = csv.writer(stream)
                    if stream.tell() == 0:
                        writer.writerow(("stage", "utc", "free_disk_gib", "available_ram_gib",
                                         "lab_log_mib", "active_lab_log_mib", "tempdb_data_mib",
                                         "tempdb_free_mib", "source_requests"))
                    while not stopped.is_set():
                        status = resources(cursor)
                        writer.writerow((stage, *status))
                        stream.flush()
                        _, disk, ram, _, _, _, _, busy = status
                        if disk < DISK_FLOOR_GIB or ram < 2 or busy:
                            raise RuntimeError(f"Resource guard stopped the lab: disk={disk:.2f} GiB, "
                                               f"RAM={ram:.2f} GiB, source requests={busy}")
                        checked.set()
                        stopped.wait(5)
        except Exception as exc:
            failures.append(exc)
            checked.set()
            if not stopped.is_set():
                try:
                    worker.cancel()
                except pyodbc.Error:
                    pass

    thread = Thread(target=poll, daemon=True)
    thread.start()
    try:
        if not checked.wait(20):
            raise TimeoutError("Lab resource monitor did not start.")
        if failures:
            raise failures[0]
        yield
    finally:
        stopped.set()
        thread.join(15)
        if failures:
            raise failures[0]


def execute_ddl(cursor, filename, variant):
    sql = (base.ROOT / "warehouse" / filename).read_text(encoding="utf-8")
    cursor.execute(sql.replace("$(Variant)", variant))
    while cursor.nextset():
        pass


def prepare_layout(cursor, stage):
    names = {r[0] for r in cursor.execute(
        "SELECT name FROM sys.indexes WHERE object_id=OBJECT_ID('dw.FactPayment')"
    )}
    columnstore = "NCCI_Lab_FactPayment" in names
    rowstore = "IX_Lab_FactPayment_GeographyNature" in names
    control = "CX_Lab_FactPayment_PaymentDate" in names
    partitioned = bool(cursor.execute(
        "SELECT COUNT(*) FROM sys.indexes AS IX INNER JOIN sys.partition_schemes AS PS "
        "ON IX.data_space_id=PS.data_space_id WHERE IX.object_id=OBJECT_ID('dw.FactPayment') AND IX.index_id=1"
    ).fetchone()[0])
    if stage in ("baseline", "columnstore", "rowstore") and control:
        raise RuntimeError("The lab has already moved to the partition study.")
    if stage == "baseline" and (columnstore or rowstore):
        raise RuntimeError("The lab is not in the stock baseline layout.")
    index_file = "olap_index_experiments.sql"
    if stage == "columnstore" and not columnstore:
        execute_ddl(cursor, index_file, "COLUMNSTORE")
    if stage == "rowstore" and not rowstore:
        if columnstore:
            execute_ddl(cursor, index_file, "RESET")
        execute_ddl(cursor, index_file, "ROWSTORE")
    partition_file = "olap_partition_experiment.sql"
    if stage == "partition_control" and partitioned:
        raise RuntimeError("Partitioned layout already exists.")
    if stage == "partition_control" and not control:
        if rowstore or columnstore:
            execute_ddl(cursor, index_file, "RESET")
        execute_ddl(cursor, partition_file, "CONTROL")
    if stage == "partitioned" and not partitioned:
        execute_ddl(cursor, partition_file, "PARTITIONED")


def verify_lab(cursor):
    path = OUTPUT / "lab_validation.json"
    if path.exists():
        return
    facts, dollars = cursor.execute(
        "SELECT COUNT_BIG(*), SUM(FP.PaymentAmountUSD) FROM dw.FactPayment AS FP OPTION (MAXDOP 2)"
    ).fetchone()
    bridge = cursor.execute(
        "SELECT COUNT_BIG(*) FROM dw.BridgePaymentProduct OPTION (MAXDOP 2)"
    ).fetchone()[0]
    keys, trusted = cursor.execute(
        "SELECT COUNT(*), SUM(CASE WHEN FK.is_disabled=0 AND FK.is_not_trusted=0 THEN 1 ELSE 0 END) "
        "FROM sys.foreign_keys AS FK WHERE FK.parent_object_id IN "
        "(OBJECT_ID('dw.FactPayment'), OBJECT_ID('dw.BridgePaymentProduct'))"
    ).fetchone()
    if (facts, bridge, dollars, keys, trusted) != (16131856, 18187486, Decimal("3923550962.80"), 8, 8):
        raise ValueError("Restored lab does not reconcile to the verified warehouse.")
    base.write_json(path, {"database": LAB, "fact_rows": facts, "bridge_rows": bridge,
                           "payment_total_usd": str(dollars), "trusted_fact_and_bridge_fks": trusted})


def actual_plan(cursor, name, sql, folder, reference, monitor=None):
    path = folder / f"{name}_actual.sqlplan"
    if path.exists():
        return
    cursor.execute("SET STATISTICS XML ON")
    try:
        cursor.execute(sql)
        rows = cursor.fetchall()
        if isinstance(reference, str):
            equal = base.result_hash(rows) == reference
        else:
            equal = equivalent(monitor, name, reference, rows)
        if not equal:
            raise ValueError(f"{name} returned a different result during its plan capture.")
        while cursor.nextset():
            if cursor.description is None:
                continue
            for row in cursor:
                if isinstance(row[0], str) and "<ShowPlanXML" in row[0]:
                    xml = row[0]
                    ET.fromstring(xml)
                    path.write_bytes(xml.encode("utf-16"))
                    return
        raise RuntimeError(f"No actual execution plan returned for {name}.")
    finally:
        cursor.execute("SET STATISTICS XML OFF")


def load_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def read_result(folder, name):
    values = {
        "Year": int, "Month": int, "Payment Count": int, "Total Payment USD": Decimal,
        "Change From Previous Month USD": Decimal, "Rank": int,
    }
    return [
        tuple(None if label == "Change From Previous Month USD" and not value
              else values.get(label, str)(value) for label, value in row.items())
        for row in load_csv(folder / f"{name}_result.csv")
    ]


def equivalent(cursor, name, expected, rows):
    expected = [tuple(row) for row in expected]
    actual = [tuple(row) for row in rows]
    if expected == actual:
        return True
    if name != "Q5" or len(expected) != len(actual):
        return False
    # Q5 GROUP BY can choose any spelling within a case-insensitive group.
    return all(
        prior[1:] == row[1:] and (
            prior[0] == row[0] or cursor.execute(
                "SELECT CASE WHEN CAST(? AS NVARCHAR(4000)) COLLATE SQL_Latin1_General_CP1_CI_AS "
                "= CAST(? AS NVARCHAR(4000)) THEN 1 ELSE 0 END", prior[0], row[0],
            ).fetchone()[0] == 1
        )
        for prior, row in zip(expected, actual)
    )


def benchmark(cursor, monitor, queries, output, selected=None):
    path = output / "baseline_runs.csv"
    existing = load_csv(path) if path.exists() else []
    timings = [
        (r["query_id"], int(r["pass_number"]), r["phase"], float(r["elapsed_ms"]),
         *(int(r[k]) for k in ("sql_cpu_ms", "logical_reads", "reads", "writes", "result_rows")),
         r["result_sha256"])
        for r in existing
    ]
    completed = {(row[0], row[1]) for row in timings}
    results = {name: read_result(output, name) for name in queries if (name, 0) in completed}
    session_id = cursor.execute("SELECT @@SPID").fetchone()[0]
    names = list(queries)
    with path.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        if stream.tell() == 0:
            writer.writerow(("query_id", "pass_number", "phase", "elapsed_ms", "sql_cpu_ms",
                             "logical_reads", "reads", "writes", "result_rows", "result_sha256"))
        for number in range(4):
            offset = max(0, number - 1)
            for name in names[offset:] + names[:offset]:
                if (name, number) in completed or (selected is not None and name not in selected):
                    continue
                before = base.snapshot(monitor, session_id)
                start = time.perf_counter()
                headers, rows = base.table(cursor, queries[name])
                elapsed = (time.perf_counter() - start) * 1000
                after = base.snapshot(monitor, session_id)
                digest = base.result_hash(rows)
                if number == 0:
                    results[name] = rows
                    base.write_csv(output / f"{name}_result.csv", headers, rows)
                else:
                    if not equivalent(monitor, name, results[name], rows):
                        base.write_csv(output / f"{name}_pass{number}_different.csv", headers, rows)
                        raise ValueError(f"{name} returned different query results.")
                    if base.result_hash(results[name]) != digest:
                        base.write_csv(output / f"{name}_pass{number}_equivalent.csv", headers, rows)
                entry = (name, number, "warmup" if number == 0 else "measured", round(elapsed, 3),
                         *(b - a for a, b in zip(before, after)), len(rows), digest)
                writer.writerow(entry)
                stream.flush()
                timings.append(entry)
                print(f"[{entry[2]} {number}] {name}: {elapsed:.3f} ms, {len(rows)} rows", flush=True)
    if len(timings) == len(queries) * 4:
        base.validate_results(results, output)
        base.summarize_runs(output, timings)
    return timings


def run_safe_partition_core(queries):
    output = OUTPUT / "partitioned"
    if (output / "complete.json").exists() or (output / "partial_summary.csv").exists():
        return
    saved_config = json.loads((output / "benchmark_config.json").read_text())
    available = base.memory_status()[1]
    selected = {
        plan["query_id"]: queries[plan["query_id"]]
        for plan in saved_config["plans"]
        if available >= max(4, 2 * plan["serial_desired_memory_kib"] / 1024 ** 2)
    }
    if not selected:
        raise RuntimeError("No partitioned core queries meet the memory requirement.")
    preflight = output / "safe_core_preflight"
    preflight.mkdir(exist_ok=True)
    with (
        closing(connect()) as conn,
        closing(conn.cursor()) as cursor,
        closing(connect(5)) as stats,
        closing(stats.cursor()) as monitor,
    ):
        cursor.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000; SET DEADLOCK_PRIORITY LOW;")
        with resource_monitor(cursor, "partitioned_safe_core"):
            base.preflight(cursor, selected, preflight, 900, 3)
            timings = benchmark(cursor, monitor, queries, output, selected)
            results = {}
            for name, sql in selected.items():
                reference = read_result(output, name)
                if not equivalent(monitor, name, read_result(OUTPUT / "baseline", name), reference):
                    raise ValueError(f"{name} differed from the lab baseline.")
                actual_plan(cursor, name, sql, output, reference, monitor)
                trials = [row for row in timings if row[0] == name and row[2] == "measured"]
                results[name] = (name, median(row[3] for row in trials), median(row[5] for row in trials))
            base.write_csv(output / "partial_summary.csv",
                           ("query_id", "median_elapsed_ms", "median_logical_reads"), results.values())
            base.write_json(output / "partial_validation.json", {name: True for name in results})


def diagnostics(cursor, monitor, output):
    if (output / "diagnostic_totals.json").exists():
        return
    sql = (base.ROOT / "warehouse/olap_partition_diagnostics.sql").read_text(encoding="utf-8")
    diagnostic, catalog = sql.split("\nSELECT\n      PT.partition_number", 1)
    columns, rows = base.table(cursor, "SELECT\n      PT.partition_number" + catalog)
    base.write_csv(output / "partition_rows.csv", columns, rows)
    runs, result_totals = [], {}
    session_id = cursor.execute("SELECT @@SPID").fetchone()[0]
    for name, end in (("january", 20250201), ("first_quarter", 20250401), ("full_year", 20260101)):
        query = diagnostic.replace("$(FromDateKey)", "20250101").replace("$(ToDateKey)", str(end))
        digest = None
        for number in range(4):
            before = base.snapshot(monitor, session_id)
            started = time.perf_counter()
            _, rows = base.table(cursor, query)
            elapsed = (time.perf_counter() - started) * 1000
            after = base.snapshot(monitor, session_id)
            current = base.result_hash(rows)
            if digest is not None and digest != current:
                raise ValueError(f"{name} changed between diagnostic runs.")
            digest = current
            runs.append((name, number, "warmup" if number == 0 else "measured", round(elapsed, 3),
                         *(b - a for a, b in zip(before, after)), rows[0][0], str(rows[0][1]), digest))
        result_totals[name] = {"payments": rows[0][0], "total_usd": str(rows[0][1]), "sha256": digest}
        actual_plan(cursor, name, query, output, digest)
    base.write_csv(output / "diagnostic_runs.csv", (
        "range", "pass_number", "phase", "elapsed_ms", "sql_cpu_ms", "logical_reads",
        "reads", "writes", "payment_count", "total_usd", "result_sha256",
    ), runs)
    base.write_json(output / "diagnostic_totals.json", result_totals)


def run_stage(stage, queries):
    output = OUTPUT / stage
    complete = output / "complete.json"
    if complete.exists():
        print(f"[SKIP] {stage} is complete.", flush=True)
        return
    output.mkdir(exist_ok=True)
    print(f"[STAGE] {stage}", flush=True)
    with (
        closing(connect()) as conn,
        closing(conn.cursor()) as cursor,
        closing(connect(5)) as stats,
        closing(stats.cursor()) as monitor,
    ):
        cursor.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000; SET DEADLOCK_PRIORITY LOW;")
        with resource_monitor(cursor, stage):
            verify_lab(cursor)
            prepare_layout(cursor, stage)
            base.inspect_indexes(cursor, output)
            if not (output / "baseline_summary.csv").exists():
                base.preflight(cursor, queries, output, 900, 3)
                config_file = output / "benchmark_config.json"
                config = json.loads(config_file.read_text())
                config["database"] = LAB
                base.write_json(config_file, config)
                benchmark(cursor, monitor, queries, output)
            references = {name: read_result(output, name) for name in queries}
            comparison = {
                name: equivalent(monitor, name, read_result(OUTPUT / "baseline", name), rows)
                for name, rows in references.items()
            }
            if not all(comparison.values()):
                raise ValueError(f"{stage} returned different results from the lab baseline.")
            measured_hashes = {
                name: sorted({r["result_sha256"] for r in load_csv(output / "baseline_runs.csv")
                              if r["query_id"] == name})
                for name in queries
            }
            for name, sql in queries.items():
                actual_plan(cursor, name, sql, output, references[name], monitor)

            if stage.startswith("partition"):
                diagnostics(cursor, monitor, output)
            if stage == "columnstore":
                columns, rows = base.table(cursor, """
                    SELECT partition_number, row_group_id, state_desc, total_rows, deleted_rows, size_in_bytes
                    FROM sys.dm_db_column_store_row_group_physical_stats
                    WHERE object_id = OBJECT_ID('dw.FactPayment')
                    ORDER BY partition_number, row_group_id
                """)
                base.write_csv(output / "columnstore_rowgroups.csv", columns, rows)
            columns, rows = base.table(cursor, """
                SELECT IX.name AS IndexName, SUM(PT.used_page_count)/128.0 AS UsedMiB
                FROM sys.dm_db_partition_stats AS PT
                INNER JOIN sys.indexes AS IX ON IX.object_id=PT.object_id AND IX.index_id=PT.index_id
                WHERE PT.object_id=OBJECT_ID('dw.FactPayment')
                GROUP BY IX.name ORDER BY IX.name
            """)
            base.write_csv(output / "fact_index_space.csv", columns, rows)
    base.write_json(complete, {"stage": stage, "completed_utc": datetime.now(timezone.utc).isoformat(),
                               "result_hashes": measured_hashes, "equivalent_to_baseline": comparison})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", choices=STAGES, default="partitioned")
    parser.add_argument("--partition-diagnostics-only", action="store_true")
    parser.add_argument("--partition-safe-core", action="store_true")
    args = parser.parse_args()
    queries = {f"Q{i}": sql for i, sql in enumerate(base.batches("olap_queries.sql"), 1)}
    prior = json.loads((base.ROOT / "reports/olap_report_baseline/benchmark_config.json").read_text())
    if {name: hashlib.sha256(sql.encode()).hexdigest() for name, sql in queries.items()} != prior["query_sha256"]:
        raise ValueError("The original OLAP workload has changed.")
    OUTPUT.mkdir(exist_ok=True)
    if args.partition_safe_core:
        if not (OUTPUT / "partitioned/diagnostic_totals.json").exists():
            raise RuntimeError("Verify that the partitioned diagnostics completed first.")
        run_safe_partition_core(queries)
        return
    if args.partition_diagnostics_only:
        output = OUTPUT / "partitioned"
        if not (OUTPUT / "partition_control/complete.json").exists() or not output.is_dir():
            raise RuntimeError("The control and partitioned layouts must be prepared.")
        with (
            closing(connect()) as conn,
            closing(conn.cursor()) as cursor,
            closing(connect(5)) as stats,
            closing(stats.cursor()) as monitor,
        ):
            cursor.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000; SET DEADLOCK_PRIORITY LOW;")
            if not cursor.execute(
                "SELECT COUNT(*) FROM sys.indexes AS IX INNER JOIN sys.partition_schemes AS PS "
                "ON IX.data_space_id=PS.data_space_id WHERE IX.object_id=OBJECT_ID('dw.FactPayment') AND IX.index_id=1"
            ).fetchone()[0]:
                raise RuntimeError("The fact table is not partitioned.")
            with resource_monitor(cursor, "partitioned_diagnostics"):
                diagnostics(cursor, monitor, output)
        return
    for stage in STAGES[:STAGES.index(args.through) + 1]:
        run_stage(stage, queries)


if __name__ == "__main__":
    main()
