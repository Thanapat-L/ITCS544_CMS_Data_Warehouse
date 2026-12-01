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

This starts or resumes the full load, validates staging counts and reconciles fact amounts and bridge counts. It writes `reports/full_etl_result_itcs544_cms_dev.json`. Run it only when ready for the full load and after checking the SQL Server data and log volumes. The legacy loader retains its 2025 input-count checks. A two-payment synthetic batch test passed on the fresh schema. The full development load was not rerun during this verification.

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

After a successful load, run the OLAP statements against the development database and build the dbt feature table. Full mining requires the untouched recipient grain from the initial ETL load and the raw audit summary at `reports/raw_preclean_full.json`. Run it before applying separate recipient snapshot demonstrations.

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
