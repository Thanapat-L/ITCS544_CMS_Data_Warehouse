# OLAP baseline and optimization experiments

## Recovered workload

Section 3.1 contains the original SQL for all five queries. The SQL file preserves the report's joins, filters, calculations, labels, row limits, and order. The baseline adds `MAXDOP 2` to bound server resource use. [ITCS544 Progress Report](https://docs.google.com/document/d/1fLRDFalkYQQyUqHJqY1dboEeRtopIS4INiq2aRw5qY4/edit)

| Query | Grain and calculation |
|---|---|
| Q1 | Recipient state and payment nature. Returns the 20 largest group totals. |
| Q2 | Calendar year and month from the date dimension. `LAG` compares with the preceding observed month. The report expression's decimal scale is preserved. |
| Q3 | Company key and name by non-null specialty. `DENSE_RANK` keeps the top three ranks and ties within each specialty, and the final output is capped at 30 rows in specialty order. |
| Q4 | State/company-name details, state subtotals and grand total. Uses `GROUPING` for labels and returns the 30 highest totals. |
| Q5 | Returns the top 20 categories for the 2025 date-dimension year and product slot 1. The bridge key limits each payment to one row at that position. Missing category is labeled `[Unclassified]`. |

## Reproduce the baseline

Run from the workspace root on Windows with Python, `pyodbc`, ODBC Driver 18 and Windows authentication. The connection needs permission to read warehouse tables and SQL catalog data, obtain SHOWPLAN, and read the session and file-space statistics. Use a fresh output directory and an idle warehouse window.

```powershell
python -B scripts/11_benchmark_olap.py --output reports/olap_preflight
python -B scripts/11_benchmark_olap.py --run --repetitions 3 --output reports/olap_report_baseline_repeat
```

The first command inventories the indexes and compiles estimated plans. The second repeats the resource checks before executing. The runner uses one warm-up per query, rotates query order across timed passes, caps parallelism at two, uses a 90-second statement timeout by default, and stops on resource or validation errors. It leaves the cache in its natural state. Output includes query hashes and settings, estimated plans, row counts and hashes, elapsed time through full fetch, and per-session deltas for SQL CPU, logical reads, reads and writes. Result hashes verify repeatability within the run. Q2 monthly totals and the Q4 grand total reconcile to the recorded warehouse totals.

The historical report documents three runs and describes a fact clustered columnstore index and supporting fact and bridge indexes. The current catalog shows a rowstore warehouse without those indexes. Historical cache state, timing boundaries, parallelism settings and server workload are unspecified. The current timer includes client fetch. Differences describe the two environments and cannot isolate the effect of any one index.

The repository retains the measured [baseline summary](evidence/olap_report_baseline/baseline_summary.csv) and [per-run measurements](evidence/olap_report_baseline/baseline_runs.csv) for the recovered workload. The full working runs and plans stay in local `reports/`.

## Optimization experiments for an isolated copy

1. Restore an approved warehouse snapshot to a separate SQL Server instance or a resource-limited test environment. Confirm space for the restored database, new index structures, tempdb, the transaction log, and rollback. Verify fact, dimension and bridge counts, constraint definitions and USD totals. Run this exact baseline on the copy before adding alternatives. Keep the snapshot fixed and log the SQL Server version, compatibility level, MAXDOP and hardware.
2. Test a nonclustered columnstore index on the fact covering the queried keys and `PaymentAmountUSD`. Include `PaymentKey` for the bridge join. Compare with narrow rowstore candidates such as `(GeographyKey, NatureKey) INCLUDE (PaymentAmountUSD)` for Q1, a DateKey covering index for date slices, and a slot-1 filtered bridge index. A slot-1 index may have limited selectivity, so measure row count and size first. Test each candidate separately against the same starting copy. Consider a clustered columnstore layout as a separate experiment to approximate the report's design. Preserve payment key uniqueness and required foreign keys in the design. Record build time, storage, rowgroup quality, and effects on representative loads.
3. Test `RANGE RIGHT` monthly boundaries on the integer DateKey in the isolated copy. Use first-of-month keys and a boundary at the next year. Check how the existing unique PaymentKey and Record_ID constraints and the bridge foreign key will be maintained. An aligned unique index must include DateKey. A nonaligned unique index can preserve the existing uniqueness semantics but complicates partition switching. Confirm the strategy on the copy before timing partitioned layouts. A single year of data can show monthly pruning and cannot establish multi-year scaling.
4. Compare the original five queries across configurations and add a separate date-filtered workload for one month, one quarter and the full year. Filter directly on `FP.DateKey` with a half-open range. Use identical results, warm-ups, repeat counts, rotation and resource limits. Report medians, ranges, CPU, reads, writes and any extra storage. Verify result hashes for matching inputs across layouts. Keep cold-cache tests separate and confined to a disposable instance if needed.
5. Capture actual plans in separate diagnostic executions on the copy. Compare estimated and actual row counts, operator and execution mode, memory grants and spills, parallelism, columnstore segment reads or skips, and runtime partition access. For date filters, verify accessed partition IDs against the expected boundaries and compare logical reads. Broad queries that omit a DateKey filter can still scan every partition. Report any regressions alongside gains before proposing warehouse changes.

The baseline requires no warehouse schema changes. See the [controlled results](OLAP_OPTIMIZATION_RESULTS.md) for the completed indexing and partitioning runs on an isolated copy.

## Additional OLAP examples

Run `sqlcmd -S localhost -d ITCS544_CMS_OLAP_LAB -E -C -b -W -i warehouse/olap_examples.sql`. The examples use one bounded January 2025 fact scope, two states and two payment purposes. Only session-local temporary tables are written.

| Operation | Analytical purpose |
|---|---|
| CUBE | Show state-purpose combinations, state and purpose subtotals, and the grand total. |
| ROLLUP | Show state-purpose detail, state subtotal and grand total in hierarchy order. |
| Drill-down | Break the California monthly subtotal into daily totals. |
| PIVOT | Put consulting and food-and-beverage totals in separate columns. |
| Slice | Fix California and compare payment purposes. |
| Dice | Select California food-and-beverage amounts for the first seven days. |

The SQL asserts that its subtotals and pivot reconcile and the dice stays within its scope. The verified scope contains 170,878 payments and USD 17,226,880.18. These examples are separate from Q1–Q5 and have no benchmark claims. [Actual query output](evidence/assignment_verification/olap_examples.txt)
