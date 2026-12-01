"""ITCS544: verify read-only Python connectivity to the local CMS warehouse.

Inputs: local SQL Server instance + database metadata (no CSV reads).
Output: console diagnostics only (no files or table changes).
Requires: pip install pyodbc, Microsoft ODBC Driver 18 for SQL Server.
"""

import sys

try:
    import pyodbc
except ImportError:
    print("[ERROR] pyodbc is missing. Install with: python -m pip install pyodbc")
    sys.exit(1)

SERVER = "localhost"  # Your default MSSQLSERVER instance.
DATABASE = "ITCS544_CMS_DW"
DRIVER = "ODBC Driver 18 for SQL Server"
EXPECTED = {"stg": 3, "dw": 9, "audit": 3, "mart": 1}


def main():
    print("ITCS544 SQL Server connection test")
    print("---------------------------------")
    print(f"Target: {SERVER} / {DATABASE}")
    print("Access: Windows Authentication (current Windows user)")
    print("Safety: SELECT statements only; no CSV reads or database changes")

    if DRIVER not in pyodbc.drivers():
        print(f"[ERROR] Driver not found: {DRIVER}")
        sys.exit(1)

    connection_string = (
        f"DRIVER={{{DRIVER}}};"
        f"SERVER={SERVER};"
        f"DATABASE={DATABASE};"
        "Trusted_Connection=yes;"
        "Encrypt=yes;"
        "TrustServerCertificate=yes;"  # Local development only.
        "Connection Timeout=10;"
    )

    try:
        cn = pyodbc.connect(connection_string, autocommit=True, timeout=10)
        try:
            cur = cn.cursor()
            cur.execute("SELECT @@SERVERNAME, DB_NAME(), SUSER_SNAME()")
            server_name, database_name, login_name = cur.fetchone()
            print("\n[CONNECTED] SQL Server accepted the connection")
            print(f"SQL Server name: {server_name}")
            print(f"Current database: {database_name}")
            print(f"Windows login: {login_name}")

            cur.execute("""
                SELECT s.name, COUNT(*) AS TableCount
                FROM sys.tables AS t
                INNER JOIN sys.schemas AS s ON t.schema_id = s.schema_id
                WHERE s.name IN ('stg', 'dw', 'audit', 'mart')
                GROUP BY s.name
            """)
            counts = dict(cur.fetchall())
            print("\nWarehouse table check:")
            for schema, expected in EXPECTED.items():
                actual = counts.get(schema, 0)
                status = "OK" if actual == expected else "CHECK"
                print(f"  [{status}] {schema}: {actual} tables (expected {expected})")

            total = sum(counts.values())
            print(f"\nTotal warehouse tables found: {total} (expected 16)")
            if total == 16 and all(counts.get(s, 0) == n for s, n in EXPECTED.items()):
                print("[SUCCESS] Ready to test a small CMS staging load next.")
            else:
                print("[NOTE] Connected, but schema counts differ. Review the SQL schema before loading.")
        finally:
            cn.close()
    except pyodbc.Error as exc:
        print("\n[ERROR] Could not connect or query SQL Server.")
        print(str(exc))
        print("Check: SQL Server service running; server=localhost; database exists;")
        print("Windows user has access; and ODBC Driver 18 is installed.")
        sys.exit(1)


if __name__ == "__main__":
    main()
