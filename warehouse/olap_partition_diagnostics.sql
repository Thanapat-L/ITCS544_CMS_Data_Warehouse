-- Run on each lab layout with sqlcmd -b and the same date ranges.
-- Use FromDateKey=20250101 and ToDateKey=20250201, 20250401, or 20260101.
IF DB_NAME() <> N'ITCS544_CMS_OLAP_LAB'
    THROW 51020, 'Connect to the approved OLAP lab database.', 1;

DECLARE @FromDateKey INT = $(FromDateKey);
DECLARE @ToDateKey INT = $(ToDateKey);

SELECT
      COUNT_BIG(*) AS PaymentCount
    , SUM(FP.PaymentAmountUSD) AS TotalPaymentUSD
FROM dw.FactPayment AS FP
WHERE 1 = 1
    AND FP.DateKey >= @FromDateKey
    AND FP.DateKey < @ToDateKey
OPTION (RECOMPILE, MAXDOP 2);

SELECT
      PT.partition_number AS PartitionNumber
    , CONVERT(INT, LB.value) AS FromDateKey
    , CONVERT(INT, UB.value) AS ToDateKey
    , PT.rows AS CatalogRows
FROM sys.partitions AS PT
INNER JOIN sys.indexes AS IX
    ON PT.object_id = IX.object_id
    AND PT.index_id = IX.index_id
LEFT JOIN sys.partition_schemes AS PS
    ON IX.data_space_id = PS.data_space_id
LEFT JOIN sys.partition_range_values AS LB
    ON PS.function_id = LB.function_id
    AND LB.boundary_id = PT.partition_number - 1
LEFT JOIN sys.partition_range_values AS UB
    ON PS.function_id = UB.function_id
    AND UB.boundary_id = PT.partition_number
WHERE 1 = 1
    AND PT.object_id = OBJECT_ID(N'dw.FactPayment')
    AND PT.index_id = 1
ORDER BY PT.partition_number;
