"""Run explicitly selected ITCS544 validation, dbt and mining preview steps."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
LAB = "ITCS544_CMS_OLAP_LAB"
ISOLATED_TARGETS = {LAB, "ITCS544_CMS_DEV", "ITCS544_CMS_TEST", "ITCS544_DBT_FIXTURE"}


def run_logged(command, path, env=None):
    with path.open("w", encoding="utf-8") as log:
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as process:
            for line in process.stdout:
                print(line, end="", flush=True)
                log.write(line)
            if process.wait():
                raise SystemExit(f"Command exited with status {process.returncode}. See {path}.")


def run_dbt(output):
    target = os.environ.get("ITCS544_DBT_DATABASE", LAB).upper()
    if target not in ISOLATED_TARGETS:
        raise SystemExit("dbt requires an isolated ITCS544 target database.")
    venv = ROOT / (".venv-dbt/Scripts/dbt.exe" if os.name == "nt" else ".venv-dbt/bin/dbt")
    dbt = str(venv) if venv.exists() else shutil.which("dbt")
    if not dbt:
        raise SystemExit("Install requirements-dbt.txt in .venv-dbt before running dbt.")
    project = ROOT / "dbt"
    target_path = output / "dbt_target"
    env = os.environ.copy()
    env["DBT_SEND_ANONYMOUS_USAGE_STATS"] = "false"
    for action in ("debug", "run", "test"):
        command = [dbt, "--no-use-colors", "--log-path", str(output), action,
                   "--project-dir", str(project), "--profiles-dir", str(project)]
        if action != "debug":
            command.extend(("--target-path", str(target_path)))
        run_logged(command, output / f"dbt_{action}.log", env)
        if action != "debug":
            shutil.copyfile(target_path / "run_results.json", output / f"dbt_{action}_results.json")


def validate_lab(output):
    import pyodbc

    sql = (ROOT / "warehouse/validate_submission.sql").read_text(encoding="utf-8")
    with closing(pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={LAB};Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;",
        autocommit=True, timeout=5,
    )) as conn, closing(conn.cursor()) as cursor:
        cursor.execute("SET NOCOUNT ON; SET LOCK_TIMEOUT 2000;")
        cursor.execute(sql)
        recipients, payments, dollars, facts, bridge = cursor.fetchone()
    if (recipients, payments, dollars, facts, bridge) != (
        1023871, 16131856, Decimal("3923550962.80"), 16131856, 18187486,
    ):
        raise ValueError("Lab feature totals differ from the verified warehouse snapshot.")
    report = {"database": LAB, "recipient_rows": recipients, "payment_rows": payments,
              "total_payment_usd": str(dollars), "catalog_fact_rows": facts,
              "catalog_bridge_rows": bridge}
    (output / "warehouse_validation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--etl-check", action="store_true", help="Read-only legacy ETL preflight.")
    parser.add_argument("--etl-dev", action="store_true", help="Start or resume full CSV ETL into ITCS544_CMS_DEV only.")
    parser.add_argument("--dbt", action="store_true", help="Write the feature table in the isolated dbt schema.")
    parser.add_argument("--validate", action="store_true", help="Reconcile the lab's existing feature table.")
    parser.add_argument("--mine-dbt-preview", action="store_true", help="Fit preview models on 2,000 lab recipients.")
    parser.add_argument("--output", type=Path, help="New directory for execution artifacts.")
    args = parser.parse_args()
    if not any((args.etl_check, args.etl_dev, args.dbt, args.validate, args.mine_dbt_preview)):
        print("Plan: legacy ETL check -> lab dbt debug/run/test -> lab validation -> dbt-backed mining preview")
        print("Default plan mode performs no SQL or filesystem writes. Choose steps explicitly with --help.")
        return
    if args.etl_dev and (args.validate or args.mine_dbt_preview):
        parser.error("--validate and --mine-dbt-preview require the existing OLAP lab snapshot.")
    if args.etl_dev and args.dbt and os.environ.get("ITCS544_DBT_DATABASE", LAB) != "ITCS544_CMS_DEV":
        parser.error("Set ITCS544_DBT_DATABASE=ITCS544_CMS_DEV when combining --etl-dev and --dbt.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = (args.output or ROOT / "reports" / f"pipeline_{stamp}").resolve()
    output.mkdir(parents=True, exist_ok=False)
    if args.etl_check:
        run_logged([sys.executable, "-B", "scripts/07_full_etl.py", "--check"], output / "etl_check.log")
    if args.etl_dev:
        run_logged([sys.executable, "-B", "scripts/07_full_etl.py", "--database", "ITCS544_CMS_DEV"],
                   output / "etl_dev.log")
    if args.dbt:
        run_dbt(output)
    if args.validate:
        validate_lab(output)
    if args.mine_dbt_preview:
        run_logged([sys.executable, "-B", "scripts/14_dbt_mining_preview.py", str(output / "mining_preview")],
                   output / "mining_preview.log")
    print(f"Saved pipeline artifacts to {output}", flush=True)


if __name__ == "__main__":
    main()
