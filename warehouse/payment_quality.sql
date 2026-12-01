:ON ERROR EXIT
IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
    THROW 51110, 'Deploy payment quality checks only in an isolated ITCS544 database.', 1;
GO
IF COL_LENGTH('stg.GeneralPayment', 'PayloadSHA256') IS NULL
    ALTER TABLE stg.GeneralPayment ADD PayloadSHA256 CHAR(64) NULL, DuplicateOf BIGINT NULL;
IF OBJECT_ID('audit.PaymentException', 'U') IS NULL
    CREATE TABLE audit.PaymentException (
          EtlRunID BIGINT NOT NULL
        , StagingRowKey BIGINT NOT NULL
        , Issue VARCHAR(40) NOT NULL
        , AmountUSD DECIMAL(20,2) NULL
        , PRIMARY KEY (EtlRunID, StagingRowKey)
    );
GO
CREATE OR ALTER PROCEDURE stg.CheckPaymentQuality
      @RunID BIGINT
    , @Blocked BIT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
        THROW 51110, 'Run payment quality checks only in an isolated ITCS544 database.', 1;
    IF NOT EXISTS (
        SELECT 1 FROM audit.EtlRun AS ER
        WHERE ER.EtlRunID = @RunID AND ER.RunMode = 'FULL_STAGE' AND ER.RunStatus = 'RUNNING'
    )
        THROW 51111, 'An active staging run is required.', 1;

    SELECT
          GP.SourceRecordID AS SourceRecordID
        , MIN(GP.StagingRowKey) AS FirstKey
        , CAST(CASE WHEN MIN(COALESCE(GP.PayloadSHA256, '')) <> ''
            AND MIN(COALESCE(GP.PayloadSHA256, '')) = MAX(COALESCE(GP.PayloadSHA256, ''))
            THEN 0 ELSE 1 END AS BIT) AS HasConflict
    INTO #Duplicate
    FROM stg.GeneralPayment AS GP
    WHERE GP.EtlRunID = @RunID
    GROUP BY GP.SourceRecordID
    HAVING COUNT_BIG(*) > 1;

    UPDATE GP SET DuplicateOf = D.FirstKey
    FROM stg.GeneralPayment AS GP
    INNER JOIN #Duplicate AS D ON GP.SourceRecordID = D.SourceRecordID
    WHERE GP.EtlRunID = @RunID AND GP.StagingRowKey <> D.FirstKey AND D.HasConflict = 0;

    SELECT
          GP.StagingRowKey AS StagingRowKey
        , GP.SourceRecordID AS SourceRecordID
        , QA.AmountUSD AS AmountUSD
        , V.Issue AS Issue
    INTO #Issue
    FROM stg.GeneralPayment AS GP
    LEFT JOIN #Duplicate AS D ON GP.SourceRecordID = D.SourceRecordID
    CROSS APPLY (VALUES (
          TRY_CONVERT(DECIMAL(20,2), NULLIF(GP.AmountRaw, ''))
        , COALESCE(TRY_CONVERT(DATE, NULLIF(GP.PaymentDateRaw, ''), 101),
                   TRY_CONVERT(DATE, NULLIF(GP.PaymentDateRaw, ''), 23))
        , TRY_CONVERT(SMALLINT, GP.ProgramYearRaw)
        , TRY_CONVERT(INT, GP.PaymentsIncludedRaw)
    )) AS QA(AmountUSD, PaymentDate, ProgramYear, PaymentsIncluded)
    CROSS APPLY (VALUES (
        CASE
            WHEN NULLIF(GP.SourceRecordID, '') IS NULL THEN 'missing_record_id'
            WHEN D.HasConflict = 1 THEN 'conflicting_duplicate'
            WHEN QA.AmountUSD IS NULL THEN 'invalid_amount'
            WHEN QA.PaymentDate IS NULL OR QA.PaymentDate < '19000101' THEN 'invalid_date'
            WHEN QA.ProgramYear IS NULL OR QA.ProgramYear NOT BETWEEN 2000 AND 2100 THEN 'invalid_program_year'
            WHEN GP.PaymentsIncludedRaw IS NOT NULL AND (QA.PaymentsIncluded IS NULL OR QA.PaymentsIncluded < 0)
                THEN 'invalid_payment_count'
            WHEN GP.DuplicateOf IS NOT NULL THEN 'identical_duplicate'
            WHEN QA.AmountUSD < 0 THEN 'negative_payment_retained'
            WHEN QA.AmountUSD = 0 THEN 'zero_payment_retained'
            WHEN QA.AmountUSD >= 100000 THEN 'high_payment_retained'
        END
    )) AS V(Issue)
    WHERE GP.EtlRunID = @RunID AND V.Issue IS NOT NULL;

    INSERT INTO audit.PaymentException (EtlRunID, StagingRowKey, Issue, AmountUSD)
    SELECT @RunID, I.StagingRowKey, I.Issue, I.AmountUSD
    FROM #Issue AS I
    WHERE NOT EXISTS (
        SELECT 1 FROM audit.PaymentException AS PE
        WHERE PE.EtlRunID = @RunID AND PE.StagingRowKey = I.StagingRowKey
    );

    -- Keep exception records and source rows even when a run is blocked.
    INSERT INTO audit.RejectedPayment (EtlRunID, SourceRecordID, RejectionReason)
    SELECT @RunID, I.SourceRecordID, CONCAT(I.Issue, ' at staging key ', I.StagingRowKey)
    FROM #Issue AS I
    WHERE I.Issue NOT LIKE '%[_]retained'
        AND NOT EXISTS (
            SELECT 1 FROM audit.RejectedPayment AS RP
            WHERE RP.EtlRunID = @RunID AND RP.RejectionReason = CONCAT(I.Issue, ' at staging key ', I.StagingRowKey)
        );

    SET @Blocked = CASE WHEN EXISTS (
        SELECT 1 FROM #Issue AS I
        WHERE I.Issue NOT LIKE '%[_]retained' AND I.Issue <> 'identical_duplicate'
    ) THEN 1 ELSE 0 END;

    INSERT INTO audit.QualityMetric (EtlRunID, DatasetName, MetricName, BeforeCount, AfterCount, Explanation)
    SELECT @RunID, 'general_payments', I.Issue, COUNT_BIG(*),
           CASE WHEN I.Issue LIKE '%[_]retained' THEN COUNT_BIG(*) ELSE 0 END,
           N'One issue per staged row in priority order. Blocking issues stop the warehouse load.'
    FROM #Issue AS I
    WHERE NOT EXISTS (
        SELECT 1 FROM audit.QualityMetric AS QM
        WHERE QM.EtlRunID = @RunID AND QM.DatasetName = 'general_payments' AND QM.MetricName = I.Issue
    )
    GROUP BY I.Issue;
END;
GO
