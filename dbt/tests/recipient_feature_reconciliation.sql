SELECT
      FT.RecipientRows AS SourceRecipientRows
    , RF.RecipientRows AS ModelRecipientRows
    , FT.PaymentRows AS SourcePaymentRows
    , RF.PaymentRows AS ModelPaymentRows
    , FT.TotalPaymentUSD AS SourcePaymentUSD
    , RF.TotalPaymentUSD AS ModelPaymentUSD
FROM (
    SELECT
          COUNT_BIG(DISTINCT FP.RecipientKey) AS RecipientRows
        , COUNT_BIG(*) AS PaymentRows
        , SUM(FP.PaymentAmountUSD) AS TotalPaymentUSD
    FROM {{ source('warehouse', 'FactPayment') }} AS FP
) AS FT
CROSS JOIN (
    SELECT
          COUNT_BIG(*) AS RecipientRows
        , SUM(FR.PaymentCount) AS PaymentRows
        , SUM(FR.TotalPaymentUSD) AS TotalPaymentUSD
    FROM {{ ref('recipient_features') }} AS FR
) AS RF
WHERE FT.PaymentRows = 0
    OR FT.RecipientRows <> RF.RecipientRows
    OR FT.PaymentRows <> COALESCE(RF.PaymentRows, 0)
    OR FT.TotalPaymentUSD <> RF.TotalPaymentUSD
