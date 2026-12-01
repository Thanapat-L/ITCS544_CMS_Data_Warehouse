-- Draft for the approved lab only. Run with sqlcmd -b and -v Variant=<value>.
-- CONTROL builds the unpartitioned layout. Measure it before PARTITIONED.
IF DB_NAME() <> N'ITCS544_CMS_OLAP_LAB'
    THROW 51010, 'Connect to the approved OLAP lab database.', 1;

SET XACT_ABORT ON;
SET LOCK_TIMEOUT 2000;
DECLARE @Variant SYSNAME = N'$(Variant)';

IF @Variant NOT IN (N'CONTROL', N'PARTITIONED')
    THROW 51011, 'Specify CONTROL or PARTITIONED.', 1;

IF EXISTS (
    SELECT 1
    FROM sys.indexes AS IX
    WHERE IX.object_id = OBJECT_ID(N'dw.FactPayment')
        AND IX.name IN (N'NCCI_Lab_FactPayment', N'IX_Lab_FactPayment_GeographyNature')
)
    THROW 51012, 'Remove experimental index candidates before partition testing.', 1;

IF @Variant = N'CONTROL'
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM sys.indexes AS IX
        WHERE IX.object_id = OBJECT_ID(N'dw.FactPayment')
            AND IX.name = N'PK__FactPaym__A7050C0E71CB6D4B'
            AND IX.is_primary_key = 1
            AND IX.type = 1
    )
        THROW 51013, 'The stock lab fact primary key was not found.', 1;

    BEGIN TRANSACTION;
    ALTER TABLE dw.BridgePaymentProduct DROP CONSTRAINT FK__BridgePay__Payme__71D1E811;
    ALTER TABLE dw.FactPayment DROP CONSTRAINT PK__FactPaym__A7050C0E71CB6D4B;
    CREATE CLUSTERED INDEX CX_Lab_FactPayment_PaymentDate
        ON dw.FactPayment (PaymentKey, DateKey)
        WITH (MAXDOP = 2) ON [PRIMARY];
    ALTER TABLE dw.FactPayment ADD CONSTRAINT PK_Lab_FactPayment
        PRIMARY KEY NONCLUSTERED (PaymentKey)
        WITH (MAXDOP = 2) ON [PRIMARY];
    ALTER TABLE dw.BridgePaymentProduct WITH CHECK ADD CONSTRAINT FK_Lab_Bridge_FactPayment
        FOREIGN KEY (PaymentKey) REFERENCES dw.FactPayment (PaymentKey);
    COMMIT TRANSACTION;
    RETURN;
END;

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes AS IX
    INNER JOIN sys.filegroups AS FG
        ON IX.data_space_id = FG.data_space_id
    WHERE IX.object_id = OBJECT_ID(N'dw.FactPayment')
        AND IX.name = N'CX_Lab_FactPayment_PaymentDate'
        AND FG.name = N'PRIMARY'
)
    THROW 51014, 'Build and measure the unpartitioned control first.', 1;

BEGIN TRANSACTION;
CREATE PARTITION FUNCTION PF_Lab_FactPayment_Monthly (INT)
    AS RANGE RIGHT FOR VALUES (
          20250101, 20250201, 20250301, 20250401, 20250501, 20250601
        , 20250701, 20250801, 20250901, 20251001, 20251101, 20251201
        , 20260101
    );
CREATE PARTITION SCHEME PS_Lab_FactPayment_Monthly
    AS PARTITION PF_Lab_FactPayment_Monthly ALL TO ([PRIMARY]);
CREATE CLUSTERED INDEX CX_Lab_FactPayment_PaymentDate
    ON dw.FactPayment (PaymentKey, DateKey)
    WITH (DROP_EXISTING = ON, MAXDOP = 2)
    ON PS_Lab_FactPayment_Monthly (DateKey);
COMMIT TRANSACTION;
