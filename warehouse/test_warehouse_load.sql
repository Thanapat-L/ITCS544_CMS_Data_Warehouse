:ON ERROR EXIT
IF DB_NAME() <> N'ITCS544_CMS_TEST'
    THROW 51089, 'Run the staged-payment test in ITCS544_CMS_TEST.', 1;
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET XACT_ABORT ON;
BEGIN TRANSACTION;

INSERT INTO audit.EtlRun (RunMode, RunStatus, RowsRead, RowsAccepted, RowsRejected)
VALUES ('FULL_DW', 'RUNNING', 0, 0, 0);
DECLARE @RunID BIGINT = SCOPE_IDENTITY(), @Rows INT;

INSERT INTO stg.GeneralPayment (
      SourceRecordID, ProfileID, RecipientSpecialty, CompanyID, CompanyName
    , RecipientState, AmountRaw, PaymentDateRaw, PaymentsIncludedRaw, ProgramYearRaw
)
VALUES ('TEST-PAYMENT-1', 'TEST-PROFILE', N'Neurology', 'TEST-COMPANY', N'Test Company',
        N'CA', N'25.00', N'2025-01-01', N'1', N'2025');
INSERT INTO stg.PaymentProduct (SourceRecordID, ProductPosition, ProductCategory)
VALUES ('TEST-PAYMENT-1', 1, N'Test Category');
EXEC dbo.usp_ITCS544_LoadBatch @RunID, 100, @Rows OUTPUT;

DECLARE @OldKey BIGINT = (SELECT FP.RecipientKey FROM dw.FactPayment AS FP WHERE FP.Record_ID = 'TEST-PAYMENT-1');
IF @Rows <> 1 OR @OldKey IS NULL
    THROW 51090, 'The first staged fact was not loaded.', 1;

DECLARE @New dw.RecipientSnapshot, @EffectiveUtc DATETIME2(0);
SELECT @EffectiveUtc = DATEADD(SECOND, 1, DR.EffectiveFromUtc)
FROM dw.DimRecipient AS DR WHERE DR.RecipientKey = @OldKey;
INSERT INTO @New (
      RecipientBK, RecipientType, ProfileID, RecipientNPI, FirstName, LastName
    , DisplayName, PrimarySpecialty, Taxonomy1, ProfileSourceMatched
)
SELECT
      DR.RecipientBK, DR.RecipientType, DR.ProfileID, DR.RecipientNPI, DR.FirstName, DR.LastName
    , DR.DisplayName, N'Cardiology', DR.Taxonomy1, DR.ProfileSourceMatched
FROM dw.DimRecipient AS DR
WHERE DR.RecipientKey = @OldKey;
EXEC dw.ApplyRecipientSnapshot @New, @EffectiveUtc;

INSERT INTO stg.GeneralPayment (
      SourceRecordID, ProfileID, RecipientSpecialty, CompanyID, CompanyName
    , RecipientState, AmountRaw, PaymentDateRaw, PaymentsIncludedRaw, ProgramYearRaw
)
VALUES ('TEST-PAYMENT-2', 'TEST-PROFILE', N'Cardiology', 'TEST-COMPANY', N'Test Company',
        N'CA', N'75.00', N'2025-07-01', N'1', N'2025');
EXEC dbo.usp_ITCS544_LoadBatch @RunID, 100, @Rows OUTPUT;
IF @Rows <> 1
    THROW 51091, 'The second staged fact was not loaded.', 1;
EXEC dbo.usp_ITCS544_LoadBatch @RunID, 100, @Rows OUTPUT;

IF @Rows <> 0
    OR (SELECT COUNT_BIG(*) FROM dw.FactPayment) <> 2
    OR (SELECT SUM(FP.PaymentAmountUSD) FROM dw.FactPayment AS FP) <> 100.00
    OR (SELECT COUNT_BIG(*) FROM dw.BridgePaymentProduct) <> 1
    OR NOT EXISTS (
        SELECT 1 FROM dw.FactPayment AS FP
        INNER JOIN dw.DimRecipient AS DR ON FP.RecipientKey = DR.RecipientKey
        WHERE FP.Record_ID = 'TEST-PAYMENT-1' AND DR.RecipientKey = @OldKey AND DR.IsCurrent = 0
    )
    OR NOT EXISTS (
        SELECT 1 FROM dw.FactPayment AS FP
        INNER JOIN dw.DimRecipient AS DR ON FP.RecipientKey = DR.RecipientKey
        WHERE FP.Record_ID = 'TEST-PAYMENT-2' AND DR.RecipientKey <> @OldKey AND DR.IsCurrent = 1
    )
    THROW 51092, 'Load checkpoint, reconciliation or fact key preservation failed.', 1;

SELECT
      FP.Record_ID AS Record_ID
    , FP.RecipientKey AS RecipientKey
    , DR.PrimarySpecialty AS PrimarySpecialty
    , DR.IsCurrent AS IsCurrent
    , FP.PaymentAmountUSD AS PaymentAmountUSD
FROM dw.FactPayment AS FP
INNER JOIN dw.DimRecipient AS DR ON FP.RecipientKey = DR.RecipientKey
ORDER BY FP.Record_ID;
PRINT 'PASS: 2 facts, USD 100.00, 1 association, history preserved, replay loaded 0';
ROLLBACK TRANSACTION;
