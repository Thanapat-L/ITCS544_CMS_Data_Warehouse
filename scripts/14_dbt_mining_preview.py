"""Run the existing mining code on a bounded preview of the lab dbt model."""

from contextlib import closing
from importlib import import_module
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pyodbc


def main(output):
    mining = import_module("10_recipient_mining")
    with closing(pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=ITCS544_CMS_OLAP_LAB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;",
        autocommit=True, timeout=5,
    )) as conn, closing(conn.cursor()) as cursor:
        cursor.execute("""
            SELECT TOP (2000)
                  RF.RecipientKey AS RecipientKey
                , RF.PaymentCount AS PaymentCount
                , RF.TotalPaymentUSD AS TotalPaymentUSD
                , RF.AveragePaymentUSD AS AveragePaymentUSD
                , RF.MaximumPaymentUSD AS MaximumPaymentUSD
                , RF.DistinctCompanyCount AS DistinctCompanyCount
                , RF.DistinctPaymentNatureCount AS DistinctPaymentNatureCount
            FROM dbt_itcs544.recipient_features AS RF
            ORDER BY RF.RecipientKey
            OPTION (MAXDOP 2);
        """)
        rows = [tuple(row) for row in cursor.fetchall()]
    features = pd.DataFrame.from_records(rows, columns=["RecipientKey", *mining.FEATURES])
    if len(features) != 2000 or features["RecipientKey"].duplicated().any() or not np.isfinite(
        features[mining.FEATURES].to_numpy(dtype=float)
    ).all():
        raise ValueError("Lab feature preview failed size, key or numeric validation.")
    output.mkdir()
    summary = mining.run_experiments(features, output)
    summary.update({"rows": len(features), "scope": "2,000 ordered lab dbt recipient keys"})
    (output / "experiment_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
