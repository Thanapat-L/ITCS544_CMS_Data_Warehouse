-- Compare the extract with live catalog counts and recorded ETL reconciliation.
SELECT
      (SELECT SUM(PT.rows) FROM sys.partitions AS PT
       WHERE PT.object_id = OBJECT_ID('dw.FactPayment') AND PT.index_id IN (0, 1)) AS FactRows
    , (SELECT SUM(PT.rows) FROM sys.partitions AS PT
       WHERE PT.object_id = OBJECT_ID('dw.DimRecipient') AND PT.index_id IN (0, 1)) AS DimensionRows
    , ER.EtlRunID AS WarehouseRunID
    , ER.RowsAccepted AS RecordedFactRows
    , QM.BeforeCount AS ReconciledStagingRows
    , QM.AfterCount AS ReconciledFactRows
    , (
        SELECT COUNT(*)
        FROM sys.foreign_keys AS FK
        INNER JOIN sys.foreign_key_columns AS FC
            ON FK.object_id = FC.constraint_object_id
        WHERE 1 = 1
            AND FK.parent_object_id = OBJECT_ID('dw.FactPayment')
            AND FK.referenced_object_id = OBJECT_ID('dw.DimRecipient')
            AND FK.is_disabled = 0
            AND FK.is_not_trusted = 0
            AND COL_NAME(FC.parent_object_id, FC.parent_column_id) = 'RecipientKey'
            AND COL_NAME(FC.referenced_object_id, FC.referenced_column_id) = 'RecipientKey'
      ) AS TrustedRecipientForeignKeys
FROM audit.EtlRun AS ER
INNER JOIN audit.QualityMetric AS QM
    ON ER.EtlRunID = QM.EtlRunID
WHERE 1 = 1
    AND ER.RunMode = 'FULL_DW'
    AND ER.RunStatus = 'SUCCESS'
    AND QM.MetricName = 'fact_payment_rows'
ORDER BY ER.EtlRunID DESC;
