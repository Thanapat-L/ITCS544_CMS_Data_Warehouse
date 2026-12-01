-- January 2025, California and New York, two payment purposes.
-- Only session-local temporary tables are written.
SET NOCOUNT ON;
SET LOCK_TIMEOUT 4000;

SELECT
      FP.DateKey AS DateKey
    , DG.RecipientState AS RecipientState
    , PN.NatureName AS PaymentPurpose
    , COUNT_BIG(*) AS PaymentCount
    , SUM(FP.PaymentAmountUSD) AS TotalPaymentUSD
INTO #PaymentScope
FROM dw.FactPayment AS FP
INNER JOIN dw.DimGeography AS DG ON FP.GeographyKey = DG.GeographyKey
INNER JOIN dw.DimPaymentNature AS PN ON FP.NatureKey = PN.NatureKey
WHERE 1 = 1
    AND FP.DateKey >= 20250101 AND FP.DateKey < 20250201
    AND DG.RecipientState IN (N'CA', N'NY')
    AND PN.NatureName IN (N'Food and Beverage', N'Consulting Fee')
GROUP BY FP.DateKey, DG.RecipientState, PN.NatureName
OPTION (MAXDOP 2);

DECLARE @ScopeCount BIGINT, @ScopeUSD DECIMAL(38, 2);
SELECT @ScopeCount = SUM(PS.PaymentCount), @ScopeUSD = SUM(PS.TotalPaymentUSD) FROM #PaymentScope AS PS;
IF @ScopeCount IS NULL OR @ScopeCount = 0
    THROW 51085, 'The OLAP example scope is empty.', 1;

-- CUBE: state, purpose, their combinations, and the grand total.
SELECT
      PS.RecipientState AS RecipientState
    , PS.PaymentPurpose AS PaymentPurpose
    , GROUPING_ID(PS.RecipientState, PS.PaymentPurpose) AS GroupingLevel
    , SUM(PS.PaymentCount) AS PaymentCount
    , SUM(PS.TotalPaymentUSD) AS TotalPaymentUSD
INTO #Cube
FROM #PaymentScope AS PS
GROUP BY CUBE (PS.RecipientState, PS.PaymentPurpose);

-- ROLLUP: state-purpose details, state subtotals, then the grand total.
SELECT
      PS.RecipientState AS RecipientState
    , PS.PaymentPurpose AS PaymentPurpose
    , GROUPING_ID(PS.RecipientState, PS.PaymentPurpose) AS GroupingLevel
    , SUM(PS.PaymentCount) AS PaymentCount
    , SUM(PS.TotalPaymentUSD) AS TotalPaymentUSD
INTO #Rollup
FROM #PaymentScope AS PS
GROUP BY ROLLUP (PS.RecipientState, PS.PaymentPurpose);

-- Drill-down: a state monthly total expands into daily totals for that same state.
SELECT
      PS.DateKey AS DateKey
    , SUM(PS.PaymentCount) AS PaymentCount
    , SUM(PS.TotalPaymentUSD) AS TotalPaymentUSD
INTO #DrillDown
FROM #PaymentScope AS PS
WHERE PS.RecipientState = N'CA'
GROUP BY PS.DateKey;

-- Pivot: show both payment purposes as columns for each state.
SELECT
      PV.RecipientState AS RecipientState
    , COALESCE(PV.[Consulting Fee], 0) AS ConsultingFeeUSD
    , COALESCE(PV.[Food and Beverage], 0) AS FoodAndBeverageUSD
INTO #PurposePivot
FROM (
    SELECT PS.RecipientState, PS.PaymentPurpose, PS.TotalPaymentUSD FROM #PaymentScope AS PS
) AS PS
PIVOT (SUM(TotalPaymentUSD) FOR PaymentPurpose IN ([Consulting Fee], [Food and Beverage])) AS PV;

-- Slice: fix the state dimension and retain the purpose breakdown.
SELECT
      PS.PaymentPurpose AS PaymentPurpose
    , SUM(PS.PaymentCount) AS PaymentCount
    , SUM(PS.TotalPaymentUSD) AS TotalPaymentUSD
INTO #Slice
FROM #PaymentScope AS PS
WHERE PS.RecipientState = N'CA'
GROUP BY PS.PaymentPurpose;

-- Dice: select one state, one purpose, and the first seven days.
SELECT
      PS.DateKey AS DateKey
    , PS.RecipientState AS RecipientState
    , PS.PaymentPurpose AS PaymentPurpose
    , PS.PaymentCount AS PaymentCount
    , PS.TotalPaymentUSD AS TotalPaymentUSD
INTO #Dice
FROM #PaymentScope AS PS
WHERE 1 = 1
    AND PS.RecipientState = N'CA'
    AND PS.PaymentPurpose = N'Food and Beverage'
    AND PS.DateKey < 20250108;

IF NOT EXISTS (SELECT 1 FROM #Cube AS CU WHERE CU.GroupingLevel = 3
               AND CU.PaymentCount = @ScopeCount AND CU.TotalPaymentUSD = @ScopeUSD)
    OR NOT EXISTS (SELECT 1 FROM #Rollup AS RU WHERE RU.GroupingLevel = 3
                   AND RU.PaymentCount = @ScopeCount AND RU.TotalPaymentUSD = @ScopeUSD)
    OR EXISTS (SELECT 1 FROM #Rollup AS RU WHERE RU.GroupingLevel = 2)
    OR NOT EXISTS (SELECT 1 FROM #Cube AS CU WHERE CU.GroupingLevel = 2)
    THROW 51086, 'CUBE or ROLLUP did not reconcile.', 1;

IF NOT EXISTS (
    SELECT 1 FROM #Rollup AS RU
    WHERE RU.GroupingLevel = 1 AND RU.RecipientState = N'CA'
        AND RU.PaymentCount = (SELECT SUM(DD.PaymentCount) FROM #DrillDown AS DD)
        AND RU.TotalPaymentUSD = (SELECT SUM(DD.TotalPaymentUSD) FROM #DrillDown AS DD)
        AND RU.PaymentCount = (SELECT SUM(SL.PaymentCount) FROM #Slice AS SL)
        AND RU.TotalPaymentUSD = (SELECT SUM(SL.TotalPaymentUSD) FROM #Slice AS SL)
)
    THROW 51087, 'Drill-down or slice did not match the California subtotal.', 1;

IF (SELECT SUM(PU.AmountUSD) FROM #PurposePivot AS PP
    CROSS APPLY (VALUES (PP.ConsultingFeeUSD), (PP.FoodAndBeverageUSD)) AS PU(AmountUSD)) <> @ScopeUSD
    OR (SELECT COALESCE(SUM(DI.PaymentCount), 0) FROM #Dice AS DI) <> (
        SELECT COALESCE(SUM(PS.PaymentCount), 0)
        FROM #PaymentScope AS PS
        WHERE PS.RecipientState = N'CA' AND PS.PaymentPurpose = N'Food and Beverage'
            AND PS.DateKey BETWEEN 20250101 AND 20250107
    )
    OR EXISTS (
        SELECT 1 FROM #Dice AS DI
        WHERE DI.RecipientState <> N'CA' OR DI.PaymentPurpose <> N'Food and Beverage'
            OR DI.DateKey NOT BETWEEN 20250101 AND 20250107
    )
    THROW 51088, 'Pivot total or dice scope did not reconcile.', 1;

PRINT 'CUBE';
SELECT * FROM #Cube AS CU ORDER BY CU.GroupingLevel, CU.RecipientState, CU.PaymentPurpose;
PRINT 'ROLLUP';
SELECT * FROM #Rollup AS RU ORDER BY RU.GroupingLevel, RU.RecipientState, RU.PaymentPurpose;
PRINT 'DRILL-DOWN';
SELECT * FROM #DrillDown AS DD ORDER BY DD.DateKey;
PRINT 'PIVOT';
SELECT * FROM #PurposePivot AS PP ORDER BY PP.RecipientState;
PRINT 'SLICE';
SELECT * FROM #Slice AS SL ORDER BY SL.PaymentPurpose;
PRINT 'DICE';
SELECT * FROM #Dice AS DI ORDER BY DI.DateKey;
SELECT @ScopeCount AS ScopePaymentCount, @ScopeUSD AS ScopeTotalUSD;
PRINT 'PASS: grouping totals, drill-down, pivot, slice and dice checks';
