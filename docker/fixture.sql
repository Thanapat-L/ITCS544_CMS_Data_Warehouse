IF DB_NAME() <> N'ITCS544_DBT_FIXTURE'
    THROW 51061, 'Connect to the isolated Docker fixture database.', 1;

SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF SCHEMA_ID(N'dw') IS NULL
    EXEC(N'CREATE SCHEMA dw');

IF OBJECT_ID(N'dw.DimRecipient', N'U') IS NULL
BEGIN
    CREATE TABLE dw.DimRecipient (
          RecipientKey BIGINT NOT NULL PRIMARY KEY
        , RecipientBK NVARCHAR(100) NOT NULL
        , PrimarySpecialty NVARCHAR(200) NULL
        , RecipientType NVARCHAR(50) NOT NULL
    );
    INSERT INTO dw.DimRecipient (RecipientKey, RecipientBK, PrimarySpecialty, RecipientType)
    VALUES (1, N'PROFILE:1', N'Cardiology', N'Physician')
         , (2, N'PROFILE:2', N'Oncology', N'Physician')
         , (3, N'HOSPITAL:3', NULL, N'Hospital');
END;

IF OBJECT_ID(N'dw.FactPayment', N'U') IS NULL
BEGIN
    CREATE TABLE dw.FactPayment (
          PaymentKey BIGINT NOT NULL PRIMARY KEY
        , RecipientKey BIGINT NOT NULL REFERENCES dw.DimRecipient (RecipientKey)
        , CompanyKey INT NOT NULL
        , NatureKey INT NOT NULL
        , PaymentAmountUSD DECIMAL(20, 2) NOT NULL
    );
    INSERT INTO dw.FactPayment (PaymentKey, RecipientKey, CompanyKey, NatureKey, PaymentAmountUSD)
    VALUES (1, 1, 1, 1, 25.00)
         , (2, 1, 2, 1, 75.00)
         , (3, 2, 1, 2, 125.00)
         , (4, 3, 2, 1, 25.00);
END;

COMMIT TRANSACTION;
