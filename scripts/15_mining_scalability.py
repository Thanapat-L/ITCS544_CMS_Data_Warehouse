"""Measure recipient-level mining on nested samples of the verified feature export."""

import argparse
import hashlib
from importlib import import_module
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd
from sklearn.cluster import MiniBatchKMeans
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

try:
    import psutil
except ImportError:
    psutil = None


def measure(values, model, score, process):
    started = time.perf_counter()
    matrix = StandardScaler().fit_transform(np.sign(values) * np.log1p(np.abs(values)))
    prepared = time.perf_counter()
    model.fit(matrix)
    trained = time.perf_counter()
    score(matrix)
    finished = time.perf_counter()
    total = finished - started
    return {
        "preprocess_seconds": prepared - started,
        "train_seconds": trained - prepared,
        "score_seconds": finished - trained,
        "total_seconds": total,
        "recipients_per_second": len(values) / total,
        "process_rss_mib_after_scoring": process.memory_info().rss / 2**20 if process else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", type=Path, default=Path("reports/mining_full/recipient_features.csv"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    mining = import_module("10_recipient_mining")
    frame = pd.read_csv(args.features, usecols=["RecipientKey", *mining.FEATURES])
    metadata = json.loads(args.features.with_name("validation.json").read_text(encoding="utf-8"))
    if len(frame) != metadata["recipient_rows"] or frame["RecipientKey"].isna().any() or not frame["RecipientKey"].is_unique:
        raise ValueError("Feature export does not match its verified recipient count and grain.")
    values = frame[mining.FEATURES].to_numpy(dtype=np.float64)
    if not np.isfinite(values).all() or len(values) < 500_000:
        raise ValueError("Expected the full verified recipient feature export.")
    permutation = np.random.default_rng(544).permutation(len(values))
    settings = {
        "MiniBatch K-Means": dict(n_clusters=2, random_state=545, n_init=3, batch_size=4096,
                                 max_iter=100, max_no_improvement=10, reassignment_ratio=0.01),
        "Isolation Forest": dict(n_estimators=100, max_samples=256, contamination=0.10,
                                 random_state=544, n_jobs=1),
    }
    process = psutil.Process() if psutil else None
    rows = []
    with threadpool_limits(limits=1):
        for count in (2048, 10_000, 100_000, 500_000, len(values)):
            batch = values[permutation[:count]]
            repetitions = range(1, 4) if count != 2048 else range(1)
            for repetition in repetitions:
                for name, model_type, score_name in (
                    ("MiniBatch K-Means", MiniBatchKMeans, "predict"),
                    ("Isolation Forest", IsolationForest, "decision_function"),
                ):
                    model = model_type(**settings[name])
                    result = measure(batch, model, getattr(model, score_name), process)
                    if count != 2048:
                        rows.append(dict(model=name, recipients=count, repetition=repetition, **result))
                        print(name, count, repetition, f"{result['total_seconds']:.3f}s", flush=True)
    args.output.mkdir(parents=True, exist_ok=False)
    results = pd.DataFrame(rows)
    results.to_csv(args.output / "scalability_results.csv", index=False)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    medians = results.groupby(["recipients", "model"], sort=True).total_seconds.median().unstack()
    axis = medians.plot(marker="o", xlabel="Training and scoring recipients", ylabel="Median model time (s)")
    axis.set_xscale("log")
    axis.grid(alpha=0.25)
    axis.figure.savefig(args.output / "scalability.png", dpi=175, bbox_inches="tight")
    plt.close(axis.figure)
    config = {"feature_export_sha256": hashlib.file_digest(args.features.open("rb"), "sha256").hexdigest(),
              "sample_seed": 544, "threads": 1, "settings": settings,
              "timing_scope": "signed log1p and fit/transform scaler; fit; predict or score same sample",
              "rss_scope": "process working set sampled after scoring, not model-only peak"}
    (args.output / "configuration.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
