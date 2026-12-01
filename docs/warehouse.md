# Warehouse setup

Use SQL Server and Microsoft ODBC Driver 18. The legacy scripts connect to the local `ITCS544_CMS_DW` database using Windows authentication. The dbt model writes to `ITCS544_CMS_OLAP_LAB.dbt_itcs544` by default.

## Source files and ETL

Download the 2025 CMS Open Payments release. Put the General Payments CSV under `raw/general_payments/` and the covered-recipient profile CSV under `raw/recipient_profile/`. Keep the original CMS filenames so the ETL preflight can identify the release. The older NPPES join audit additionally uses the reference CSV under `raw/nppes/`. [CMS dataset downloads](https://openpaymentsdata.cms.gov/datasets/download)

```powershell
python -B scripts/04_test_sql_connection.py
python -B run_pipeline.py --etl-check --output reports/etl_preflight
```

The first command verifies connectivity and metadata. The second calls `scripts/07_full_etl.py --check`, which reads input headers and warehouse counts. The historical loader stages rows and calls the procedure in `scripts/08_full_dw_transform.sql`. That transform targets the original warehouse by name. Use the existing verified snapshot for lab work. The loader expects existing staging, audit, dimensions, fact and bridge objects.

The verified snapshot has 16,131,856 payment records, 18,187,486 payment-product associations and USD 3,923,550,962.80. The original SCD columns are present. The verified load path does not expire and insert new recipient versions on attribute changes. [Warehouse evidence](../evidence/full_etl_result.json)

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
