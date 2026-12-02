# ITCS544 CMS Open Payments

This project warehouses CMS Program Year 2025 General Payments in SQL Server and evaluates recipient-level payment patterns. It includes the original Python and T-SQL ETL, five OLAP queries, controlled index and partition experiments, a dbt feature model, and unsupervised mining.

The verified snapshot contains **16,131,856 payments**, **18,187,486 payment-product associations**, **1,023,871 modeled recipients**, and **USD 3,923,550,962.80**. Research Payments and ownership records are outside scope. [CMS dataset downloads](https://openpaymentsdata.cms.gov/datasets/download)

## Windows lab workflow

Requirements include Python 3.13, SQL Server, Microsoft ODBC Driver 18, and access to a restored `ITCS544_CMS_OLAP_LAB` snapshot. Use a Windows login with access to the lab's `dw` sources and `dbt_itcs544` schema.

```powershell
python -m venv .venv-dbt
.\.venv-dbt\Scripts\python.exe -m pip install -r requirements-dbt.txt
python -m pip install -r requirements-mining.txt
python -B run_pipeline.py
python -B run_pipeline.py --dbt --validate --mine-dbt-preview --output reports/lab_demo
```

Use a new output directory for each run. The first pipeline command prints the plan without connecting or writing. The second runs dbt debug, run and test, reconciles totals, and fits models on a 2,000-recipient preview. Full-population results are documented separately in [MINING.md](MINING.md).

Add `--etl-check` when the original warehouse and archived CSVs are available locally. That option only checks source headers and warehouse counts.

| dbt setting | Windows lab default |
|---|---|
| `ITCS544_DBT_HOST`, `ITCS544_DBT_PORT` | `localhost`, `1433` |
| `ITCS544_DBT_DATABASE` | `ITCS544_CMS_OLAP_LAB` |
| `ITCS544_DBT_WINDOWS_LOGIN` | `true` |
| `ITCS544_DBT_USER`, `DBT_ENV_SECRET_ITCS544_PASSWORD` | Set only for a SQL-authenticated isolated lab |
| `ITCS544_DBT_TRUST_CERT` | `true` for local development. Set `false` with a valid server certificate. |

The dbt model reads `dw.FactPayment` and `dw.DimRecipient` and materializes `dbt_itcs544.recipient_features`. Core 1.11.17 and dbt-sqlserver 1.11.3 passed the live lab build. The 11 tests check uniqueness, mandatory fields, count and average consistency, and reconciliation against the source.

For a fresh local warehouse, follow the [warehouse setup](docs/warehouse.md#create-a-fresh-development-warehouse). To verify staging, data quality, and recipient history without downloading CMS data, run the [synthetic warehouse tests](docs/warehouse.md#reproduce-the-synthetic-warehouse-tests). The Docker fixture below runs the dbt model and its tests independently of the local warehouse.

## Docker fixture

Docker Compose starts a separate SQL Server 2022 Developer instance with synthetic inputs. It uses a private Compose network and publishes no SQL Server port. Supply a strong local password through the environment.

```powershell
$env:MSSQL_SA_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Fixture SQL password' -AsSecureString)).Password
docker compose config --quiet
docker compose run --build --rm dbt
docker compose stop
Remove-Item Env:MSSQL_SA_PASSWORD
```

The fixture produces three recipients and four payments totaling USD 250.00. All 11 dbt tests passed. Logs go to `reports/docker_fixture/<run>`. The named SQL volume remains after `stop`. Reuse the same password for that volume, or use a new Compose project name for a fresh fixture. [Fixture verification](evidence/docker_fixture_verification.json)

## Source and evidence

| Path | Purpose |
|---|---|
| [Warehouse setup](docs/warehouse.md) | Source files, ETL checks and archived run inputs |
| [scripts/07_full_etl.py](scripts/07_full_etl.py), [scripts/08_full_dw_transform.sql](scripts/08_full_dw_transform.sql) | Source loading and warehouse batch transformation |
| [warehouse/olap_queries.sql](warehouse/olap_queries.sql), [OLAP_BENCHMARK.md](OLAP_BENCHMARK.md) | OLAP queries and baseline benchmark procedure |
| [Synthetic warehouse tests](docs/warehouse.md#reproduce-the-synthetic-warehouse-tests) | Isolated schema, recipient history and integration tests |
| [OLAP_OPTIMIZATION_RESULTS.md](OLAP_OPTIMIZATION_RESULTS.md) | Controlled index and partition results |
| [MINING.md](MINING.md), [scripts/10_recipient_mining.py](scripts/10_recipient_mining.py) | Full mining procedure and method |
| [dbt/](dbt/), [run_pipeline.py](run_pipeline.py) | Lab model, tests and pipeline entry point |
| [evidence/](evidence/) | Aggregate measurements, figures and SHA-256 manifest |

Keep raw data, working runs, backups, credentials, and virtual environments local. Use the warehouse setup guide to supply the archived inputs expected by the full-data tools. The Docker fixture runs independently of those inputs.

The isolated development ETL accepts dated recipient snapshots and resolves new facts by payment date. Existing fact keys are preserved. Mining results flag unusual payments for review and provide no fraud labels.
