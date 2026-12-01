-- Use the same PaymentKey bound as the extraction query.
DECLARE @MaxPaymentKey BIGINT = ?;

-- Independently recompute all six features for one deterministic recipient.
SELECT
      VT.PaymentCount AS FactPaymentCount
    , VT.RecipientCount AS FactRecipientCount
    , VT.TotalPaymentUSD AS FactTotalPaymentUSD
    , VT.UnmatchedRecipientPayments AS UnmatchedRecipientPayments
    , SP.RecipientKey AS SpotRecipientKey
    , SP.PaymentCount AS SpotPaymentCount
    , SP.TotalPaymentUSD AS SpotTotalPaymentUSD
    , SP.AveragePaymentUSD AS SpotAveragePaymentUSD
    , SP.MaximumPaymentUSD AS SpotMaximumPaymentUSD
    , SP.DistinctCompanyCount AS SpotDistinctCompanyCount
    , SP.DistinctPaymentNatureCount AS SpotDistinctPaymentNatureCount
FROM (
    SELECT
          COUNT_BIG(*) AS PaymentCount
        , COUNT(DISTINCT FP.RecipientKey) AS RecipientCount
        , SUM(FP.PaymentAmountUSD) AS TotalPaymentUSD
        , COUNT_BIG(CASE WHEN DR.RecipientKey IS NULL THEN 1 END) AS UnmatchedRecipientPayments
    FROM dw.FactPayment AS FP
    LEFT JOIN dw.DimRecipient AS DR
        ON FP.RecipientKey = DR.RecipientKey
    WHERE @MaxPaymentKey IS NULL OR FP.PaymentKey <= @MaxPaymentKey
) AS VT
OUTER APPLY (
    SELECT TOP (1)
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
    ORDER BY FP.RecipientKey
) AS SP
OPTION (RECOMPILE);
