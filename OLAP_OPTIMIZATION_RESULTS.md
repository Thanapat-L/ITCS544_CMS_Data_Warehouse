# OLAP optimization results

The controlled runs used the full restored lab snapshot. Each layout used the same five queries, MAXDOP 2, one warm-up and three measured executions. See the [benchmark guide](OLAP_BENCHMARK.md) for setup and reproduction.

## Lab setup

The warehouse was idle and the volume had 213.69 GiB free before the backup. SQL Server created a compressed copy-only backup with checksums, verified it, and restored the isolated database in 347.85 seconds. The backup remains under the SQL Server default backup directory. Only the lab uses SIMPLE recovery for the experiment.

Exact lab checks reconciled 16,131,856 payment records, 18,187,486 payment–product associations and USD 3,923,550,962.80. The lab has eight trusted fact and bridge foreign keys. The stock lab inventory matches the 17-index warehouse inventory. The baseline preflight reported 7.68 GiB of available RAM and 192.77 GiB of free disk. `reports/olap_optimization_full/restore.log` · [Lab validation](evidence/olap_optimization_full/lab_validation.json) · `reports/olap_optimization_full/resources.csv`

## Result validation

The original benchmark query hashes matched Phase 3. The lab runner saved raw result hashes for every recorded execution. Q5 groups product categories under `SQL_Latin1_General_CP1_CI_AS`. The columnstore plan can return a different capitalization for a group label, such as `Oncology` or `ONCOLOGY`. Those labels compare equal in SQL Server, and their payment counts and USD totals match exactly. The runner was updated to preserve raw hashes and validate the labels under the column collation. It resumed from the saved timings after the strict hash check stopped the columnstore run. The recorded baseline and columnstore timings were preserved. `reports/olap_optimization_full/baseline/baseline_runs.csv` · `reports/olap_optimization_full/columnstore/baseline_runs.csv`

The columnstore candidate used 169.81 MiB. Actual plans for all five queries show batch-mode scans of `NCCI_Lab_FactPayment`. The columnstore results matched the lab baseline under the documented Q5 collation rule. The rowgroup evidence query was corrected to use the physical statistics view, then collected from the existing index without repeating timings or plan captures. `reports/olap_optimization_full/columnstore/fact_index_space.csv` · `reports/olap_optimization_full/columnstore/columnstore_rowgroups.csv`

## Index comparison

Each median uses three timed executions after one warm-up. Reductions use the fresh stock lab baseline.

| Query | Lab baseline (ms) | Columnstore (ms) | Elapsed reduction | Rowstore (ms) | Elapsed reduction |
|---|---:|---:|---:|---:|---:|
| Q1 | 8,135.456 | 361.060 | 95.56% | 3,008.164 | 63.02% |
| Q2 | 2,877.343 | 225.802 | 92.15% | 2,782.240 | 3.31% |
| Q3 | 15,943.452 | 736.952 | 95.38% | 15,155.218 | 4.94% |
| Q4 | 9,179.511 | 461.487 | 94.97% | 9,051.096 | 1.40% |
| Q5 | 9,606.044 | 2,250.007 | 76.58% | 9,549.046 | 0.59% |

| Query | Lab baseline logical reads | Columnstore logical reads | Rowstore logical reads |
|---|---:|---:|---:|
| Q1 | 187,912 | 15,245 | 70,393 |
| Q2 | 187,836 | 12,552 | 187,961 |
| Q3 | 309,362 | 63,261 | 307,528 |
| Q4 | 186,661 | 15,600 | 186,661 |
| Q5 | 245,841 | 73,605 | 245,841 |

The columnstore candidate reduced elapsed time and logical reads for every query. For Q1, the covering rowstore index supported an ordered scan and a stream aggregate. It used 547.30 MiB and reduced Q1 logical reads by 62.54%. The other rowstore timing differences were small and their plans did not use the candidate. `reports/olap_optimization_full/baseline/baseline_summary.csv` · `reports/olap_optimization_full/columnstore/baseline_summary.csv` · `reports/olap_optimization_full/rowstore/baseline_summary.csv` · `reports/olap_optimization_full/rowstore/Q1_actual.sqlplan`

The completed results cover 60 recorded executions and 15 actual plans. Columnstore was the fastest tested index configuration for all five queries. The experiment used one host, warm-up passes and three timed runs per layout. Q5's text representations and the interrupted columnstore pass limit strict byte-for-byte and uninterrupted-run comparisons, while SQL Server collation and exact monetary checks verify equivalent results. [Comparison data](evidence/olap_optimization_full/comparison.csv) · [Actual plan access](evidence/olap_optimization_full/actual_plan_access.csv) · [Elapsed time chart](evidence/olap_optimization_full/median_elapsed_ms.png) · [Logical reads chart](evidence/olap_optimization_full/median_logical_reads.png)

## Partition comparison

The unpartitioned control was built on the full lab dataset. Its first timing preflight paused at 2.39 GiB available RAM against a 4 GiB start threshold. A lab-only offline/online cycle preserved the control layout, and benchmarking resumed once available RAM recovered. The monthly layout was then built without rerunning the control or index tests.

The partitioned fact has 14 partitions. All 16,131,856 rows are in the 12 monthly partitions and the two boundary partitions are empty. The direct DateKey diagnostics returned identical counts and dollar totals on both layouts. Their actual plans verified the following accessed partition IDs.

| Date range | Partition IDs accessed | Unpartitioned median (ms) | Partitioned median (ms) | Unpartitioned logical reads | Partitioned logical reads |
|---|---|---:|---:|---:|---:|
| January | 2 | 573.302 | 121.217 | 192,780 | 14,069 |
| First quarter | 2–4 | 756.787 | 488.184 | 192,780 | 45,746 |
| Full year | 2–13 | 1,967.196 | 1,575.489 | 191,940 | 190,348 |

Partition elimination reduced logical reads by 92.70% for January and 76.27% for the first quarter. The full-year query still read all populated partitions, with roughly the same logical reads as the control. These measurements apply to the direct DateKey diagnostics. [Partition row counts](evidence/olap_optimization_full/partitioned/partition_rows.csv) · `reports/olap_optimization_full/partitioned/january_actual.sqlplan` · `reports/olap_optimization_full/partitioned/first_quarter_actual.sqlplan` · `reports/olap_optimization_full/partitioned/full_year_actual.sqlplan`

| Query | Unpartitioned control (ms) | Partitioned (ms) | Elapsed reduction | Control logical reads | Partitioned logical reads |
|---|---:|---:|---:|---:|---:|
| Q1 | 8,613.132 | 8,137.202 | 5.53% | 191,646 | 191,324 |
| Q2 | 2,829.692 | 2,788.914 | 1.44% | 191,235 | 190,323 |
| Q3 | 15,986.533 | 18,285.720 | −14.38% | 313,506 | 343,237 |
| Q4 | 9,858.392 | 9,667.742 | 1.93% | 190,647 | 190,680 |
| Q5 | 9,795.746 | 10,214.850 | −4.28% | 249,827 | 250,736 |

All five original queries accessed partitions 1–14. The small elapsed decreases for Q1, Q2 and Q4 came with nearly unchanged logical reads and supply no evidence of pruning. Q3 was 14.38% slower and used 9.48% more reads. Both Q3 layouts showed a sort spill. Q5 was 4.28% slower and used 0.36% more reads. Its partitioned actual plan had a 2,556,080 KiB grant and no spill warning, while the control had a 4,080 KiB grant with a hash spill. Its filter is on the date dimension's year, and the fact scan still accessed all 14 partitions. `reports/olap_optimization_full/partition_control/baseline_summary.csv` · `reports/olap_optimization_full/partitioned/baseline_summary.csv` · `reports/olap_optimization_full/partitioned/Q5_actual.sqlplan`

## Completion and limitations

Columnstore delivered the lowest measured median for every query. The supporting rowstore index materially helped Q1. Monthly partitioning demonstrated pruning for direct DateKey predicates, while the recovered workload continued to scan the whole fact table.

The partitioned workload ran in two groups after memory preflight paused Q5. Q1–Q4 retained their saved passes, and Q5 ran after available RAM recovered to 6.62 GiB, above the original 5.96 GiB start threshold. The query text, MAXDOP, run count and server configuration stayed fixed. This interrupted the planned interleaving of Q5 with Q1–Q4. The three measured repeats per configuration and one host limit claims about run-to-run variance and generalization. Partitioned Q1–Q4 also had slower initial warm-ups than their timed repeats.

Verified 100 recorded core executions, 24 diagnostic executions and 31 actual plans. The highest observed disk use relative to the starting free-space reading was about 26.79 GiB, below the 60 GiB allowance. The lowest sampled disk headroom was 186.91 GiB, and the lowest available RAM was 2.35 GiB during the control build. Sampled tempdb data files stayed at 576 MiB. The lab log stayed at roughly 1,224 MiB allocated, with 56.30 MiB peak sampled active usage. The final catalog confirms the original warehouse still has 17 rowstore indexes, zero columnstore indexes and no partition schemes. The lab remains online and has eight enabled, trusted fact and bridge foreign keys. The backup was retained. `reports/olap_optimization_full/resources.csv` · `reports/olap_optimization_full/final_catalog_check.txt`

The [comparison CSV](evidence/olap_optimization_full/comparison.csv) contains elapsed and logical-read percentage changes for all 25 query/layout pairs. [Date diagnostic CSV](evidence/olap_optimization_full/partition_diagnostic_comparison.csv) · [Elapsed chart](evidence/olap_optimization_full/median_elapsed_ms.png) · [Logical reads chart](evidence/olap_optimization_full/median_logical_reads.png)

Regenerate the comparison and charts offline with `python -B scripts/13_summarize_olap_lab.py`. The lab runner skips stages with a saved `complete.json`.
