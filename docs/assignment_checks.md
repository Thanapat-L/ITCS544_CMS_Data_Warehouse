# ITCS544 assignment checks

This checklist uses the faculty Term Project Assignment, `2026T1_L03p_ITCS544_Project.pdf`, Part A and Part B. The PDF is kept outside the public repository.

| Requirement | Implementation and limit |
|---|---|
| Raw scale, staging and dimensional model | The verified release has 16,131,856 payment records. Python stages payments, profiles and product occurrences. T-SQL loads facts, dimensions and the bridge. The payment Record_ID is degenerate. dbt materializes recipient features in an isolated schema. |
| Extraction and schema validation | Python streams the two CMS CSVs, checks required headers, limits, counts and numeric/date conversions, and records ETL metrics. The explicit development command starts or resumes a load. Python and T-SQL handle raw ETL. dbt handles the feature transform and its checks. |
| Data anomaly detection in ETL | Range, type, missing identifier and reconciliation checks flag input or load issues. The pipeline does not run a statistical outlier detector during raw staging. The verified Isolation Forest, IQR and Z-score analysis runs after feature extraction. |
| Deduplication | The loader checks duplicate payment Record_IDs and rejects them. A unique Record_ID constraint protects the fact. The dimension load selects one candidate per recipient business key in each batch. Duplicate-payment reconciliation or automatic keeping of one raw duplicate is unimplemented. |
| Missing-value handling | Blanks become NULL. Recipient enrichment uses a known matching profile value when available and otherwise keeps the value supplied on the payment. Nature and form use the explicit `[Not reported]` category. Missing profile IDs and NPIs can be legitimate, such as for teaching hospitals. The loader does not guess missing identifiers or perform statistical imputation. |
| Surrogate keys | The catalog shows identity-based surrogate keys on warehouse entities and a calendar DateKey. Facts resolve dimension keys during loading. The synthetic load verified distinct recipient keys across versions. |
| SCD Type 2 | The isolated snapshot procedure implements versioning and was tested with unchanged and changed records. It is a separate call. The historical loader does not automatically ingest recipient snapshots or resolve facts by their payment-date version. Existing fact relationships were preserved. |
| OLAP operations | CUBE, ROLLUP, drill-down, PIVOT, slice and dice were verified on a bounded January scope. The original five queries and their earlier measurements were preserved. |
| Mining and evaluation | The project has clustering and anomaly screening, with silhouette and baseline overlap evidence. The new experiment measures model stages and throughput at four population sizes. There are no verified anomaly labels for ROC-AUC or precision-recall claims. |
| Reproduction | The isolated bootstrap matches the checked live table catalog. The guarded CLI, dbt project, warehouse guide and synthetic Compose fixture were verified. A full fresh CSV-to-mining run was not performed. |

## Controlled recipient and loader checks

`dw.ApplyRecipientSnapshot` takes one complete row per business key and an effective UTC timestamp. Comparison includes nullable attributes. NULL in the input represents the supplied new value. Omitted keys are retained. Expired versions use a half-open interval ending at the new version's start. The procedure serializes snapshot writers, rejects conflicting timestamps and leaves the fact table untouched. Use it in isolation from the legacy load unless coordinating the two writers explicitly.

On the empty `ITCS544_CMS_TEST` schema, the synthetic test verified that the unchanged recipient kept its key, a changed recipient's old interval closed, a new current version appeared, each key had one current row, and the old row was queryable as of an earlier date. Replaying the same snapshot added no version. The second test deployed the existing batch procedure through Python, loaded two staged payments with one association and USD 100.00, and verified that the first fact kept its expired recipient key while the next load selected the current key. Replaying the processed batch loaded zero rows. The tests roll back their synthetic rows.

Once the test database has been bootstrapped, deploy and run the tests with sqlcmd:

```powershell
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i scripts/08_full_dw_transform.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_warehouse_load.sql
```

## Verified results

- The first schema attempt failed because the SQLCMD session did not enable a setting required by the filtered index. The transaction rolled back. The corrected bootstrap matched 16 tables, 133 columns, 27 index-column rows, five checks and 11 foreign key rows exactly. [Catalog comparison](../evidence/assignment_verification/schema_comparison.json)
- Both synthetic tests passed. [Snapshot output](../evidence/assignment_verification/scd2.txt) · [Staged load output](../evidence/assignment_verification/staged_load.txt)
- All six bounded OLAP examples passed their total and scope assertions. [OLAP output](../evidence/assignment_verification/olap_examples.txt)
- All 24 scalability measurements completed. [CSV](../evidence/mining_scalability/scalability_results.csv) · [PNG](../evidence/mining_scalability/scalability.png)
- The no-argument plan and original ETL write guard passed. The read-only lab reconciliation returned the verified counts and USD total. [Lab validation](../evidence/assignment_verification/safe_lab_validation.json)
- All 11 tests passed in the small Docker fixture. [Fixture summary](../evidence/assignment_verification/docker_fixture_validation.json)
