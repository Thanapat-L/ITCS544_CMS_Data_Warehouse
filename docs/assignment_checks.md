# ITCS544 assignment checks

This checklist covers Parts A and B of the faculty Term Project Assignment (`2026T1_L03p_ITCS544_Project.pdf`). The PDF is kept outside the public repository.

| Requirement | Implementation and limit |
|---|---|
| Raw scale, staging and dimensional model | The verified release has 16,131,856 payment records. Python stages payments, profiles and product occurrences. T-SQL loads facts, dimensions and the bridge. The payment Record_ID is degenerate. dbt materializes recipient features in an isolated schema. |
| Extraction and schema validation | Python streams both CMS CSVs. The ETL checks required headers, field limits, counts and numeric and date conversions, then records the results. |
| Data anomaly detection in ETL | Invalid amounts, dates, years and payment counts block the load. Negative, zero and USD 100,000-or-higher payments are flagged and retained. The thresholds are review rules. Isolation Forest, IQR and Z-score run separately on recipient features. |
| Deduplication | The first staged row for an identical normalized payment is canonical. Payload comparison includes all five product slots. Conflicting payment rows and repeated profile keys block the load. The source identity, staged copies and audit trail remain available. |
| Missing-value handling | Blanks become NULL. The matching profile supplies recipient type and specialty where available. Nature and form use `[Not reported]`. Before and after counts are saved, and missing profile IDs and NPIs are preserved. |
| Surrogate keys | The catalog shows identity-based surrogate keys on warehouse entities and a calendar DateKey. Facts resolve dimension keys during loading. The synthetic load verified distinct recipient keys across versions. |
| SCD Type 2 | The development ETL accepts dated recipient snapshots, closes previous versions and resolves fact keys by payment date. Tested with synthetic snapshots because genuine historical CMS snapshots were unavailable. |
| OLAP operations | CUBE, ROLLUP, drill-down, PIVOT, slice and dice were verified on a bounded January scope. The original five queries and their earlier measurements were preserved. |
| Mining and evaluation | Clustering uses silhouette scores, and anomaly screening compares overlap with statistical baselines. Scalability measures model stages and throughput at four population sizes. Verified labels are unavailable for ROC-AUC or precision-recall evaluation. |
| Reproduction | Verified on a small synthetic CSV load through staging, warehouse, OLAP, dbt and mining. The full CMS load was left in place. |

## Controlled recipient and loader checks

Bootstrap an empty `ITCS544_CMS_TEST` database using the [warehouse setup](warehouse.md). Run the transaction-based tests before loading the CSV fixture. These tests roll back their synthetic rows.

```powershell
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/payment_quality.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i scripts/08_full_dw_transform.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_warehouse_load.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_payment_quality.sql
```

The CSV fixture commits synthetic rows in the test database and can be replayed with a new output directory. Run the following commands from the repository root.

```powershell
python -B scripts/16_test_dev_etl.py --output reports/csv_fixture
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -i warehouse/olap_examples.sql
$env:ITCS544_DBT_DATABASE = 'ITCS544_CMS_TEST'
python -B run_pipeline.py --dbt --output reports/csv_fixture_dbt
Remove-Item Env:ITCS544_DBT_DATABASE
python -B scripts/10_recipient_mining.py --database ITCS544_CMS_TEST --max-payment-key 100000 --experiments --output reports/csv_fixture_mining
```

## Verified results

- The CSV fixture reconciled 28 staged rows and USD 103,005.00 to 27 facts and USD 102,995.00 after excluding one USD 10.00 copy. It retained three unusual payments. The matching profile filled 26 missing recipient types and specialties on canonical payment rows. Missing identifiers were retained. [Integration results](../evidence/dev_etl_verification.json)

- The first bootstrap rolled back because the SQLCMD session lacked a setting required by the filtered index. After that setting was enabled, the catalog matched 16 tables, 133 columns, 27 index-column rows, five checks and 11 foreign key rows. [Catalog comparison](../evidence/assignment_verification/schema_comparison.json)
- Both synthetic tests passed. [Snapshot output](../evidence/assignment_verification/scd2.txt) · [Staged load output](../evidence/assignment_verification/staged_load.txt)
- All six bounded OLAP examples passed their total and scope assertions. [OLAP output](../evidence/assignment_verification/olap_examples.txt)
- All 24 scalability measurements completed. [CSV](../evidence/mining_scalability/scalability_results.csv) · [PNG](../evidence/mining_scalability/scalability.png)
- The no-argument plan and original ETL write guard passed. The read-only lab reconciliation returned the verified counts and USD total. [Lab validation](../evidence/assignment_verification/safe_lab_validation.json)
- All 11 tests passed in the small Docker fixture. [Fixture summary](../evidence/assignment_verification/docker_fixture_validation.json)
