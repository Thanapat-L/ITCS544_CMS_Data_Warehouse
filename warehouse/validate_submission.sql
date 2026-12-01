-- Read-only verification of the restored warehouse and dbt output.
IF DB_NAME() <> N'ITCS544_CMS_OLAP_LAB'
    THROW 51060, 'Connect to the ITCS544 OLAP lab.', 1;

SELECT
      COUNT_BIG(*) AS RecipientRows
    , SUM(RF.PaymentCount) AS PaymentRows
    , SUM(RF.TotalPaymentUSD) AS TotalPaymentUSD
    , (SELECT SUM(PT.rows) FROM sys.partitions AS PT
       WHERE PT.object_id = OBJECT_ID(N'dw.FactPayment') AND PT.index_id IN (0, 1)) AS CatalogFactRows
    , (SELECT SUM(PT.rows) FROM sys.partitions AS PT
       WHERE PT.object_id = OBJECT_ID(N'dw.BridgePaymentProduct') AND PT.index_id IN (0, 1)) AS CatalogBridgeRows
FROM dbt_itcs544.recipient_features AS RF
OPTION (MAXDOP 2);
