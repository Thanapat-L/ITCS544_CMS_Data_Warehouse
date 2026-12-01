-- Warehouse indexes, key order, included columns and partition placement.
SELECT
      SC.name AS SchemaName
    , TB.name AS TableName
    , IX.index_id AS IndexID
    , IX.name AS IndexName
    , IX.type_desc AS IndexType
    , IX.is_primary_key AS IsPrimaryKey
    , IX.is_unique AS IsUnique
    , IX.is_disabled AS IsDisabled
    , IX.filter_definition AS FilterDefinition
    , DS.name AS DataSpace
    , DS.type_desc AS DataSpaceType
    , IC.index_column_id AS IndexColumnOrder
    , IC.key_ordinal AS KeyOrdinal
    , CL.name AS ColumnName
    , IC.is_descending_key AS IsDescendingKey
    , IC.is_included_column AS IsIncludedColumn
    , IC.partition_ordinal AS PartitionOrdinal
FROM sys.tables AS TB
INNER JOIN sys.schemas AS SC
    ON TB.schema_id = SC.schema_id
INNER JOIN sys.indexes AS IX
    ON TB.object_id = IX.object_id
LEFT JOIN sys.data_spaces AS DS
    ON IX.data_space_id = DS.data_space_id
LEFT JOIN sys.index_columns AS IC
    ON IX.object_id = IC.object_id
    AND IX.index_id = IC.index_id
LEFT JOIN sys.columns AS CL
    ON IC.object_id = CL.object_id
    AND IC.column_id = CL.column_id
WHERE SC.name = 'dw'
ORDER BY TB.name, IX.index_id, IC.index_column_id;
GO

SELECT
      PS.name AS PartitionScheme
    , PF.name AS PartitionFunction
    , PF.fanout AS PartitionCount
    , PF.boundary_value_on_right AS IsRangeRight
FROM sys.partition_schemes AS PS
INNER JOIN sys.partition_functions AS PF
    ON PS.function_id = PF.function_id
ORDER BY PS.name;
