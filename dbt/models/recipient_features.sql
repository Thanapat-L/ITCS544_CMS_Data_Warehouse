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
    FROM {{ source('warehouse', 'FactPayment') }} AS FP
    GROUP BY FP.RecipientKey
) AS RF
LEFT JOIN {{ source('warehouse', 'DimRecipient') }} AS DR
    ON RF.RecipientKey = DR.RecipientKey
