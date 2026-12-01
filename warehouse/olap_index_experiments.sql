-- Draft for the approved lab only. Run with sqlcmd -b and -v Variant=<value>.
-- Use COLUMNSTORE, ROWSTORE, or RESET. Measure each index separately.
IF DB_NAME() <> N'ITCS544_CMS_OLAP_LAB'
    THROW 51000, 'Connect to the approved OLAP lab database.', 1;

SET LOCK_TIMEOUT 2000;
DECLARE @Variant SYSNAME = N'$(Variant)';

IF @Variant NOT IN (N'COLUMNSTORE', N'ROWSTORE', N'RESET')
    THROW 51001, 'Specify COLUMNSTORE, ROWSTORE, or RESET.', 1;

IF @Variant = N'RESET'
BEGIN
    DROP INDEX IF EXISTS NCCI_Lab_FactPayment ON dw.FactPayment;
    DROP INDEX IF EXISTS IX_Lab_FactPayment_GeographyNature ON dw.FactPayment;
    RETURN;
END;

IF EXISTS (
    SELECT 1
    FROM sys.indexes AS IX
    WHERE IX.object_id = OBJECT_ID(N'dw.FactPayment')
        AND IX.name IN (
            N'NCCI_Lab_FactPayment',
            N'IX_Lab_FactPayment_GeographyNature',
            N'CX_Lab_FactPayment_PaymentDate'
        )
)
    THROW 51002, 'Start from the stock lab rowstore layout.', 1;

IF @Variant = N'COLUMNSTORE'
    CREATE NONCLUSTERED COLUMNSTORE INDEX NCCI_Lab_FactPayment
        ON dw.FactPayment (
              PaymentKey
            , DateKey
            , GeographyKey
            , NatureKey
            , RecipientKey
            , CompanyKey
            , PaymentAmountUSD
        )
        WITH (MAXDOP = 2);
ELSE
    CREATE NONCLUSTERED INDEX IX_Lab_FactPayment_GeographyNature
        ON dw.FactPayment (GeographyKey, NatureKey)
        INCLUDE (PaymentAmountUSD)
        WITH (MAXDOP = 2);
