SELECT
      RF.RecipientKey AS RecipientKey
FROM {{ ref('recipient_features') }} AS RF
WHERE RF.PaymentCount <= 0
    OR RF.DistinctCompanyCount NOT BETWEEN 1 AND RF.PaymentCount
    OR RF.DistinctPaymentNatureCount NOT BETWEEN 1 AND RF.PaymentCount
    OR RF.AveragePaymentUSD > RF.MaximumPaymentUSD
    OR ABS(
        CAST(RF.AveragePaymentUSD AS DECIMAL(29, 6))
        - CAST(RF.TotalPaymentUSD AS DECIMAL(29, 2)) / NULLIF(RF.PaymentCount, 0)
    ) > 0.000001
