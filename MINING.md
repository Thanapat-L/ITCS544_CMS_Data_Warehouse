# Recipient payment mining

Run from the project root in a Python environment that can connect to the local SQL Server instance using Windows Authentication. Install Microsoft ODBC Driver 18 and the Python dependencies. On this machine, Anaconda Python is available at `C:/Users/peakl/anaconda3/python.exe`.

```powershell
python -m pip install -r requirements-mining.txt
python -B scripts/10_recipient_mining.py --max-payment-key 3000 --output reports/mining_validation
python -B scripts/10_recipient_mining.py --max-payment-key 3000 --experiments --output reports/mining_smoke
```

Use a new output directory for each run. The scripts issue read-only SQL and save artifacts locally. Both SQL files accept one ODBC parameter. For a bounded test in SSMS, replace the parameter marker with `3000`. Keep recipient-level exports local and share aggregate outputs for reporting.

## Feature scope and validation

The extractor groups payment facts by the warehouse surrogate recipient key. It counts payment records and aggregates USD directly from the fact grain. DISTINCT applies to company and payment-nature keys. Specialty, recipient type and the business key prefix provide context and stay outside the model. Every recipient with a payment in scope is eligible, including teaching hospitals and record-based fallback recipients. The key-prefix counts help interpret the mixture. Rows with missing specialty or recipient type remain eligible. A payment-key prefix limits reads by the clustered key but captures partial payment histories and can reflect source ordering.

Validation checks duplicate recipient keys, required feature nulls, optional metadata null counts, the mean-to-total identity and distinct count bounds. The bounded preview also independently recomputes all six features for one recipient and reconciles its scope against the fact table. The full run reconciles counts against live catalog metadata and the successful ETL audit and compares the exact feature USD total against the recorded ETL and raw source totals. It checks the trusted recipient foreign key and counts unmatched facts in the extract.

## Experiments and outputs

- Apply signed log1p, `sign(x) * log(1 + abs(x))`, then standard-scale the six numeric features. Signed log preserves the direction of negative amounts if present.
- MiniBatch K-Means tests k from 2 through 8 using seeds 544, 545 and 546, three initializations and batch size 4,096. It evaluates on a fixed random subset of up to 2,000 rows from the fitted population. Select the highest observed silhouette and use pairwise adjusted Rand index to quantify seed stability. The silhouette is an internal clustering measure. Inverse-transformed centers describe locations in the transformed model, and observed cluster medians provide a separate raw-unit summary.
- Isolation Forest uses seed 544, 100 trees, 256 sampled recipients per tree when available, and 10% contamination. Smaller decision scores indicate more unusual observations. The IQR baseline uses the two 1.5-IQR fences on total USD and the Z-score baseline uses absolute Z greater than three with population standard deviation on the same feature. Both baselines use the same eligible recipients as Isolation Forest. Pairwise overlap uses intersection, union and Jaccard similarity. Flag count depends on the threshold, feature definition and population.
- The output includes a feature CSV and validation JSON. With experiments enabled it also includes trial metrics, stability, centroids with cluster sizes, observed medians, anomaly counts and overlap, per-recipient assignments and scores, runtime and throughput, and PNGs for inertia, silhouette, anomaly comparison and EDA. Fit throughput is input rows divided by elapsed time, including for subsampling estimators.

## Full run

Inspect available RAM, output and tempdb disk space, and the estimated SQL plan before running against the full warehouse. The query aggregates before joining the dimension and limits query parallelism to two. Full validation reuses the extract and stored reconciliation evidence, avoiding extra full fact-table scans. The Python workflow holds roughly one million aggregated records plus intermediate arrays and outputs. A million-row six-column float64 matrix is about 48 MB, and several GB of free RAM should be available for the SQL and Python operations combined.

```powershell
python -B scripts/10_recipient_mining.py --full --experiments --query-timeout 600 --output reports/mining_full
```

Compare full-run results to the previously reported k=4 silhouette of 0.1994, IQR count of 133,235 and Isolation Forest count of 147,952 descriptively. The earlier feature population, settings and artifacts are unavailable.

The repository retains the verified [full-run metrics](evidence/mining_full/experiment_summary.json), [validation](evidence/mining_full/validation.json), and aggregate figures. Use the [warehouse setup guide](docs/warehouse.md) for the local snapshot inputs required by the full run.
