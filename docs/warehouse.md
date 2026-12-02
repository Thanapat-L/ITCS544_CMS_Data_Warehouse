# Warehouse setup

Use SQL Server and Microsoft ODBC Driver 18. The legacy scripts connect to the local `ITCS544_CMS_DW` database using Windows authentication. The dbt model writes to `ITCS544_CMS_OLAP_LAB.dbt_itcs544` by default.

## Create a fresh development warehouse

Create a new local database named `ITCS544_CMS_DEV` and bootstrap it using sqlcmd. The bootstrap rejects other database names and databases with existing user tables.

```powershell
sqlcmd -S localhost -d master -E -C -b -Q "IF DB_ID(N'ITCS544_CMS_DEV') IS NOT NULL THROW 51100, 'Development database already exists.', 1; EXEC(N'CREATE DATABASE ITCS544_CMS_DEV');"
sqlcmd -S localhost -d ITCS544_CMS_DEV -E -C -b -I -i warehouse/create_warehouse.sql
```

The original `ITCS544_CMS_01_Warehouse_Schema.sql` was unavailable locally. The replacement uses the live catalog and matched the original columns, index definitions, check constraints and foreign keys in a fresh `ITCS544_CMS_TEST` database. The bootstrap creates schema objects only. The Python loader deploys its batch procedure in the development database.

## Source files and ETL

Download the 2025 CMS Open Payments release. Put the General Payments CSV under `raw/general_payments/` and the covered-recipient profile CSV under `raw/recipient_profile/`. Keep the original CMS filenames so the ETL preflight can identify the release. The older NPPES join audit additionally uses the reference CSV under `raw/nppes/`. [CMS dataset downloads](https://openpaymentsdata.cms.gov/datasets/download)

```powershell
python -B scripts/04_test_sql_connection.py
python -B run_pipeline.py --etl-check --output reports/etl_preflight
```

The first command verifies connectivity and metadata. The second calls `scripts/07_full_etl.py --check`, which reads input headers and warehouse counts. To load the exact 2025 release into the already bootstrapped development database, explicitly request:

```powershell
python -B run_pipeline.py --etl-dev --output reports/dev_load
```

Check SQL Server data and log space before loading. The command starts or resumes the 2025 load, checks input counts, reconciles fact amounts and bridge counts, and writes `reports/full_etl_result_itcs544_cms_dev.json`. Use a fresh database if an earlier loader staged rows without duplicate-check hashes. The updated loader was verified with synthetic CSVs.

The quality checks keep the first normalized copy of an identical payment, including its product slots. All staged rows remain available for audit. Conflicting duplicates and invalid values block the warehouse load. Review `audit.PaymentException`, `audit.RejectedPayment` and `audit.QualityMetric` before correcting the source. Negative, zero and USD 100,000-or-higher payments remain eligible and are flagged for review. A matching profile supplies missing recipient type and specialty when available. Missing identifiers stay missing.

## Load recipient history

Use a real, dated snapshot when available. The snapshot JSON is an array with one row per recipient business key. Supply every field: `RecipientBK`, `RecipientType`, `ProfileID`, `RecipientNPI`, `FirstName`, `LastName`, `DisplayName`, `PrimarySpecialty`, `Taxonomy1`, and Boolean `ProfileSourceMatched`. Use JSON null for attributes the snapshot reports as missing. Omitted recipient keys retain their current versions.

```powershell
python -B scripts/07_full_etl.py --database ITCS544_CMS_DEV --snapshot-only --recipient-snapshot path/to/recipients.json --snapshot-effective YYYY-MM-DD
```

Apply available snapshots in chronological order and make sure their intervals cover the payment dates. To apply the last snapshot immediately before the development fact load, omit `--snapshot-only` and leave the CMS source files in their usual folders. The loader uses the half-open recipient interval covering the payment date. For keys with no snapshot history, the single-release record uses January 1, 1900 as an open historical baseline. That date marks unknown history. A snapshot that would invalidate an existing fact's recipient assignment is rejected.

The verified original snapshot has 16,131,856 payments, 18,187,486 payment-product associations and USD 3,923,550,962.80. [Warehouse evidence](../evidence/full_etl_result.json)

## Run inputs and outputs

For the matching snapshot, copy any missing validation inputs to `reports/` before running the benchmark or full mining scripts.

```powershell
New-Item -ItemType Directory -Force reports | Out-Null
foreach ($inputFile in @('full_etl_result.json','raw_preclean_full.json')) {
    if (-not (Test-Path -LiteralPath "reports/$inputFile")) {
        Copy-Item -LiteralPath "evidence/$inputFile" -Destination reports -ErrorAction Stop
    }
}
```

The OLAP lab runner also reads the query hashes from `reports/olap_report_baseline/benchmark_config.json`. Use the archived Phase 3 config. On a fresh workspace, create it with `python -B scripts/11_benchmark_olap.py --output reports/olap_report_baseline` after restoring the matching warehouse. See the [benchmark guide](../OLAP_BENCHMARK.md) for permissions and workload details.

Use fresh output directories for preflight, lab validation, and previews. The local `reports/` directory holds working runs and the repository's `evidence/` directory holds selected aggregate results. The isolated [Docker fixture](../README.md#docker-fixture) uses synthetic input.

## Query and model the development snapshot

After a successful load, run the OLAP statements against the development database and build the dbt feature table. The full mining command retains the earlier single-release reconciliation checks and uses the raw audit summary at `reports/raw_preclean_full.json`. Use a payment-key preview for an SCD-enabled or synthetic dataset. Features are grouped by recipient surrogate key, so historical versions can appear separately.

```powershell
sqlcmd -S localhost -d ITCS544_CMS_DEV -E -C -b -i warehouse/olap_queries.sql
sqlcmd -S localhost -d ITCS544_CMS_DEV -E -C -b -i warehouse/olap_examples.sql
$env:ITCS544_DBT_DATABASE = 'ITCS544_CMS_DEV'
python -B run_pipeline.py --dbt --output reports/dev_dbt
Remove-Item Env:ITCS544_DBT_DATABASE
python -B scripts/10_recipient_mining.py --database ITCS544_CMS_DEV --full --experiments --query-timeout 600 --output reports/dev_mining
python -B scripts/15_mining_scalability.py --features reports/dev_mining/recipient_features.csv --output reports/dev_scalability
```

The dbt step executes debug, run and test. The `--validate` pipeline flag performs a read-only reconciliation of the restored lab snapshot. See the [benchmark guide](../OLAP_BENCHMARK.md) to reproduce the full OLAP experiments.

## Reproduce the synthetic warehouse tests

Run from the repository root with local SQL Server, `sqlcmd`, and the [Python and ODBC dependencies](../README.md#windows-lab-workflow). Use a Windows login with permission to create `ITCS544_CMS_TEST` and deploy its schema. The transaction tests verify recipient versioning, staged-load reconciliation, and rejection of invalid or conflicting payments. Run them against the empty schema before loading the CSV fixture. Each test rolls back its synthetic rows.

```powershell
sqlcmd -S localhost -d master -E -C -b -Q "IF DB_ID(N'ITCS544_CMS_TEST') IS NOT NULL THROW 51100, 'Test database already exists.', 1; EXEC(N'CREATE DATABASE ITCS544_CMS_TEST');"
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/create_warehouse.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/payment_quality.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i scripts/08_full_dw_transform.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_recipient_scd2.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_warehouse_load.sql
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -I -i warehouse/test_payment_quality.sql
```

The CSV fixture commits synthetic rows to the test database and checks that replay preserves the results. Once the load passes, use the same database to verify the OLAP examples, dbt feature tests, and a bounded mining run. Choose unused output directories when repeating these commands.

```powershell
python -B scripts/16_test_dev_etl.py --output reports/csv_fixture
sqlcmd -S localhost -d ITCS544_CMS_TEST -E -C -b -i warehouse/olap_examples.sql
$env:ITCS544_DBT_DATABASE = 'ITCS544_CMS_TEST'
python -B run_pipeline.py --dbt --output reports/csv_fixture_dbt
Remove-Item Env:ITCS544_DBT_DATABASE
python -B scripts/10_recipient_mining.py --database ITCS544_CMS_TEST --max-payment-key 100000 --experiments --output reports/csv_fixture_mining
```

The recorded CSV run reconciled 28 staged rows and USD 103,005.00 to 27 facts and USD 102,995.00 after excluding one USD 10.00 duplicate. It retained three unusual payments and verified that a late-arriving payment used the recipient version effective on its payment date. This history check uses synthetic snapshots. The full-data results describe the original single-release warehouse. [CSV fixture results](../evidence/dev_etl_verification.json)

Recorded outputs include the [schema comparison](../evidence/assignment_verification/schema_comparison.json), [recipient history test](../evidence/assignment_verification/scd2.txt), and [staged-load test](../evidence/assignment_verification/staged_load.txt). The [OLAP benchmark guide](../OLAP_BENCHMARK.md#additional-olap-examples) documents the bounded examples on the restored full snapshot, and the [Docker fixture instructions](../README.md#docker-fixture) cover the separate dbt-only fixture.
