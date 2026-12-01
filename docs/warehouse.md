# Warehouse setup

Use SQL Server and Microsoft ODBC Driver 18. The legacy scripts connect to the local `ITCS544_CMS_DW` database using Windows authentication. The dbt model writes to `ITCS544_CMS_OLAP_LAB.dbt_itcs544` by default.

## Create a fresh development warehouse

Create a new local database named `ITCS544_CMS_DEV` and bootstrap it using sqlcmd. The bootstrap rejects other database names and databases with existing user tables.

```powershell
sqlcmd -S localhost -d master -E -C -b -Q "IF DB_ID(N'ITCS544_CMS_DEV') IS NOT NULL THROW 51100, 'Development database already exists.', 1; EXEC(N'CREATE DATABASE ITCS544_CMS_DEV');"
sqlcmd -S localhost -d ITCS544_CMS_DEV -E -C -b -I -i warehouse/create_warehouse.sql
```

The original `ITCS544_CMS_01_Warehouse_Schema.sql` was unavailable in the checked local locations. The replacement was reconstructed from the live catalog and matched the original table columns, index-column definitions, checks and foreign keys in a fresh `ITCS544_CMS_TEST` database. Database-level settings, users, and data are outside this table bootstrap. The Python loader deploys its batch procedure in the development database.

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

This starts or resumes the full load, validates staging counts and reconciles fact amounts and bridge counts. It writes `reports/full_etl_result_itcs544_cms_dev.json`. Run it only after checking the SQL Server data and log volumes. The loader retains its 2025 input-count checks. Start with a fresh development database if staging began under the previous loader, because those rows lack the duplicate-check payload hash. The updated loader was verified with synthetic CSVs.

The quality checks keep the first normalized copy of an identical payment, including its product slots. All staged rows remain available for audit. Conflicting duplicates and invalid values block the warehouse load. Review `audit.PaymentException`, `audit.RejectedPayment` and `audit.QualityMetric` before correcting the source. Negative, zero and USD 100,000-or-higher payments remain eligible and are flagged for review. A matching profile supplies missing recipient type and specialty when available. Missing identifiers stay missing.

## Load recipient history

Use a real, dated snapshot when available. The snapshot JSON is an array with one row per recipient business key. Supply every field: `RecipientBK`, `RecipientType`, `ProfileID`, `RecipientNPI`, `FirstName`, `LastName`, `DisplayName`, `PrimarySpecialty`, `Taxonomy1`, and Boolean `ProfileSourceMatched`. Use JSON null for attributes the snapshot reports as missing. Omitted recipient keys retain their current versions.

```powershell
python -B scripts/07_full_etl.py --database ITCS544_CMS_DEV --snapshot-only --recipient-snapshot path/to/recipients.json --snapshot-effective YYYY-MM-DD
```

Apply available snapshots in chronological order and make sure their intervals cover the payment dates. To apply the last snapshot immediately before the development fact load, omit `--snapshot-only` and leave the CMS source files in their usual folders. The loader uses the half-open recipient interval covering the payment date. For keys with no snapshot history, the single-release record uses January 1, 1900 as an open historical baseline. That date marks unknown history. A snapshot that would invalidate an existing fact's recipient assignment is rejected.

The verified original snapshot has 16,131,856 payments, 18,187,486 payment-product associations and USD 3,923,550,962.80. [Warehouse evidence](../evidence/full_etl_result.json)

## Run inputs and outputs

For an untouched clone with the matching snapshot, copy the aggregate validation inputs to the local paths used by the legacy benchmark and full mining scripts. Keep archived files in place if already available.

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

The dbt step executes debug, run and test. The existing `--validate` pipeline flag remains a read-only reconciliation for the original lab snapshot. Preserve evidence by choosing new output paths. See the [benchmark guide](../OLAP_BENCHMARK.md) for the separate full OLAP experiments and the [assignment checks](assignment_checks.md) for the controlled SCD and staged-load tests.
