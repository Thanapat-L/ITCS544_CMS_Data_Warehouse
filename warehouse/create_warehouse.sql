:ON ERROR EXIT
-- Reconstructed from the live SQL Server catalog. Run in an empty isolated database.
IF DB_NAME() NOT IN (N'ITCS544_CMS_DEV', N'ITCS544_CMS_TEST')
    THROW 51070, 'Use an isolated ITCS544 development database.', 1;
IF EXISTS (SELECT 1 FROM sys.tables WHERE is_ms_shipped = 0)
    THROW 51071, 'Warehouse bootstrap requires an empty database.', 1;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET ARITHABORT ON;
SET NUMERIC_ROUNDABORT OFF;
BEGIN TRANSACTION;

EXEC(N'CREATE SCHEMA audit');
EXEC(N'CREATE SCHEMA dw');
EXEC(N'CREATE SCHEMA mart');
EXEC(N'CREATE SCHEMA stg');

CREATE TABLE audit.EtlRun (
      [EtlRunID] BIGINT IDENTITY(1, 1) NOT NULL
    , [StartedAtUtc] DATETIME2(0) NOT NULL CONSTRAINT [DF__EtlRun__StartedA__76969D2E] DEFAULT (sysutcdatetime())
    , [FinishedAtUtc] DATETIME2(0) NULL
    , [RunMode] VARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RunStatus] VARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RowsRead] BIGINT NULL
    , [RowsAccepted] BIGINT NULL
    , [RowsRejected] BIGINT NULL
    , [Notes] NVARCHAR(1000) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE audit.QualityMetric (
      [MetricID] BIGINT IDENTITY(1, 1) NOT NULL
    , [EtlRunID] BIGINT NOT NULL
    , [DatasetName] VARCHAR(80) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [MetricName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [BeforeCount] BIGINT NULL
    , [AfterCount] BIGINT NULL
    , [Explanation] NVARCHAR(800) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE audit.RejectedPayment (
      [RejectedID] BIGINT IDENTITY(1, 1) NOT NULL
    , [EtlRunID] BIGINT NULL
    , [SourceRecordID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RejectionReason] NVARCHAR(800) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RejectedAtUtc] DATETIME2(0) NOT NULL CONSTRAINT [DF__RejectedP__Rejec__7D439ABD] DEFAULT (sysutcdatetime())
);

CREATE TABLE dw.BridgePaymentProduct (
      [PaymentKey] BIGINT NOT NULL
    , [ProductPosition] TINYINT NOT NULL
    , [ProductKey] BIGINT NOT NULL
);

CREATE TABLE dw.DimCompany (
      [CompanyKey] INT IDENTITY(1, 1) NOT NULL
    , [CompanyBK] VARCHAR(80) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [CompanyName] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyState] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyCountry] NVARCHAR(150) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE dw.DimDate (
      [DateKey] INT NOT NULL
    , [FullDate] DATE NOT NULL
    , [CalendarYear] SMALLINT NOT NULL
    , [CalendarQuarter] TINYINT NOT NULL
    , [MonthNumber] TINYINT NOT NULL
    , [MonthName] NVARCHAR(20) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [DayOfMonth] TINYINT NOT NULL
);

CREATE TABLE dw.DimGeography (
      [GeographyKey] INT IDENTITY(1, 1) NOT NULL
    , [GeographyBK] CHAR(64) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RecipientCity] NVARCHAR(200) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientState] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientCountry] NVARCHAR(150) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE dw.DimPaymentForm (
      [FormKey] INT IDENTITY(1, 1) NOT NULL
    , [FormName] NVARCHAR(350) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
);

CREATE TABLE dw.DimPaymentNature (
      [NatureKey] INT IDENTITY(1, 1) NOT NULL
    , [NatureName] NVARCHAR(350) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
);

CREATE TABLE dw.DimProduct (
      [ProductKey] BIGINT IDENTITY(1, 1) NOT NULL
    , [ProductBK] CHAR(64) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [ProductType] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductCategory] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductName] NVARCHAR(600) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductNDC] NVARCHAR(180) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductPDI] NVARCHAR(180) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE dw.DimRecipient (
      [RecipientKey] BIGINT IDENTITY(1, 1) NOT NULL
    , [RecipientBK] VARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RecipientType] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProfileID] VARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientNPI] VARCHAR(10) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [FirstName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [LastName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [DisplayName] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [PrimarySpecialty] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [Taxonomy1] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProfileSourceMatched] BIT NOT NULL CONSTRAINT [DF__DimRecipi__Profi__5070F446] DEFAULT ((0))
    , [EffectiveFromUtc] DATETIME2(0) NOT NULL CONSTRAINT [DF__DimRecipi__Effec__5165187F] DEFAULT (sysutcdatetime())
    , [EffectiveToUtc] DATETIME2(0) NULL
    , [IsCurrent] BIT NOT NULL CONSTRAINT [DF__DimRecipi__IsCur__52593CB8] DEFAULT ((1))
);

CREATE TABLE dw.FactPayment (
      [PaymentKey] BIGINT IDENTITY(1, 1) NOT NULL
    , [Record_ID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [RecipientKey] BIGINT NOT NULL
    , [CompanyKey] INT NOT NULL
    , [DateKey] INT NOT NULL
    , [GeographyKey] INT NOT NULL
    , [NatureKey] INT NOT NULL
    , [FormKey] INT NOT NULL
    , [PaymentAmountUSD] DECIMAL(20, 2) NOT NULL
    , [PaymentsIncluded] INT NULL
    , [ProgramYear] SMALLINT NOT NULL
    , [DisputeStatus] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ChangeType] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
);

CREATE TABLE mart.RecipientFeatures (
      [RecipientKey] BIGINT NOT NULL
    , [TransactionCount] BIGINT NOT NULL
    , [TotalAmountUSD] DECIMAL(23, 2) NOT NULL
    , [AverageAmountUSD] DECIMAL(20, 2) NOT NULL
    , [MaximumAmountUSD] DECIMAL(20, 2) NOT NULL
    , [DistinctCompanyCount] INT NOT NULL
    , [DistinctNatureCount] INT NOT NULL
    , [LastRefreshedUtc] DATETIME2(0) NOT NULL CONSTRAINT [DF__Recipient__LastR__01142BA1] DEFAULT (sysutcdatetime())
);

CREATE TABLE stg.GeneralPayment (
      [StagingRowKey] BIGINT IDENTITY(1, 1) NOT NULL
    , [SourceRecordID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProfileID] VARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientNPI] VARCHAR(10) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientType] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [TeachingHospitalID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [TeachingHospitalName] NVARCHAR(400) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientFirstName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientLastName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientSpecialty] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientCity] NVARCHAR(200) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientState] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientCountry] NVARCHAR(150) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyName] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyState] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CompanyCountry] NVARCHAR(150) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [AmountRaw] NVARCHAR(70) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [PaymentDateRaw] NVARCHAR(70) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [PaymentsIncludedRaw] NVARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [NatureName] NVARCHAR(350) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [FormName] NVARCHAR(350) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProgramYearRaw] NVARCHAR(15) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [DisputeStatus] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ChangeType] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [EtlRunID] BIGINT NULL
);

CREATE TABLE stg.PaymentProduct (
      [SourceRecordID] VARCHAR(40) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
    , [ProductPosition] TINYINT NOT NULL
    , [ProductType] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductCategory] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductName] NVARCHAR(600) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductNDC] NVARCHAR(180) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProductPDI] NVARCHAR(180) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [EtlRunID] BIGINT NULL
);

CREATE TABLE stg.RecipientProfile (
      [StagingProfileKey] BIGINT IDENTITY(1, 1) NOT NULL
    , [ProfileID] VARCHAR(30) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [RecipientNPI] VARCHAR(10) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [ProfileType] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [FirstName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [LastName] NVARCHAR(160) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [PrimarySpecialty] NVARCHAR(500) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [Taxonomy1] NVARCHAR(100) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [City] NVARCHAR(200) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [StateCode] NVARCHAR(120) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [CountryName] NVARCHAR(150) COLLATE SQL_Latin1_General_CP1_CI_AS NULL
    , [EtlRunID] BIGINT NULL
);
ALTER TABLE audit.EtlRun ADD CONSTRAINT [PK__EtlRun__381ADE03CB3F42CF] PRIMARY KEY CLUSTERED ([EtlRunID]);
ALTER TABLE audit.QualityMetric ADD CONSTRAINT [PK__QualityM__56105645FA85634E] PRIMARY KEY CLUSTERED ([MetricID]);
ALTER TABLE audit.RejectedPayment ADD CONSTRAINT [PK__Rejected__FB665D2FEFFFCE67] PRIMARY KEY CLUSTERED ([RejectedID]);
ALTER TABLE dw.BridgePaymentProduct ADD CONSTRAINT [PK_BridgePaymentProduct] PRIMARY KEY CLUSTERED ([PaymentKey], [ProductPosition]);
ALTER TABLE dw.DimCompany ADD CONSTRAINT [PK__DimCompa__5A25F59BC403C51C] PRIMARY KEY CLUSTERED ([CompanyKey]);
ALTER TABLE dw.DimCompany ADD CONSTRAINT [UQ__DimCompa__2D97D57D874774E9] UNIQUE NONCLUSTERED ([CompanyBK]);
ALTER TABLE dw.DimDate ADD CONSTRAINT [PK__DimDate__40DF45E3445364FE] PRIMARY KEY CLUSTERED ([DateKey]);
ALTER TABLE dw.DimDate ADD CONSTRAINT [UQ__DimDate__B2F46B2951CBC024] UNIQUE NONCLUSTERED ([FullDate]);
ALTER TABLE dw.DimGeography ADD CONSTRAINT [PK__DimGeogr__F81E8E6BCDD3C26F] PRIMARY KEY CLUSTERED ([GeographyKey]);
ALTER TABLE dw.DimGeography ADD CONSTRAINT [UQ__DimGeogr__41B91C07ACCB746F] UNIQUE NONCLUSTERED ([GeographyBK]);
ALTER TABLE dw.DimPaymentForm ADD CONSTRAINT [PK__DimPayme__37A2B3BC2CD94AF9] PRIMARY KEY CLUSTERED ([FormKey]);
ALTER TABLE dw.DimPaymentForm ADD CONSTRAINT [UQ__DimPayme__81B78A2F9D4E234C] UNIQUE NONCLUSTERED ([FormName]);
ALTER TABLE dw.DimPaymentNature ADD CONSTRAINT [PK__DimPayme__1EBF71711098FC31] PRIMARY KEY CLUSTERED ([NatureKey]);
ALTER TABLE dw.DimPaymentNature ADD CONSTRAINT [UQ__DimPayme__CD5AD4D1F1D61CB7] UNIQUE NONCLUSTERED ([NatureName]);
ALTER TABLE dw.DimProduct ADD CONSTRAINT [PK__DimProdu__A15E99B37F1E367C] PRIMARY KEY CLUSTERED ([ProductKey]);
ALTER TABLE dw.DimProduct ADD CONSTRAINT [UQ__DimProdu__B40C9C4C527F6667] UNIQUE NONCLUSTERED ([ProductBK]);
ALTER TABLE dw.DimRecipient ADD CONSTRAINT [PK__DimRecip__74DAE0BD172453B7] PRIMARY KEY CLUSTERED ([RecipientKey]);
CREATE UNIQUE NONCLUSTERED INDEX [UX_Recipient_CurrentBK] ON dw.DimRecipient ([RecipientBK]) WHERE ([IsCurrent]=(1));
ALTER TABLE dw.FactPayment ADD CONSTRAINT [PK__FactPaym__A7050C0E71CB6D4B] PRIMARY KEY CLUSTERED ([PaymentKey]);
ALTER TABLE dw.FactPayment ADD CONSTRAINT [UQ__FactPaym__603A0C61C4041AC2] UNIQUE NONCLUSTERED ([Record_ID]);
ALTER TABLE mart.RecipientFeatures ADD CONSTRAINT [PK__Recipien__74DAE0BD9C07C3AB] PRIMARY KEY CLUSTERED ([RecipientKey]);
CREATE NONCLUSTERED INDEX [IX_StgPayment_SourceRecordID] ON stg.GeneralPayment ([SourceRecordID]);
ALTER TABLE stg.GeneralPayment ADD CONSTRAINT [PK__GeneralP__2600E1DF428D02C2] PRIMARY KEY CLUSTERED ([StagingRowKey]);
CREATE NONCLUSTERED INDEX [IX_StgProduct_Record] ON stg.PaymentProduct ([SourceRecordID]);
ALTER TABLE stg.RecipientProfile ADD CONSTRAINT [PK__Recipien__906676AD1FA91008] PRIMARY KEY CLUSTERED ([StagingProfileKey]);
CREATE UNIQUE NONCLUSTERED INDEX [UX_StgProfile_ID] ON stg.RecipientProfile ([ProfileID]) WHERE ([ProfileID] IS NOT NULL);
ALTER TABLE dw.BridgePaymentProduct WITH CHECK ADD CONSTRAINT [CK_BridgeProduct_Position] CHECK ([ProductPosition]>=(1) AND [ProductPosition]<=(5));
ALTER TABLE dw.DimRecipient WITH CHECK ADD CONSTRAINT [CK_Recipient_HistoryRange] CHECK ([EffectiveToUtc] IS NULL OR [EffectiveToUtc]>[EffectiveFromUtc]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [CK_Payment_Count] CHECK ([PaymentsIncluded] IS NULL OR [PaymentsIncluded]>=(0));
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [CK_Payment_Year] CHECK ([ProgramYear]>=(2000) AND [ProgramYear]<=(2100));
ALTER TABLE stg.PaymentProduct WITH CHECK ADD CONSTRAINT [CK_StgProduct_Position] CHECK ([ProductPosition]>=(1) AND [ProductPosition]<=(5));
ALTER TABLE audit.QualityMetric WITH CHECK ADD CONSTRAINT [FK__QualityMe__EtlRu__797309D9]
    FOREIGN KEY ([EtlRunID]) REFERENCES audit.EtlRun ([EtlRunID]);
ALTER TABLE audit.RejectedPayment WITH CHECK ADD CONSTRAINT [FK__RejectedP__EtlRu__7C4F7684]
    FOREIGN KEY ([EtlRunID]) REFERENCES audit.EtlRun ([EtlRunID]);
ALTER TABLE dw.BridgePaymentProduct WITH CHECK ADD CONSTRAINT [FK__BridgePay__Payme__71D1E811]
    FOREIGN KEY ([PaymentKey]) REFERENCES dw.FactPayment ([PaymentKey]);
ALTER TABLE dw.BridgePaymentProduct WITH CHECK ADD CONSTRAINT [FK__BridgePay__Produ__72C60C4A]
    FOREIGN KEY ([ProductKey]) REFERENCES dw.DimProduct ([ProductKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__Compa__693CA210]
    FOREIGN KEY ([CompanyKey]) REFERENCES dw.DimCompany ([CompanyKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__DateK__6A30C649]
    FOREIGN KEY ([DateKey]) REFERENCES dw.DimDate ([DateKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__FormK__6D0D32F4]
    FOREIGN KEY ([FormKey]) REFERENCES dw.DimPaymentForm ([FormKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__Geogr__6B24EA82]
    FOREIGN KEY ([GeographyKey]) REFERENCES dw.DimGeography ([GeographyKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__Natur__6C190EBB]
    FOREIGN KEY ([NatureKey]) REFERENCES dw.DimPaymentNature ([NatureKey]);
ALTER TABLE dw.FactPayment WITH CHECK ADD CONSTRAINT [FK__FactPayme__Recip__68487DD7]
    FOREIGN KEY ([RecipientKey]) REFERENCES dw.DimRecipient ([RecipientKey]);
ALTER TABLE mart.RecipientFeatures WITH CHECK ADD CONSTRAINT [FK__Recipient__Recip__00200768]
    FOREIGN KEY ([RecipientKey]) REFERENCES dw.DimRecipient ([RecipientKey]);

COMMIT TRANSACTION;
GO
