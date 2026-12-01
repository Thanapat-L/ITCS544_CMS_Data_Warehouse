:ON ERROR EXIT
IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
    THROW 51072, 'Deploy recipient snapshots only in an isolated ITCS544 database.', 1;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('dw.DimRecipient') AND name = 'IX_Recipient_BK_Effective'
)
    CREATE INDEX IX_Recipient_BK_Effective ON dw.DimRecipient (RecipientBK, EffectiveFromUtc)
        INCLUDE (EffectiveToUtc, IsCurrent);

IF TYPE_ID(N'dw.RecipientSnapshot') IS NULL
    EXEC(N'CREATE TYPE dw.RecipientSnapshot AS TABLE (
          RecipientBK VARCHAR(100) NOT NULL PRIMARY KEY
        , RecipientType NVARCHAR(120) NULL
        , ProfileID VARCHAR(30) NULL
        , RecipientNPI VARCHAR(10) NULL
        , FirstName NVARCHAR(160) NULL
        , LastName NVARCHAR(160) NULL
        , DisplayName NVARCHAR(500) NULL
        , PrimarySpecialty NVARCHAR(500) NULL
        , Taxonomy1 NVARCHAR(100) NULL
        , ProfileSourceMatched BIT NOT NULL
    );');
GO

CREATE OR ALTER PROCEDURE dw.ApplyRecipientSnapshot
      @Snapshot dw.RecipientSnapshot READONLY
    , @EffectiveUtc DATETIME2(0)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST') OR @EffectiveUtc IS NULL
        OR @EffectiveUtc <> CONVERT(DATE, @EffectiveUtc)
        THROW 51073, 'An isolated database and effective UTC date at midnight are required.', 1;

    BEGIN TRY
        BEGIN TRANSACTION;

        DECLARE @LockResult INT;
        EXEC @LockResult = sys.sp_getapplock
             @Resource = N'ITCS544 recipient snapshot'
           , @LockMode = N'Exclusive', @LockOwner = N'Transaction', @LockTimeout = 10000;
        IF @LockResult < 0
            THROW 51074, 'Could not acquire the recipient snapshot lock.', 1;

        SELECT
              RS.RecipientBK AS RecipientBK
            , DR.RecipientKey AS PreviousKey
            , DR.EffectiveFromUtc AS PreviousEffectiveUtc
            , CAST(CASE WHEN DR.RecipientKey IS NULL OR EXISTS (
                SELECT RS.RecipientType, RS.ProfileID, RS.RecipientNPI, RS.FirstName, RS.LastName
                     , RS.DisplayName, RS.PrimarySpecialty, RS.Taxonomy1, RS.ProfileSourceMatched
                EXCEPT
                SELECT DR.RecipientType, DR.ProfileID, DR.RecipientNPI, DR.FirstName, DR.LastName
                     , DR.DisplayName, DR.PrimarySpecialty, DR.Taxonomy1, DR.ProfileSourceMatched
              ) THEN 1 ELSE 0 END AS BIT) AS HasChange
        INTO #RecipientChanges
        FROM @Snapshot AS RS
        OUTER APPLY (
            SELECT TOP (1) D.*
            FROM dw.DimRecipient AS D WITH (UPDLOCK, HOLDLOCK)
            WHERE D.RecipientBK = RS.RecipientBK
                AND (D.IsCurrent = 1 OR (
                    D.EffectiveFromUtc <= @EffectiveUtc AND @EffectiveUtc < D.EffectiveToUtc
                ))
            ORDER BY D.IsCurrent, D.EffectiveFromUtc DESC
        ) AS DR;

        IF EXISTS (
            SELECT 1 FROM #RecipientChanges AS RC
            LEFT JOIN dw.DimRecipient AS DR ON DR.RecipientKey = RC.PreviousKey
            WHERE @EffectiveUtc < RC.PreviousEffectiveUtc
                OR (RC.HasChange = 1 AND @EffectiveUtc = RC.PreviousEffectiveUtc)
                OR (RC.HasChange = 1 AND DR.IsCurrent = 0)
                OR (RC.PreviousKey IS NULL AND EXISTS (
                    SELECT 1 FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = RC.RecipientBK
                ))
        )
            THROW 51075, 'Snapshot timestamp conflicts with recipient history.', 1;

        IF EXISTS (
            SELECT 1
            FROM #RecipientChanges AS RC
            INNER JOIN dw.FactPayment AS FP ON FP.RecipientKey = RC.PreviousKey
            INNER JOIN dw.DimDate AS DD ON DD.DateKey = FP.DateKey
            WHERE RC.HasChange = 1 AND DD.FullDate >= @EffectiveUtc
        )
            THROW 51076, 'Snapshot would move a payment already linked to an earlier version.', 1;

        UPDATE DR
        SET DR.EffectiveToUtc = @EffectiveUtc
          , DR.IsCurrent = 0
        FROM dw.DimRecipient AS DR
        INNER JOIN #RecipientChanges AS RC ON DR.RecipientKey = RC.PreviousKey
        WHERE RC.HasChange = 1;

        INSERT INTO dw.DimRecipient (
              RecipientBK, RecipientType, ProfileID, RecipientNPI, FirstName, LastName
            , DisplayName, PrimarySpecialty, Taxonomy1, ProfileSourceMatched
            , EffectiveFromUtc, EffectiveToUtc, IsCurrent
        )
        SELECT
              RS.RecipientBK, RS.RecipientType, RS.ProfileID, RS.RecipientNPI, RS.FirstName, RS.LastName
            , RS.DisplayName, RS.PrimarySpecialty, RS.Taxonomy1, RS.ProfileSourceMatched
            , @EffectiveUtc, NULL, 1
        FROM @Snapshot AS RS
        INNER JOIN #RecipientChanges AS RC ON RC.RecipientBK = RS.RecipientBK
        WHERE RC.HasChange = 1;

        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
END;
GO
