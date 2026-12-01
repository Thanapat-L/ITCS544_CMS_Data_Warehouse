"""Summarize completed OLAP lab stages and their actual plan evidence."""

import csv
import json
from pathlib import Path
from statistics import median
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "reports/olap_optimization_full"
STAGES = ("baseline", "columnstore", "rowstore", "partition_control", "partitioned")
LABELS = ("Lab baseline", "Columnstore", "Rowstore", "Partition control", "Monthly partitions")
NS = {"s": "http://schemas.microsoft.com/sqlserver/2004/07/showplan"}


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(name, rows):
    if not rows:
        return
    with (OUTPUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def plan_evidence(stage, path):
    plan = ET.parse(path)
    evidence = []
    for op in plan.findall(".//s:RelOp", NS):
        summary = op.find("./*/s:RunTimePartitionSummary/s:PartitionsAccessed", NS)
        if summary is None:
            summary = op.find("./s:RunTimePartitionSummary/s:PartitionsAccessed", NS)
        for obj in op.findall("./*/s:Object", NS):
            evidence.append({
                "stage": stage, "query": path.stem.removesuffix("_actual"),
                "operator": op.get("PhysicalOp"), "table": obj.get("Table"),
                "index": obj.get("Index"), "storage": obj.get("Storage"),
                "actual_modes": ",".join(sorted({
                    node.get("ActualExecutionMode") for node in
                    op.findall("./s:RunTimeInformation/s:RunTimeCountersPerThread", NS)
                    if node.get("ActualExecutionMode")
                })),
                "partitions_accessed": summary.get("PartitionCount") if summary is not None else None,
                "partition_ranges": ",".join(
                    f"{item.get('Start')}-{item.get('End')}"
                    for item in summary.findall("s:PartitionRange", NS)
                ) if summary is not None else None,
            })
    return evidence


def reduction(reference, variant):
    return round(100 * (reference - variant) / reference, 3) if reference else None


def compare(stages):
    rows, plans, diagnostic_rows = [], [], []
    data, hashes, equivalents = {}, {}, {}
    for stage in stages:
        folder = OUTPUT / stage
        complete = (folder / "complete.json").exists()
        summary_file = "baseline_summary.csv" if complete else "partial_summary.csv"
        data[stage] = {r["query_id"]: r for r in read_csv(folder / summary_file)}
        hashes[stage] = {}
        for row in read_csv(folder / "baseline_runs.csv"):
            hashes[stage].setdefault(row["query_id"], set()).add(row["result_sha256"])
        if complete:
            equivalents[stage] = json.loads((folder / "complete.json").read_text()).get(
                "equivalent_to_baseline", {},
            )
        else:
            equivalents[stage] = json.loads((folder / "partial_validation.json").read_text())
        for path in sorted(folder.glob("*_actual.sqlplan")):
            plans.extend(plan_evidence(stage, path))
    for stage in stages:
        reference = "partition_control" if stage == "partitioned" else "baseline"
        for query, result in data[stage].items():
            elapsed = float(result["median_elapsed_ms"])
            reads = int(result["median_logical_reads"])
            control = data[reference][query]
            rows.append({
                "stage": stage, "query": query, "reference": reference,
                "median_elapsed_ms": elapsed, "median_logical_reads": reads,
                "elapsed_reduction_pct": reduction(float(control["median_elapsed_ms"]), elapsed),
                "logical_read_reduction_pct": reduction(int(control["median_logical_reads"]), reads),
                "result_hash_matches": hashes[stage][query] == hashes["baseline"][query],
                "result_equivalent_under_sql_collation": equivalents[stage].get(query, stage == "baseline"),
            })
    for stage in ("partition_control", "partitioned"):
        folder = OUTPUT / stage
        path = folder / "diagnostic_runs.csv"
        if path.exists():
            if stage not in stages:
                for name in ("january", "first_quarter", "full_year"):
                    plans.extend(plan_evidence(stage, folder / f"{name}_actual.sqlplan"))
            diag = read_csv(path)
            for name in ("january", "first_quarter", "full_year"):
                trials = [r for r in diag if r["range"] == name and r["phase"] == "measured"]
                diagnostic_rows.append({
                    "stage": stage, "range": name,
                    "median_elapsed_ms": median(float(r["elapsed_ms"]) for r in trials),
                    "median_logical_reads": median(int(r["logical_reads"]) for r in trials),
                    "payment_count": trials[0]["payment_count"], "total_usd": trials[0]["total_usd"],
                    "result_sha256": trials[0]["result_sha256"],
                })
    controls = {row["range"]: row for row in diagnostic_rows if row["stage"] == "partition_control"}
    for row in diagnostic_rows:
        ref = controls[row["range"]]
        if row["result_sha256"] != ref["result_sha256"]:
            raise ValueError(f"Date diagnostics disagreed for {row['range']}.")
        for key in ("median_elapsed_ms", "median_logical_reads"):
            row[f"{key}_reduction_pct"] = reduction(ref[key], row[key])
    write_csv("comparison.csv", rows)
    write_csv("actual_plan_access.csv", plans)
    write_csv("partition_diagnostic_comparison.csv", diagnostic_rows)
    return rows


def plot(rows, metric, ylabel):
    frame = pd.DataFrame(rows)
    order = [stage for stage in STAGES if stage in set(frame["stage"])]
    wide = frame.pivot(index="query", columns="stage", values=metric)[order]
    wide.columns = [
        "Monthly partitions (Q5 pending)" if stage == "partitioned" and pd.isna(wide.loc["Q5", stage])
        else LABELS[STAGES.index(stage)] for stage in order
    ]
    axis = wide.plot.bar(figsize=(10, 5), width=0.82, rot=0, color=[
        "#374151", "#0e7490", "#288464", "#a45c14", "#704db1",
    ][:len(order)])
    axis.set_ylabel(ylabel)
    axis.set_xlabel("OLAP query")
    axis.grid(axis="y", alpha=0.2)
    axis.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3, frameon=False)
    axis.figure.savefig(OUTPUT / f"{metric}.png", dpi=180, bbox_inches="tight")
    plt.close(axis.figure)


def main():
    stages = [stage for stage in STAGES if (OUTPUT / stage / "complete.json").exists()]
    if "partitioned" not in stages and (OUTPUT / "partitioned/partial_summary.csv").exists():
        stages.append("partitioned")
    if "baseline" not in stages:
        raise SystemExit("The lab baseline has not completed.")
    rows = compare(stages)
    plot(rows, "median_elapsed_ms", "Median elapsed time (ms)")
    plot(rows, "median_logical_reads", "Median logical reads")


if __name__ == "__main__":
    main()
