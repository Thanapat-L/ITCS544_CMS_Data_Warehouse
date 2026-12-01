-- Recovered from the ITCS544 Progress Report, section 3.1.
-- Formatting follows the project convention. MAXDOP 2 bounds the baseline workload.
-- Q1 Payments by state and payment purpose
SELECT TOP (20)
      COALESCE(DG.RecipientState, N'[Unknown]') AS [Recipient State]
    , PN.NatureName AS [Payment Purpose]
    , COUNT_BIG(*) AS [Payment Count]
    , SUM(FP.PaymentAmountUSD) AS [Total Payment USD]
FROM dw.FactPayment AS FP
INNER JOIN dw.DimGeography AS DG ON FP.GeographyKey = DG.GeographyKey
INNER JOIN dw.DimPaymentNature AS PN ON FP.NatureKey = PN.NatureKey
GROUP BY DG.RecipientState, PN.NatureName
ORDER BY [Total Payment USD] DESC
OPTION (MAXDOP 2);
GO

-- Q2 Monthly payment trend
WITH MONTHLY AS
(
    SELECT DT.CalendarYear AS CalendarYear
         , DT.MonthNumber AS MonthNumber
         , COUNT_BIG(*) AS PaymentRecords
         , SUM(FP.PaymentAmountUSD) AS TotalUSD
    FROM dw.FactPayment AS FP
    INNER JOIN dw.DimDate AS DT
        ON FP.DateKey = DT.DateKey
    GROUP BY DT.CalendarYear, DT.MonthNumber
)
SELECT M.CalendarYear AS [Year]
     , M.MonthNumber AS [Month]
     , M.PaymentRecords AS [Payment Count]
     , M.TotalUSD AS [Total Payment USD]
     , M.TotalUSD - LAG(M.TotalUSD) OVER
       (ORDER BY M.CalendarYear, M.MonthNumber)
       AS [Change From Previous Month USD]
FROM MONTHLY AS M
ORDER BY M.CalendarYear, M.MonthNumber
OPTION (MAXDOP 2);
GO

-- Q3 Company ranking by medical specialty
WITH SPECIALTY_COMPANY AS(
    SELECT DR.PrimarySpecialty AS PrimarySpecialty
         , DC.CompanyKey AS CompanyKey
         , DC.CompanyName AS CompanyName
         , COUNT_BIG(*) AS PaymentRecords
         , SUM(FP.PaymentAmountUSD) AS TotalUSD
    FROM dw.FactPayment AS FP
    INNER JOIN dw.DimRecipient AS DR
        ON FP.RecipientKey = DR.RecipientKey
    INNER JOIN dw.DimCompany AS DC
        ON FP.CompanyKey = DC.CompanyKey
    WHERE 1 = 1
      AND DR.PrimarySpecialty IS NOT NULL
    GROUP BY DR.PrimarySpecialty
           , DC.CompanyKey, DC.CompanyName
),
RANKED AS
(
    SELECT SC.PrimarySpecialty AS PrimarySpecialty
         , SC.CompanyName AS CompanyName
         , SC.PaymentRecords AS PaymentRecords
         , SC.TotalUSD AS TotalUSD
         , DENSE_RANK() OVER
           (PARTITION BY SC.PrimarySpecialty
            ORDER BY SC.TotalUSD DESC) AS SpecialtyRank
    FROM SPECIALTY_COMPANY AS SC
)
SELECT TOP (30)
       RK.PrimarySpecialty AS [Medical Specialty]
     , RK.CompanyName AS [Company]
     , RK.PaymentRecords AS [Payment Count]
     , RK.TotalUSD AS [Total Payment USD]
     , RK.SpecialtyRank AS [Rank]
FROM RANKED AS RK
WHERE 1 = 1
  AND RK.SpecialtyRank <= 3
ORDER BY RK.PrimarySpecialty, RK.SpecialtyRank, RK.CompanyName
OPTION (MAXDOP 2);
GO

-- Q4 Company and state payment roll up
SELECT TOP (30)
       CASE WHEN GROUPING(DG.RecipientState) = 1
            THEN N'[All States]'
            ELSE COALESCE(DG.RecipientState, N'[Unknown State]')
       END AS [Recipient State]
     , CASE WHEN GROUPING(DC.CompanyName) = 1
            THEN N'[All Companies]'
            ELSE COALESCE(DC.CompanyName, N'[Unknown Company]')
       END AS [Company]
     , COUNT_BIG(*) AS [Payment Count]
     , SUM(FP.PaymentAmountUSD) AS [Total Payment USD]
FROM dw.FactPayment AS FP
INNER JOIN dw.DimGeography AS DG
    ON FP.GeographyKey = DG.GeographyKey
INNER JOIN dw.DimCompany AS DC
    ON FP.CompanyKey = DC.CompanyKey
GROUP BY GROUPING SETS
(
    (DG.RecipientState, DC.CompanyName),
    (DG.RecipientState),
    ()
)
ORDER BY [Total Payment USD] DESC
OPTION (MAXDOP 2);
GO

-- Q5 Payments by product category
SELECT TOP (20)
       COALESCE(DP.ProductCategory, N'[Unclassified]')
       AS [Product Category]
     , COUNT_BIG(*) AS [Payment Count]
     , SUM(FP.PaymentAmountUSD) AS [Total Payment USD]
FROM dw.FactPayment AS FP
INNER JOIN dw.BridgePaymentProduct AS BP
    ON FP.PaymentKey = BP.PaymentKey
   AND BP.ProductPosition = 1
INNER JOIN dw.DimProduct AS DP
    ON BP.ProductKey = DP.ProductKey
INNER JOIN dw.DimDate AS DT
    ON FP.DateKey = DT.DateKey
WHERE 1 = 1
  AND DT.CalendarYear = 2025
GROUP BY DP.ProductCategory
ORDER BY [Total Payment USD] DESC
OPTION (MAXDOP 2);
