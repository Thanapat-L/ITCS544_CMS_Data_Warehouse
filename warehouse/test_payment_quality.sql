:ON ERROR EXIT
IF DB_NAME() <> N'ITCS544_CMS_TEST'
    THROW 51120, 'Run the payment quality test in ITCS544_CMS_TEST.', 1;
SET NOCOUNT ON;
SET XACT_ABORT ON;
BEGIN TRANSACTION;

INSERT INTO audit.EtlRun (RunMode, RunStatus, RowsRead, RowsAccepted, RowsRejected)
VALUES ('FULL_STAGE', 'RUNNING', 6, 0, 0);
DECLARE @RunID BIGINT = SCOPE_IDENTITY(), @Blocked BIT;

INSERT INTO stg.GeneralPayment (
    EtlRunID, SourceRecordID, PayloadSHA256, AmountRaw, PaymentDateRaw, ProgramYearRaw, PaymentsIncludedRaw
)
VALUES
      (@RunID, 'CONFLICT', REPLICATE('a', 64), '1', '2025-01-01', '2025', '1')
    , (@RunID, 'CONFLICT', REPLICATE('b', 64), '1', '2025-01-01', '2025', '1')
    , (@RunID, 'BAD-AMOUNT', NULL, 'invalid', '2025-01-01', '2025', '1')
    , (@RunID, 'BAD-DATE', NULL, '1', 'invalid', '2025', '1')
    , (@RunID, 'BAD-YEAR', NULL, '1', '2025-01-01', NULL, '1')
    , (@RunID, 'BAD-COUNT', NULL, '1', '2025-01-01', '2025', '-1');

EXEC stg.CheckPaymentQuality @RunID, @Blocked OUTPUT;
IF @Blocked <> 1
    THROW 51121, 'Conflicting and invalid payments must block the load.', 1;
EXEC stg.CheckPaymentQuality @RunID, @Blocked OUTPUT;
IF @Blocked <> 1
    OR (SELECT COUNT_BIG(*) FROM audit.RejectedPayment WHERE EtlRunID = @RunID) <> 6
    OR (SELECT COUNT_BIG(*) FROM audit.QualityMetric WHERE EtlRunID = @RunID) <> 5
    OR EXISTS (SELECT 1 FROM stg.GeneralPayment WHERE EtlRunID = @RunID AND DuplicateOf IS NOT NULL)
    OR (SELECT COUNT_BIG(*) FROM audit.PaymentException WHERE EtlRunID = @RunID AND Issue = 'conflicting_duplicate') <> 2
    OR EXISTS (SELECT 1 FROM dw.FactPayment WHERE Record_ID IN ('CONFLICT', 'BAD-AMOUNT', 'BAD-DATE', 'BAD-YEAR', 'BAD-COUNT'))
    THROW 51122, 'Conflict or invalid-payment audit failed.', 1;

SELECT Issue, COUNT_BIG(*) AS RowsFlagged
FROM audit.PaymentException
WHERE EtlRunID = @RunID
GROUP BY Issue
ORDER BY Issue;
PRINT 'PASS: conflicting records and invalid values blocked; audit replay added no rows';
ROLLBACK TRANSACTION;
