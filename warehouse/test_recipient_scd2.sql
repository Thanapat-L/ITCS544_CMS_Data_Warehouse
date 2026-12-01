:ON ERROR EXIT
IF DB_NAME() <> N'ITCS544_CMS_TEST'
    THROW 51076, 'Run the controlled snapshot test in ITCS544_CMS_TEST.', 1;
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
BEGIN TRANSACTION;

DECLARE @Old dw.RecipientSnapshot, @New dw.RecipientSnapshot;
INSERT INTO @Old (RecipientBK, PrimarySpecialty, ProfileSourceMatched)
VALUES ('TEST:UNCHANGED', N'Neurology', 0), ('TEST:CHANGED', NULL, 0);
INSERT INTO @New (RecipientBK, PrimarySpecialty, ProfileSourceMatched)
VALUES ('TEST:UNCHANGED', N'Neurology', 0), ('TEST:CHANGED', N'Cardiology', 0);

EXEC dw.ApplyRecipientSnapshot @Old, '2025-01-01';
DECLARE @HistoricalKey BIGINT = (
    SELECT DR.RecipientKey FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = 'TEST:CHANGED'
);
DECLARE @UnchangedKey BIGINT = (
    SELECT DR.RecipientKey FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = 'TEST:UNCHANGED'
);
EXEC dw.ApplyRecipientSnapshot @New, '2025-07-01';

IF (SELECT COUNT(*) FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = 'TEST:UNCHANGED') <> 1
    OR NOT EXISTS (SELECT 1 FROM dw.DimRecipient AS DR WHERE DR.RecipientKey = @UnchangedKey AND DR.IsCurrent = 1)
    THROW 51077, 'Unchanged recipient was versioned.', 1;
IF NOT EXISTS (
    SELECT 1 FROM dw.DimRecipient AS DR WHERE DR.RecipientKey = @HistoricalKey
        AND DR.IsCurrent = 0 AND DR.EffectiveToUtc = '2025-07-01' AND DR.PrimarySpecialty IS NULL
)
    THROW 51078, 'Historical version was not expired correctly.', 1;
IF NOT EXISTS (
    SELECT 1 FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = 'TEST:CHANGED'
        AND DR.RecipientKey <> @HistoricalKey AND DR.IsCurrent = 1 AND DR.EffectiveFromUtc = '2025-07-01'
        AND DR.EffectiveToUtc IS NULL AND DR.PrimarySpecialty = N'Cardiology'
)
    THROW 51079, 'New current version is missing.', 1;
IF EXISTS (
    SELECT DR.RecipientBK FROM dw.DimRecipient AS DR
    WHERE DR.RecipientBK IN ('TEST:UNCHANGED', 'TEST:CHANGED')
    GROUP BY DR.RecipientBK HAVING SUM(CONVERT(INT, DR.IsCurrent)) <> 1
)
    THROW 51080, 'Each recipient must have one current version.', 1;
IF ISNULL((SELECT DR.RecipientKey FROM dw.DimRecipient AS DR WHERE DR.RecipientBK = 'TEST:CHANGED'
        AND DR.EffectiveFromUtc <= '2025-06-30' AND DR.EffectiveToUtc > '2025-06-30'), -1) <> @HistoricalKey
    THROW 51081, 'As-of query did not resolve the historical version.', 1;

EXEC dw.ApplyRecipientSnapshot @New, '2025-07-01';
IF (SELECT COUNT(*) FROM dw.DimRecipient AS DR WHERE DR.RecipientBK IN ('TEST:UNCHANGED', 'TEST:CHANGED')) <> 3
    THROW 51082, 'Replaying the snapshot changed the version count.', 1;

SELECT
      DR.RecipientBK AS RecipientBK
    , DR.RecipientKey AS RecipientKey
    , DR.PrimarySpecialty AS PrimarySpecialty
    , DR.EffectiveFromUtc AS EffectiveFromUtc
    , DR.EffectiveToUtc AS EffectiveToUtc
    , DR.IsCurrent AS IsCurrent
FROM dw.DimRecipient AS DR
WHERE DR.RecipientBK IN ('TEST:UNCHANGED', 'TEST:CHANGED')
ORDER BY DR.RecipientBK, DR.EffectiveFromUtc;

PRINT 'PASS: unchanged, expiration, new current key, single current, history lookup, replay';
ROLLBACK TRANSACTION;
