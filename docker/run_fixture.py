"""Bootstrap the Compose-local SQL fixture and run dbt with persisted artifacts."""

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pyodbc


def connect(database):
    password = os.environ["DBT_ENV_SECRET_ITCS544_PASSWORD"].replace("}", "}}")
    return pyodbc.connect(
        f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER=sqlserver,1433;DATABASE={database};"
        f"UID=sa;PWD={{{password}}};Encrypt=yes;TrustServerCertificate=yes;",
        autocommit=True, timeout=5,
    )


def main():
    if os.environ.get("ITCS544_DBT_DATABASE") != "ITCS544_DBT_FIXTURE":
        raise SystemExit("Container fixture execution requires the isolated fixture target.")
    deadline = time.monotonic() + 150
    while True:
        try:
            conn = connect("master")
            break
        except pyodbc.Error:
            if time.monotonic() >= deadline:
                raise SystemExit("Compose SQL Server did not become ready.")
            time.sleep(3)
    with closing(conn), closing(conn.cursor()) as cursor:
        cursor.execute("IF DB_ID(N'ITCS544_DBT_FIXTURE') IS NULL CREATE DATABASE ITCS544_DBT_FIXTURE;")
    with closing(connect("ITCS544_DBT_FIXTURE")) as conn, closing(conn.cursor()) as cursor:
        cursor.execute(Path("docker/fixture.sql").read_text(encoding="utf-8"))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = Path("/artifacts") / stamp
    subprocess.run([sys.executable, "run_pipeline.py", "--dbt", "--output", str(output)], check=True)
    with closing(connect("ITCS544_DBT_FIXTURE")) as conn, closing(conn.cursor()) as cursor:
        rows, payments, dollars = cursor.execute(
            "SELECT COUNT_BIG(*), SUM(PaymentCount), SUM(TotalPaymentUSD) FROM dbt_itcs544.recipient_features;"
        ).fetchone()
    if (rows, payments, dollars) != (3, 4, Decimal("250.00")):
        raise ValueError("Unexpected synthetic fixture totals.")
    summary = {"recipient_rows": rows, "payment_rows": payments, "payment_usd": str(dollars)}
    (output / "fixture_validation.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
