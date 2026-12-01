-- Pass NULL for the full population or a PaymentKey upper bound for a preview.
-- The preview represents partial payment histories.
DECLARE @MaxPaymentKey BIGINT = ?;

SELECT
      RF.RecipientKey AS RecipientKey
    , DR.PrimarySpecialty AS PrimarySpecialty
    , DR.RecipientType AS RecipientType
    , LEFT(DR.RecipientBK, CHARINDEX(':', DR.RecipientBK + ':') - 1) AS RecipientKeyType
    , RF.PaymentCount AS PaymentCount
    , RF.TotalPaymentUSD AS TotalPaymentUSD
    , RF.AveragePaymentUSD AS AveragePaymentUSD
    , RF.MaximumPaymentUSD AS MaximumPaymentUSD
    , RF.DistinctCompanyCount AS DistinctCompanyCount
    , RF.DistinctPaymentNatureCount AS DistinctPaymentNatureCount
FROM (
    SELECT
          FP.RecipientKey AS RecipientKey
        , COUNT_BIG(*) AS PaymentCount
        , SUM(FP.PaymentAmountUSD) AS TotalPaymentUSD
        , AVG(FP.PaymentAmountUSD) AS AveragePaymentUSD
        , MAX(FP.PaymentAmountUSD) AS MaximumPaymentUSD
        , COUNT(DISTINCT FP.CompanyKey) AS DistinctCompanyCount
        , COUNT(DISTINCT FP.NatureKey) AS DistinctPaymentNatureCount
    FROM dw.FactPayment AS FP
    WHERE @MaxPaymentKey IS NULL OR FP.PaymentKey <= @MaxPaymentKey
    GROUP BY FP.RecipientKey
) AS RF
LEFT JOIN dw.DimRecipient AS DR
    ON RF.RecipientKey = DR.RecipientKey
OPTION (RECOMPILE, MAXDOP 2);
