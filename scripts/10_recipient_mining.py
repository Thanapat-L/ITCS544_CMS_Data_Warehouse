"""Extract and validate recipient features, then optionally run mining experiments."""

import argparse
from contextlib import closing
from decimal import Decimal
from itertools import combinations
import json
from pathlib import Path
import platform
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pyodbc
import sklearn
from sklearn.cluster import MiniBatchKMeans
from sklearn.ensemble import IsolationForest
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits


ROOT = Path(__file__).resolve().parent.parent
FEATURES = [
    "PaymentCount", "TotalPaymentUSD", "AveragePaymentUSD", "MaximumPaymentUSD",
    "DistinctCompanyCount", "DistinctPaymentNatureCount",
]
COUNTS = ["DistinctCompanyCount", "DistinctPaymentNatureCount"]
SEED = 544
SEEDS = (544, 545, 546)
CLUSTERS = range(2, 9)
SILHOUETTE_ROWS = 2000
CONTAMINATION = 0.10
ORIGINAL_DATABASE = "ITCS544_CMS_DW"


def extract_features(max_payment_key, timeout, database=ORIGINAL_DATABASE):
    connection_string = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={database};Trusted_Connection=yes;Encrypt=yes;"
        "TrustServerCertificate=yes;"
    )
    start = time.perf_counter()
    with closing(pyodbc.connect(connection_string, autocommit=True, timeout=10)) as conn:
        conn.timeout = timeout
        with closing(conn.cursor()) as cur:
            cur.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000;")
            sql = (ROOT / "warehouse/recipient_features.sql").read_text(encoding="utf-8")
            cur.execute(sql, max_payment_key)
            columns = [column[0] for column in cur.description]
            features = pd.DataFrame.from_records(map(tuple, cur), columns=columns)
            extract_seconds = time.perf_counter() - start

            full_reference = None
            spot = None
            if max_payment_key is None:
                full_reference = full_validation_reference(cur, database)
                payments = full_reference["fact_rows"]
                recipients = full_reference["dimension_rows"]
                total = Decimal(full_reference["recorded_staged_usd"])
                unmatched = int(features.loc[features["RecipientKeyType"].isna(), "PaymentCount"].sum())
            else:
                sql = (ROOT / "warehouse/validate_recipient_features.sql").read_text(encoding="utf-8")
                cur.execute(sql, max_payment_key)
                payments, recipients, total, unmatched, *spot = cur.fetchone()

    nulls = features.isna().sum()
    duplicates = int(features["RecipientKey"].duplicated().sum())
    if features.empty or duplicates or nulls[["RecipientKey", "RecipientKeyType", *FEATURES]].any():
        raise ValueError("Expected unique recipient keys and complete numeric features.")
    if unmatched or len(features) != recipients or int(features["PaymentCount"].sum()) != payments:
        raise ValueError("Feature row or payment counts differ from the fact-side validation.")
    if sum(features["TotalPaymentUSD"], Decimal("0")) != total:
        raise ValueError("Feature USD total differs from the fact-side total.")

    numeric = features[FEATURES].to_numpy(dtype=float)
    if not np.isfinite(numeric).all():
        raise ValueError("Feature values must be finite.")
    average = features["TotalPaymentUSD"] / features["PaymentCount"]
    average_difference = (average - features["AveragePaymentUSD"]).abs()
    if (average_difference > Decimal("0.000001")).any():
        raise ValueError("Mean payment does not reconcile to total USD divided by count.")
    if (features["AveragePaymentUSD"] > features["MaximumPaymentUSD"]).any():
        raise ValueError("Mean payment exceeds maximum payment.")
    if (features[COUNTS] < 1).any().any() or features[COUNTS].gt(features["PaymentCount"], axis=0).any().any():
        raise ValueError("Distinct counts must be between one and the payment count.")
    if spot is not None:
        extracted = features.loc[features["RecipientKey"].eq(spot[0]), FEATURES].iloc[0]
        if tuple(extracted) != tuple(spot)[1:]:
            raise ValueError("Independent recipient calculation differs from the extraction.")
    summary = {
        "max_payment_key": max_payment_key,
        "recipient_rows": len(features),
        "fact_payment_rows": payments,
        "total_payment_usd": str(total),
        "unmatched_payments": unmatched,
        "duplicate_recipients": duplicates,
        "null_counts": {key: int(value) for key, value in nulls.items()},
        "recipient_key_types": features["RecipientKeyType"].value_counts().to_dict(),
        "extract_seconds": extract_seconds,
        "extract_recipient_rows_per_second": len(features) / extract_seconds,
        "extract_payments_per_second": payments / extract_seconds,
    }
    if full_reference is not None:
        summary["full_validation_reference"] = full_reference
    else:
        summary["independent_recipient_check"] = dict(zip(FEATURES, map(str, spot[1:])))
    return features.sort_values("RecipientKey").reset_index(drop=True), summary


def full_validation_reference(cur, database=ORIGINAL_DATABASE):
    sql = (ROOT / "warehouse/validate_full_recipient_features.sql").read_text(encoding="utf-8")
    row = cur.execute(sql).fetchone()
    if row is None:
        raise ValueError("No successful full warehouse reconciliation was found.")
    fact_rows, dimension_rows, run_id, accepted, staged, reconciled, trusted = row
    report_name = "full_etl_result.json" if database == ORIGINAL_DATABASE else f"full_etl_result_{database.lower()}.json"
    report = json.loads((ROOT / "reports" / report_name).read_text(encoding="utf-8"))
    source = json.loads((ROOT / "reports/raw_preclean_full.json").read_text(encoding="utf-8"))
    raw = source["general_payments"]
    if (trusted != 1 or run_id != report["dw_etl_run_id"]
            or not fact_rows == accepted == staged == reconciled
            == report["tables"]["dw_fact"] == raw["payment_rows"]
            or Decimal(report["quality"]["staged_amount_usd"]) != Decimal(raw["amount_total_usd"])):
        raise ValueError("Warehouse catalog, ETL audit and saved source totals disagree.")
    return {"fact_rows": fact_rows, "dimension_rows": dimension_rows,
            "warehouse_run_id": run_id, "trusted_recipient_foreign_keys": trusted,
            "recorded_staged_usd": report["quality"]["staged_amount_usd"]}


def signed_log(values):
    return np.sign(values) * np.log1p(np.abs(values))


def inverse_signed_log(values):
    return np.sign(values) * np.expm1(np.abs(values))


def run_clustering(matrix, scaler, output, measure):
    sample = np.random.default_rng(SEED).choice(
        len(matrix), size=min(SILHOUETTE_ROWS, len(matrix)), replace=False,
    )
    rows = []
    stability = []
    best = None
    for k in CLUSTERS:
        print(f"[K-MEANS] k={k}", flush=True)
        predictions = []
        for seed in SEEDS:
            model = MiniBatchKMeans(n_clusters=k, random_state=seed, batch_size=4096, n_init=3)
            measure(f"kmeans_fit_k{k}_seed{seed}", len(matrix), model.fit, matrix)
            labels = measure(f"kmeans_predict_k{k}_seed{seed}", len(matrix), model.predict, matrix)
            evaluation_labels = labels[sample]
            score = (
                measure(f"silhouette_k{k}_seed{seed}", len(sample),
                        silhouette_score, matrix[sample], evaluation_labels)
                if 2 <= len(np.unique(evaluation_labels)) < len(sample) else np.nan
            )
            rows.append({"k": k, "seed": seed, "inertia": model.inertia_, "silhouette": score})
            predictions.append(labels)
            if np.isfinite(score) and (best is None or score > best[0]):
                best = (score, k, seed, labels, model.cluster_centers_)
        for (seed_a, labels_a), (seed_b, labels_b) in combinations(zip(SEEDS, predictions), 2):
            stability.append({
                "k": k, "seed_a": seed_a, "seed_b": seed_b,
                "adjusted_rand_index": adjusted_rand_score(labels_a, labels_b),
            })

    trials = pd.DataFrame(rows)
    trials.to_csv(output / "kmeans_trials.csv", index=False)
    pd.DataFrame(stability).to_csv(output / "cluster_stability.csv", index=False)
    for metric in ["inertia", "silhouette"]:
        grouped = trials.groupby("k")[metric]
        axis = grouped.mean().plot(marker="o", ylabel=metric.capitalize(), xlabel="Clusters (k)")
        axis.figure.savefig(output / f"kmeans_{metric}.png", dpi=150, bbox_inches="tight")
        plt.close(axis.figure)
    if best is None:
        raise ValueError("No clustering trial produced a defined silhouette score.")
    score, k, seed, labels, centers = best
    centroids = pd.DataFrame(inverse_signed_log(scaler.inverse_transform(centers)), columns=FEATURES)
    centroids.index.name = "Cluster"
    centroids.insert(0, "Recipients", np.bincount(labels, minlength=k))
    centroids.to_csv(output / "cluster_centroids.csv")
    return labels, score, k, seed, trials


def run_anomalies(matrix, total, output, measure):
    print("[ANOMALIES] Isolation Forest, IQR and Z-score", flush=True)
    model = IsolationForest(n_estimators=100, max_samples=256, contamination=CONTAMINATION,
                            random_state=SEED, n_jobs=1)
    measure("isolation_forest_fit", len(matrix), model.fit, matrix)
    scores = measure("isolation_forest_score", len(matrix), model.decision_function, matrix)
    start = time.perf_counter()
    q1, q3 = np.quantile(total, [0.25, 0.75])
    iqr = q3 - q1
    iqr_low, iqr_high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    iqr_flags = (total < iqr_low) | (total > iqr_high)
    measure("iqr", len(total), time.perf_counter, started_at=start)
    start = time.perf_counter()
    mean, std = total.mean(), total.std()
    z_scores = (total - mean) / std if std else np.zeros(len(total))
    z_flags = np.abs(z_scores) > 3
    measure("z_score", len(total), time.perf_counter, started_at=start)
    flags = {"IsolationForest": scores < 0, "IQR": iqr_flags, "ZScore": z_flags}
    summary = pd.DataFrame([
        {"method": name, "flagged": int(flag.sum()), "fraction": flag.mean()}
        for name, flag in flags.items()
    ])
    summary.to_csv(output / "anomaly_summary.csv", index=False)
    overlaps = []
    for (name_a, a), (name_b, b) in combinations(flags.items(), 2):
        intersection, union = int((a & b).sum()), int((a | b).sum())
        overlaps.append({"method_a": name_a, "method_b": name_b, "intersection": intersection,
                         "union": union, "jaccard": intersection / union if union else None})
    pd.DataFrame(overlaps).to_csv(output / "anomaly_overlap.csv", index=False)
    axis = summary.plot.bar(x="method", y="fraction", legend=False, rot=0, ylabel="Fraction flagged")
    axis.figure.savefig(output / "anomaly_comparison.png", dpi=150, bbox_inches="tight")
    plt.close(axis.figure)
    thresholds = {"iqr_low_usd": iqr_low, "iqr_high_usd": iqr_high,
                  "z_mean_usd": mean, "z_population_std_usd": std, "z_absolute_cutoff": 3}
    return flags, scores, thresholds


def run_experiments(features, output):
    if len(features) <= max(CLUSTERS):
        raise ValueError("Use a preview with at least nine eligible recipients.")
    timings = []

    def measure(stage, rows, operation, *args, started_at=None):
        start = time.perf_counter() if started_at is None else started_at
        result = operation(*args)
        seconds = time.perf_counter() - start
        timings.append({"stage": stage, "rows": rows, "seconds": seconds,
                        "rows_per_second": rows / seconds if seconds else None})
        return result

    scaler = StandardScaler()
    with threadpool_limits(limits=1):
        transformed = signed_log(features[FEATURES].to_numpy(dtype=float))
        matrix = measure("standard_scaling", len(features), scaler.fit_transform, transformed)
        labels, score, k, seed, trials = run_clustering(matrix, scaler, output, measure)
        flags, scores, thresholds = run_anomalies(
            matrix, features["TotalPaymentUSD"].to_numpy(dtype=float), output, measure,
        )
    pd.DataFrame(timings).to_csv(output / "model_timings.csv", index=False)
    results = features[["RecipientKey"]].assign(Cluster=labels, IsolationForestScore=scores, **flags)
    results.to_csv(output / "recipient_model_results.csv", index=False)
    pd.DataFrame(features[FEATURES].to_numpy(dtype=float), columns=FEATURES).assign(
        Cluster=labels
    ).groupby("Cluster").median().to_csv(
        output / "cluster_observed_medians.csv",
    )
    axes = pd.DataFrame(transformed, columns=FEATURES).hist(figsize=(10, 6), bins=30)
    figure = axes.ravel()[0].figure
    figure.supxlabel("Signed log1p feature value")
    figure.tight_layout()
    figure.savefig(output / "recipient_eda.png", dpi=150)
    plt.close(figure)
    k4 = trials.loc[trials["k"].eq(4), "silhouette"].dropna()
    return {
        "best_silhouette": score, "best_k": k, "best_seed": seed,
        "k4_mean_silhouette": float(k4.mean()) if len(k4) else None,
        "seeds": SEEDS, "k_values": list(CLUSTERS),
        "silhouette_sample_rows": min(len(features), SILHOUETTE_ROWS),
        "scaling": "signed log1p then StandardScaler",
        "anomaly_counts": {method: int(flag.sum()) for method, flag in flags.items()},
        "isolation_forest_contamination": CONTAMINATION,
        "model_parameters": {
            "mini_batch_kmeans": {"batch_size": 4096, "n_init": 3, "max_iter": 100,
                                  "max_no_improvement": 10, "reassignment_ratio": 0.01},
            "isolation_forest": {"seed": SEED, "n_estimators": 100, "max_samples": 256, "n_jobs": 1},
            "native_threads": 1,
        },
        "baseline_thresholds": thresholds,
        "historical_k4_silhouette": 0.1994, "historical_iqr_count": 133235,
        "historical_isolation_forest_count": 147952,
        "historical_comparison": "Descriptive only. Historical settings and population are unavailable.",
    }


def main():
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--max-payment-key", type=int, help="Preview uses facts up to this key.")
    scope.add_argument("--full", action="store_true", help="Scan the full fact table after approval.")
    parser.add_argument("--experiments", action="store_true", help="Also fit and evaluate models.")
    parser.add_argument("--query-timeout", type=int, default=30)
    parser.add_argument("--database", choices=(ORIGINAL_DATABASE, "ITCS544_CMS_DEV", "ITCS544_CMS_TEST"),
                        default=ORIGINAL_DATABASE)
    parser.add_argument("--output", type=Path, required=True, help="New output directory.")
    args = parser.parse_args()
    if args.database == "ITCS544_CMS_TEST" and args.full:
        parser.error("Use --max-payment-key for the isolated test fixture.")
    if not args.full and not 1 <= args.max_payment_key <= 100_000:
        parser.error("--max-payment-key must be between 1 and 100000.")
    if args.query_timeout < 1 or args.output.exists():
        parser.error("Use a positive query timeout and a new output directory.")
    print("[EXTRACT] Aggregating payments in SQL Server", flush=True)
    features, summary = extract_features(args.max_payment_key, args.query_timeout, args.database)
    summary["database"] = args.database
    args.output.mkdir(parents=True)
    features.to_csv(args.output / "recipient_features.csv", index=False)
    summary["scope"] = "all facts" if args.full else "payment-key prefix with partial histories"
    summary["runtime_environment"] = {
        "platform": platform.platform(), "python": platform.python_version(),
        "pandas": pd.__version__, "numpy": np.__version__, "sklearn": sklearn.__version__,
        "matplotlib": matplotlib.__version__, "pyodbc": pyodbc.version,
    }
    (args.output / "validation.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    if args.experiments:
        results = run_experiments(features, args.output)
        results["elapsed_seconds"] = time.perf_counter() - started
        results["end_to_end_recipients_per_second"] = len(features) / results["elapsed_seconds"]
        (args.output / "experiment_summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
