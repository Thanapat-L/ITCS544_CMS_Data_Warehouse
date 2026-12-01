:ON ERROR EXIT
/*
ITCS544 FULL ETL: warehouse batch transform.
Run only through 07_full_etl.py. Creates/updates dbo.usp_ITCS544_LoadBatch,
adds necessary STAGING indexes (if missing). No source CSV reads.
Data changes happen only when the procedure is EXECUTED.
*/
IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
    THROW 51083, 'Deploy the batch loader only in an isolated ITCS544 database.', 1;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_StgProfile_ID' AND object_id=OBJECT_ID('stg.RecipientProfile'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_StgProfile_ID ON stg.RecipientProfile(ProfileID) WHERE ProfileID IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_StgProduct_Record' AND object_id=OBJECT_ID('stg.PaymentProduct'))
    CREATE NONCLUSTERED INDEX IX_StgProduct_Record ON stg.PaymentProduct(SourceRecordID);
GO
CREATE OR ALTER PROCEDURE dbo.usp_ITCS544_LoadBatch
    @RunID BIGINT,
    @BatchSize INT = 20000,
    @RowsProcessed INT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
        THROW 51083, 'Run the batch loader only in an isolated ITCS544 database.', 1;
    IF @BatchSize < 1 OR @BatchSize > 100000
        THROW 53001,'Batch size must be between 1 and 100000.',1;
    DECLARE @LastStagingKey BIGINT;
    DECLARE @NextStagingKey BIGINT;
    DECLARE @StageCount BIGINT, @FactCount BIGINT, @ProductCount BIGINT, @BridgeCount BIGINT;
    DECLARE @StageSum DECIMAL(38,2), @FactSum DECIMAL(38,2);
    SET @RowsProcessed=0;

    BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @LockResult INT;
    EXEC @LockResult = sys.sp_getapplock
          @Resource = N'ITCS544 recipient snapshot'
        , @LockMode = N'Exclusive', @LockOwner = N'Transaction', @LockTimeout = 10000;
    IF @LockResult < 0
        THROW 53011, 'Could not acquire the recipient warehouse lock.', 1;

    SELECT @LastStagingKey=RowsRead
    FROM audit.EtlRun WITH (UPDLOCK,HOLDLOCK)
    WHERE EtlRunID=@RunID AND RunMode='FULL_DW' AND RunStatus='RUNNING';
    IF @LastStagingKey IS NULL
        THROW 53002,'No active FULL_DW run found.',1;

    SELECT TOP (@BatchSize) *
    INTO #S
    FROM stg.GeneralPayment WITH (READCOMMITTEDLOCK)
    WHERE StagingRowKey>@LastStagingKey AND DuplicateOf IS NULL
    ORDER BY StagingRowKey;
    SELECT @StageCount=COUNT_BIG(*),@NextStagingKey=MAX(StagingRowKey) FROM #S;
    IF @StageCount=0
    BEGIN
        COMMIT TRANSACTION;
        RETURN;
    END;
    IF EXISTS (SELECT 1 FROM #S WHERE NULLIF(SourceRecordID,'') IS NULL)
        THROW 53003,'Blank payment Record_ID detected; warehouse batch not committed.',1;
    IF EXISTS (SELECT 1 FROM #S WHERE TRY_CONVERT(DECIMAL(20,2),AmountRaw) IS NULL
       OR COALESCE(TRY_CONVERT(DATE,PaymentDateRaw,101),TRY_CONVERT(DATE,PaymentDateRaw,23)) IS NULL
       OR TRY_CONVERT(SMALLINT,ProgramYearRaw) IS NULL
       OR TRY_CONVERT(SMALLINT,ProgramYearRaw) NOT BETWEEN 2000 AND 2100
       OR (PaymentsIncludedRaw IS NOT NULL AND (TRY_CONVERT(INT,PaymentsIncludedRaw) IS NULL
                OR TRY_CONVERT(INT,PaymentsIncludedRaw)<0)))
        THROW 53004,'Invalid amount/date/year/payment count. Warehouse batch not committed.',1;

    SELECT p.SourceRecordID,p.ProfileID,p.RecipientNPI,
      COALESCE(p.RecipientType, r.ProfileType) AS RecipientType,p.TeachingHospitalID,p.TeachingHospitalName,
      p.RecipientCity,p.RecipientState,p.RecipientCountry,p.CompanyID,p.CompanyName,p.CompanyState,
      p.CompanyCountry,p.NatureName,p.FormName,p.DisputeStatus,p.ChangeType,
      TRY_CONVERT(DECIMAL(20,2),p.AmountRaw) AS AmountUSD,
      COALESCE(TRY_CONVERT(DATE,p.PaymentDateRaw,101),TRY_CONVERT(DATE,p.PaymentDateRaw,23)) AS PaymentDate,
      TRY_CONVERT(INT,p.PaymentsIncludedRaw) AS PaymentsIncluded,
      TRY_CONVERT(SMALLINT,p.ProgramYearRaw) AS ProgramYear,
      CASE WHEN NULLIF(p.ProfileID,'') IS NOT NULL THEN CONCAT('PROFILE:',p.ProfileID)
           WHEN NULLIF(p.TeachingHospitalID,'') IS NOT NULL THEN CONCAT('HOSPITAL:',p.TeachingHospitalID)
           WHEN NULLIF(p.RecipientNPI,'') IS NOT NULL THEN CONCAT('NPI:',p.RecipientNPI)
           ELSE CONCAT('RECORD:',p.SourceRecordID) END AS RecipientBK,
      CASE WHEN NULLIF(p.CompanyID,'') IS NOT NULL THEN CONCAT('ID:',p.CompanyID)
           WHEN NULLIF(p.CompanyName,'') IS NOT NULL THEN CONCAT('NAME:',
                 CONVERT(CHAR(64),HASHBYTES('SHA2_256',CONVERT(NVARCHAR(MAX),
                    CONCAT(UPPER(COALESCE(p.CompanyName,N'')),N'|',
                           UPPER(COALESCE(p.CompanyState,N'')),N'|',
                           UPPER(COALESCE(p.CompanyCountry,N''))))),2))
           ELSE 'UNKNOWN' END AS CompanyBK,
      CONVERT(CHAR(64),HASHBYTES('SHA2_256',CONVERT(NVARCHAR(MAX),
          CONCAT(N'COUNTRY:',UPPER(COALESCE(p.RecipientCountry,N'[NULL]')),
                 N'|STATE:',UPPER(COALESCE(p.RecipientState,N'[NULL]')),
                 N'|CITY:',UPPER(COALESCE(p.RecipientCity,N'[NULL]'))))),2) AS GeographyBK,
      COALESCE(NULLIF(p.NatureName,N''),N'[Not reported]') AS NatureNormalized,
      COALESCE(NULLIF(p.FormName,N''),N'[Not reported]') AS FormNormalized,
      p.RecipientNPI AS EnrichedNPI,
      COALESCE(NULLIF(r.FirstName,N''),p.RecipientFirstName) AS EnrichedFirstName,
      COALESCE(NULLIF(r.LastName,N''),p.RecipientLastName) AS EnrichedLastName,
      COALESCE(NULLIF(r.PrimarySpecialty,N''),p.RecipientSpecialty) AS EnrichedSpecialty,
      r.Taxonomy1,
      CAST(CASE WHEN r.ProfileID IS NULL THEN 0 ELSE 1 END AS BIT) AS ProfileMatched
    INTO #P
    FROM #S p LEFT JOIN stg.RecipientProfile r ON p.ProfileID=r.ProfileID;
    IF (SELECT COUNT_BIG(*) FROM #P)<>@StageCount
        THROW 53005,'Recipient join multiplied the number of payments.',1;
    CREATE UNIQUE CLUSTERED INDEX IX_P_ON_ID ON #P(SourceRecordID);
    SELECT @StageSum=SUM(CONVERT(DECIMAL(38,2),AmountUSD)) FROM #P;

    ;WITH c AS (
        SELECT *, ROW_NUMBER() OVER(PARTITION BY RecipientBK ORDER BY ProfileMatched DESC,SourceRecordID) rn FROM #P
    )
    INSERT INTO dw.DimRecipient(RecipientBK,RecipientType,ProfileID,RecipientNPI,FirstName,LastName,
            DisplayName,PrimarySpecialty,Taxonomy1,ProfileSourceMatched,EffectiveFromUtc)
    SELECT c.RecipientBK,c.RecipientType,c.ProfileID,c.EnrichedNPI,c.EnrichedFirstName,c.EnrichedLastName,
       COALESCE(NULLIF(c.TeachingHospitalName,N''),NULLIF(LTRIM(RTRIM(CONCAT(
          COALESCE(c.EnrichedFirstName,N''),N' ',COALESCE(c.EnrichedLastName,N'')))),N''),N'[Unknown recipient]'),
       c.EnrichedSpecialty,c.Taxonomy1,c.ProfileMatched,CONVERT(DATETIME2(0),'19000101')
    FROM c WHERE rn=1 AND NOT EXISTS (
        SELECT 1 FROM dw.DimRecipient t WITH(UPDLOCK,HOLDLOCK)
        WHERE t.RecipientBK=c.RecipientBK);

    IF EXISTS (
        SELECT 1
        FROM #P AS P
        OUTER APPLY (
            SELECT COUNT_BIG(*) AS VersionCount
            FROM dw.DimRecipient AS DR
            WHERE DR.RecipientBK = P.RecipientBK
                AND DR.EffectiveFromUtc <= P.PaymentDate
                AND (DR.EffectiveToUtc IS NULL OR P.PaymentDate < DR.EffectiveToUtc)
        ) AS V
        WHERE V.VersionCount <> 1
    )
        THROW 53010, 'Each payment date must match exactly one recipient version.', 1;

    ;WITH c AS (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY CompanyBK ORDER BY SourceRecordID) rn FROM #P
    )
    INSERT INTO dw.DimCompany(CompanyBK,CompanyName,CompanyState,CompanyCountry)
    SELECT c.CompanyBK,c.CompanyName,c.CompanyState,c.CompanyCountry
    FROM c WHERE rn=1 AND NOT EXISTS (
        SELECT 1 FROM dw.DimCompany t WITH(UPDLOCK,HOLDLOCK) WHERE t.CompanyBK=c.CompanyBK);

    INSERT INTO dw.DimDate(DateKey,FullDate,CalendarYear,CalendarQuarter,MonthNumber,MonthName,DayOfMonth)
    SELECT DISTINCT CONVERT(INT,CONVERT(CHAR(8),p.PaymentDate,112)),p.PaymentDate,
           YEAR(p.PaymentDate),DATEPART(QUARTER,p.PaymentDate),MONTH(p.PaymentDate),
           DATENAME(MONTH,p.PaymentDate),DAY(p.PaymentDate)
    FROM #P p WHERE NOT EXISTS (SELECT 1 FROM dw.DimDate d WHERE d.FullDate=p.PaymentDate);

    ;WITH c AS (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY GeographyBK ORDER BY SourceRecordID) rn FROM #P
    )
    INSERT INTO dw.DimGeography(GeographyBK,RecipientCity,RecipientState,RecipientCountry)
    SELECT c.GeographyBK,c.RecipientCity,c.RecipientState,c.RecipientCountry
    FROM c WHERE rn=1 AND NOT EXISTS(
        SELECT 1 FROM dw.DimGeography t WITH(UPDLOCK,HOLDLOCK) WHERE t.GeographyBK=c.GeographyBK);

    INSERT INTO dw.DimPaymentNature(NatureName)
    SELECT DISTINCT p.NatureNormalized FROM #P p
    WHERE NOT EXISTS(SELECT 1 FROM dw.DimPaymentNature d WHERE d.NatureName=p.NatureNormalized);
    INSERT INTO dw.DimPaymentForm(FormName)
    SELECT DISTINCT p.FormNormalized FROM #P p
    WHERE NOT EXISTS(SELECT 1 FROM dw.DimPaymentForm d WHERE d.FormName=p.FormNormalized);

    SELECT DISTINCT sp.SourceRecordID,sp.ProductPosition,sp.ProductType,sp.ProductCategory,
           sp.ProductName,sp.ProductNDC,sp.ProductPDI,
           CONVERT(CHAR(64),HASHBYTES('SHA2_256',CONVERT(NVARCHAR(MAX),
             CONCAT(N'TYPE:',COALESCE(sp.ProductType,N'[NULL]'),
                    N'|CAT:',COALESCE(sp.ProductCategory,N'[NULL]'),
                    N'|NAME:',COALESCE(sp.ProductName,N'[NULL]'),
                    N'|NDC:',COALESCE(sp.ProductNDC,N'[NULL]'),
                    N'|PDI:',COALESCE(sp.ProductPDI,N'[NULL]')))),2) AS ProductBK
    INTO #Prod FROM stg.PaymentProduct sp JOIN #P p ON sp.SourceRecordID=p.SourceRecordID;

    IF EXISTS (SELECT 1 FROM #Prod GROUP BY SourceRecordID,ProductPosition HAVING COUNT_BIG(*)>1)
       THROW 53006,'Duplicate product slot for a single payment.',1;
    SELECT @ProductCount=COUNT_BIG(*) FROM #Prod;
    ;WITH c AS (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY ProductBK ORDER BY SourceRecordID,ProductPosition) rn
        FROM #Prod
    )
    INSERT INTO dw.DimProduct(ProductBK,ProductType,ProductCategory,ProductName,ProductNDC,ProductPDI)
    SELECT c.ProductBK,c.ProductType,c.ProductCategory,c.ProductName,c.ProductNDC,c.ProductPDI
    FROM c WHERE rn=1 AND NOT EXISTS(
        SELECT 1 FROM dw.DimProduct d WITH(UPDLOCK,HOLDLOCK) WHERE d.ProductBK=c.ProductBK);

    INSERT INTO dw.FactPayment(Record_ID,RecipientKey,CompanyKey,DateKey,GeographyKey,NatureKey,FormKey,
                              PaymentAmountUSD,PaymentsIncluded,ProgramYear,DisputeStatus,ChangeType)
    SELECT p.SourceRecordID,r.RecipientKey,c.CompanyKey,d.DateKey,g.GeographyKey,n.NatureKey,
           f.FormKey,p.AmountUSD,p.PaymentsIncluded,p.ProgramYear,p.DisputeStatus,p.ChangeType
    FROM #P p
    JOIN dw.DimRecipient r ON p.RecipientBK=r.RecipientBK
        AND r.EffectiveFromUtc <= p.PaymentDate
        AND (r.EffectiveToUtc IS NULL OR p.PaymentDate < r.EffectiveToUtc)
    JOIN dw.DimCompany c ON p.CompanyBK=c.CompanyBK
    JOIN dw.DimDate d ON p.PaymentDate=d.FullDate
    JOIN dw.DimGeography g ON p.GeographyBK=g.GeographyBK
    JOIN dw.DimPaymentNature n ON p.NatureNormalized=n.NatureName
    JOIN dw.DimPaymentForm f ON p.FormNormalized=f.FormName;
    SET @FactCount=@@ROWCOUNT;
    IF @FactCount<>@StageCount
        THROW 53007,'Fact row count does not equal input batch size.',1;
    SELECT @FactSum=SUM(CONVERT(DECIMAL(38,2),PaymentAmountUSD))
    FROM dw.FactPayment WHERE Record_ID IN (SELECT SourceRecordID FROM #P);
    IF @FactSum<>@StageSum
        THROW 53008,'Batch USD total differs between staging and DW.',1;

    INSERT INTO dw.BridgePaymentProduct(PaymentKey,ProductPosition,ProductKey)
    SELECT f.PaymentKey,p.ProductPosition,d.ProductKey
    FROM #Prod p JOIN dw.FactPayment f ON f.Record_ID=p.SourceRecordID
                 JOIN dw.DimProduct d ON d.ProductBK=p.ProductBK;
    SET @BridgeCount=@@ROWCOUNT;
    IF @BridgeCount<>@ProductCount
        THROW 53009,'Product bridge count differs from staging batch.',1;

    UPDATE audit.EtlRun SET RowsRead=@NextStagingKey,
           RowsAccepted=COALESCE(RowsAccepted,0)+@FactCount
    WHERE EtlRunID=@RunID;
    SET @RowsProcessed=CONVERT(INT,@StageCount);
    COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH;
END;
GO
