"""Inspect the warehouse and run read-only OLAP baseline measurements."""

import argparse
from contextlib import closing
import csv
import ctypes
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import time
import xml.etree.ElementTree as ET

import pyodbc


ROOT = Path(__file__).resolve().parent.parent
HISTORICAL_MS = [2717.216, 980.942, 4468.054, 2507.370, 3594.752]
SHOWPLAN = {"plan": "http://schemas.microsoft.com/sqlserver/2004/07/showplan"}
GIB = 1024 ** 3


def connect():
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=ITCS544_CMS_DW;Trusted_Connection=yes;Encrypt=yes;"
        "TrustServerCertificate=yes;APP=ITCS544 OLAP Baseline;",
        autocommit=True, timeout=5,
    )


def batches(filename):
    sql = (ROOT / "warehouse" / filename).read_text(encoding="utf-8")
    return [batch.strip() for batch in re.split(r"(?im)^\s*GO\s*$", sql) if batch.strip()]


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def table(cursor, sql, *params):
    cursor.execute(sql, *params)
    return [column[0] for column in cursor.description], cursor.fetchall()


def inspect_indexes(cursor, output):
    filenames = ("warehouse_indexes.csv", "partition_schemes.csv")
    for name, sql in zip(filenames, batches("inspect_indexes.sql"), strict=True):
        columns, rows = table(cursor, sql)
        write_csv(output / name, columns, rows)
        if name == filenames[0]:
            keys = {(row.TableName, row.IndexID): (row.IndexName, row.IndexType) for row in rows}
            print(f"[INDEXES] {len(keys)} warehouse indexes", flush=True)
            for (table_name, _), (index_name, index_type) in keys.items():
                print(f"  {table_name}: {index_name} ({index_type})", flush=True)
            bridge_slot_unique = any(
                row.TableName == "BridgePaymentProduct" and row.IsUnique and not row.IsDisabled
                and row.KeyOrdinal == 2 and row.ColumnName == "ProductPosition"
                and any(other.TableName == row.TableName and other.IndexID == row.IndexID
                        and other.KeyOrdinal == 1 and other.ColumnName == "PaymentKey"
                        for other in rows)
                and not any(other.TableName == row.TableName and other.IndexID == row.IndexID
                            and other.KeyOrdinal > 2 for other in rows)
                for row in rows
            )
            if not bridge_slot_unique:
                raise RuntimeError("Q5 requires a unique payment/product-slot key.")
        else:
            print(f"[PARTITIONS] {len(rows)} partition schemes", flush=True)


def memory_status():
    memory = (ctypes.c_ulonglong * 8)()
    memory[0] = ctypes.sizeof(memory)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise OSError("Unable to read Windows memory availability.")
    return memory[1] / GIB, memory[2] / GIB


def preflight(cursor, queries, output, timeout, repetitions):
    total_ram, available_ram = memory_status()
    version, edition, compatibility = cursor.execute(
        "SELECT CONVERT(VARCHAR(40), SERVERPROPERTY('ProductVersion')), "
        "CONVERT(VARCHAR(100), SERVERPROPERTY('Edition')), compatibility_level "
        "FROM sys.databases WHERE database_id = DB_ID()"
    ).fetchone()
    active_requests = cursor.execute(
        "SELECT COUNT(*) FROM sys.dm_exec_requests "
        "WHERE session_id > 50 AND session_id <> @@SPID AND database_id = DB_ID()"
    ).fetchone()[0]
    volumes = [
        row[0] for row in cursor.execute(
            "SELECT DISTINCT LEFT(physical_name, 3) FROM sys.master_files WHERE database_id = 2"
        )
    ]
    tempdb_free_mib = cursor.execute(
        "SELECT SUM(unallocated_extent_page_count) / 128.0 "
        "FROM tempdb.sys.dm_db_file_space_usage"
    ).fetchone()[0]
    tempdb_disk = {volume: shutil.disk_usage(volume).free / GIB for volume in volumes}
    output_disk = shutil.disk_usage(output).free / GIB
    plans = []
    cursor.execute("SET SHOWPLAN_XML ON")
    try:
        for name, sql in queries.items():
            xml = cursor.execute(sql).fetchone()[0]
            (output / f"{name}_estimated.sqlplan").write_bytes(xml.encode("utf-16"))
            plan = ET.fromstring(xml)
            statement = plan.find(".//plan:StmtSimple", SHOWPLAN)
            grant = plan.find(".//plan:MemoryGrantInfo", SHOWPLAN)
            operators = plan.findall(".//plan:RelOp", SHOWPLAN)
            plans.append({
                "query_id": name,
                "estimated_cost": float(statement.get("StatementSubTreeCost")),
                "estimated_output_rows": float(statement.get("StatementEstRows")),
                "serial_desired_memory_kib": int(grant.get("SerialDesiredMemory", "0")) if grant is not None else 0,
                "access_operators": [
                    {"operator": op.get("PhysicalOp"), "table": obj.get("Table"),
                     "index": obj.get("Index"), "estimated_rows_read": op.get("EstimatedRowsRead")}
                    for op in operators for obj in op.findall("./*/plan:Object", SHOWPLAN)
                ],
            })
    finally:
        cursor.execute("SET SHOWPLAN_XML OFF")

    largest_grant_gib = max(p["serial_desired_memory_kib"] for p in plans) / 1024 ** 2
    config = {
        "platform": platform.platform(), "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(), "pyodbc": pyodbc.version,
        "sql_server_version": version, "sql_server_edition": edition,
        "compatibility_level": compatibility, "database": "ITCS544_CMS_DW",
        "available_ram_gib": available_ram, "total_ram_gib": total_ram,
        "output_free_gib": output_disk, "tempdb_disk_free_gib": tempdb_disk,
        "tempdb_unallocated_mib": float(tempdb_free_mib),
        "other_active_warehouse_requests": active_requests,
        "plans": plans, "query_timeout_seconds": timeout, "lock_timeout_ms": 2000,
        "maxdop": 2, "warmups_per_query": 1, "timed_runs_per_query": repetitions,
        "cache_policy": "Warm-up pass, no cache flush, then rotate query order.",
        "elapsed_clock": "Client monotonic clock, from execute through fetching all rows.",
        "sql_statistics": "Deltas in benchmark session CPU, logical reads, reads and writes. "
                          "Includes statement completion and excludes the separate monitor queries.",
        "query_sha256": {name: hashlib.sha256(sql.encode()).hexdigest() for name, sql in queries.items()},
    }
    write_json(output / "benchmark_config.json", config)
    print(f"[PREFLIGHT] {available_ram:.2f} GiB RAM available, {output_disk:.2f} GiB output disk free, "
          f"tempdb volumes {tempdb_disk}, largest serial plan grant {largest_grant_gib:.3f} GiB, "
          f"{active_requests} other warehouse requests", flush=True)
    if (available_ram < max(4, 2 * largest_grant_gib) or output_disk < 2
            or not tempdb_disk or min(tempdb_disk.values()) < 10 or active_requests):
        raise RuntimeError("Resource or warehouse-idle preflight did not pass. See benchmark_config.json.")


def snapshot(cursor, session_id):
    row = cursor.execute(
        "SELECT cpu_time, logical_reads, reads, writes "
        "FROM sys.dm_exec_sessions WHERE session_id = ?", session_id,
    ).fetchone()
    if row is None:
        raise RuntimeError("Benchmark session is unavailable to the statistics monitor.")
    return tuple(row)


def result_hash(rows):
    result = json.dumps([tuple(row) for row in rows], default=str, ensure_ascii=False)
    return hashlib.sha256(result.encode()).hexdigest()


def validate_results(results, output):
    report = json.loads((ROOT / "reports/full_etl_result.json").read_text(encoding="utf-8"))
    facts = report["tables"]["dw_fact"]
    dollars = Decimal(report["quality"]["staged_amount_usd"])
    monthly = results["Q2"]
    if (not monthly or sum(row[2] for row in monthly) != facts
            or sum(row[3] for row in monthly) != dollars):
        raise ValueError("Q2 monthly totals did not reconcile.")
    if monthly[0][4] is not None or any(
        current[4] != current[3] - previous[3]
        for previous, current in zip(monthly, monthly[1:])
    ):
        raise ValueError("Q2 monthly changes did not reconcile.")
    if not results["Q3"] or any(not 1 <= row[4] <= 3 for row in results["Q3"]):
        raise ValueError("Q3 returned an invalid specialty rank.")
    grand_totals = [row for row in results["Q4"] if tuple(row[:2]) == ("[All States]", "[All Companies]")]
    if len(grand_totals) != 1 or tuple(grand_totals[0][2:]) != (facts, dollars):
        raise ValueError("Q4 grand total did not reconcile.")
    for query, limit in (("Q1", 20), ("Q3", 30), ("Q4", 30), ("Q5", 20)):
        if not 0 < len(results[query]) <= limit:
            raise ValueError(f"{query} returned an invalid number of rows.")
    for query in ("Q1", "Q4", "Q5"):
        amounts = [row[-1] for row in results[query]]
        if amounts != sorted(amounts, reverse=True):
            raise ValueError(f"{query} is not sorted by descending payment total.")
    write_json(output / "result_validation.json", {
        "reconciled_queries": ["Q2", "Q4"], "payment_count": facts, "total_usd": str(dollars),
        "result_rows": {query: len(rows) for query, rows in results.items()},
        "q5_top_20_slot_1_payments": sum(row[1] for row in results["Q5"]),
    })


def benchmark(cursor, monitor, queries, output, repetitions):
    session_id = cursor.execute("SELECT @@SPID").fetchone()[0]
    results, hashes, timings = {}, {}, []
    names = list(queries)
    columns = ["query_id", "pass_number", "phase", "elapsed_ms", "sql_cpu_ms",
               "logical_reads", "reads", "writes", "result_rows", "result_sha256"]
    with (output / "baseline_runs.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for number in range(repetitions + 1):
            order = names if number == 0 else names[(number - 1) % len(names):] + names[:(number - 1) % len(names)]
            for name in order:
                before = snapshot(monitor, session_id)
                start = time.perf_counter()
                headers, rows = table(cursor, queries[name])
                elapsed = (time.perf_counter() - start) * 1000
                after = snapshot(monitor, session_id)
                digest = result_hash(rows)
                if number == 0:
                    results[name], hashes[name] = rows, digest
                    write_csv(output / f"{name}_result.csv", headers, rows)
                elif digest != hashes[name]:
                    raise ValueError(f"{name} result changed between runs.")
                entry = (name, number, "warmup" if number == 0 else "measured", round(elapsed, 3),
                         *(b - a for a, b in zip(before, after)), len(rows), digest)
                writer.writerow(entry)
                stream.flush()
                timings.append(entry)
                print(f"[{entry[2]} {number}] {name}: {elapsed:.3f} ms, {len(rows)} rows", flush=True)

    validate_results(results, output)
    summarize_runs(output, timings)


def summarize_runs(output, timings):
    summary = []
    for i, historical in enumerate(HISTORICAL_MS, 1):
        name = f"Q{i}"
        runs = [row for row in timings if row[0] == name and row[2] == "measured"]
        elapsed = [row[3] for row in runs]
        measured = median(elapsed)
        summary.append((name, len(runs), measured, min(elapsed), max(elapsed),
                        *(median(row[i] for row in runs) for i in range(4, 8)),
                        historical, round(measured - historical, 3), runs[0][8]))
    write_csv(output / "baseline_summary.csv", [
        "query_id", "measured_runs", "median_elapsed_ms", "min_elapsed_ms", "max_elapsed_ms",
        "median_sql_cpu_ms", "median_logical_reads", "median_reads", "median_writes",
        "historical_median_ms", "difference_ms", "result_rows",
    ], summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New report directory.")
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--query-timeout", type=int, default=90)
    parser.add_argument("--run", action="store_true", help="Execute the workload after preflight.")
    args = parser.parse_args()
    if args.output.exists() or not 3 <= args.repetitions <= 10 or args.query_timeout < 1:
        parser.error("Use a new output directory, 3–10 repetitions, and a positive timeout.")
    args.output.mkdir(parents=True)
    queries = {f"Q{i}": sql for i, sql in enumerate(batches("olap_queries.sql"), 1)}
    if len(queries) != len(HISTORICAL_MS):
        raise ValueError("Expected five OLAP query batches.")
    with closing(connect()) as conn, closing(conn.cursor()) as cursor:
        conn.timeout = args.query_timeout
        cursor.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000; SET DEADLOCK_PRIORITY LOW;")
        inspect_indexes(cursor, args.output)
        preflight(cursor, queries, args.output, args.query_timeout, args.repetitions)
        if args.run:
            with closing(connect()) as stats_conn, closing(stats_conn.cursor()) as monitor:
                stats_conn.timeout = 5
                benchmark(cursor, monitor, queries, args.output, args.repetitions)


if __name__ == "__main__":
    main()
