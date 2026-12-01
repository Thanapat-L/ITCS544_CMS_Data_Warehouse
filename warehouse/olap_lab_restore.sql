-- Run from master with sqlcmd -b. Keep the copy-only backup after the restore.
IF DB_NAME() <> N'master' OR DB_ID(N'ITCS544_CMS_OLAP_LAB') IS NOT NULL
    THROW 51030, 'A new lab database is required. Existing databases are preserved.', 1;
IF EXISTS (
    SELECT 1 FROM sys.dm_exec_requests AS R
    WHERE R.database_id = DB_ID(N'ITCS544_CMS_DW') AND R.session_id > 50
)
    THROW 51031, 'The source warehouse is busy.', 1;

DECLARE @BackupPath NVARCHAR(4000) = CONVERT(NVARCHAR(4000), SERVERPROPERTY('InstanceDefaultBackupPath'));
DECLARE @DataPath NVARCHAR(4000) = CONVERT(NVARCHAR(4000), SERVERPROPERTY('InstanceDefaultDataPath'));
DECLARE @LogPath NVARCHAR(4000) = CONVERT(NVARCHAR(4000), SERVERPROPERTY('InstanceDefaultLogPath'));
DECLARE @Backup NVARCHAR(4000) = CONCAT(@BackupPath, N'\ITCS544_CMS_OLAP_LAB_copyonly.bak');
DECLARE @Data NVARCHAR(4000) = CONCAT(@DataPath, N'\ITCS544_CMS_OLAP_LAB.mdf');
DECLARE @Log NVARCHAR(4000) = CONCAT(@LogPath, N'\ITCS544_CMS_OLAP_LAB_log.ldf');

IF @BackupPath IS NULL OR @DataPath IS NULL OR @LogPath IS NULL
    THROW 51032, 'SQL Server default paths are unavailable.', 1;
IF EXISTS (SELECT 1 FROM sys.dm_os_file_exists(@Backup) WHERE file_exists = 1)
    THROW 51033, 'A prior lab backup is present. Verify and reuse it manually.', 1;
IF EXISTS (SELECT 1 FROM sys.dm_os_file_exists(@Data) WHERE file_exists = 1)
    OR EXISTS (SELECT 1 FROM sys.dm_os_file_exists(@Log) WHERE file_exists = 1)
    THROW 51034, 'A lab database file already exists.', 1;
IF EXISTS (
    SELECT 1
    FROM sys.master_files AS F
    CROSS APPLY sys.dm_os_volume_stats(F.database_id, F.file_id) AS V
    WHERE F.database_id IN (2, DB_ID(N'ITCS544_CMS_DW'))
        AND V.available_bytes < CONVERT(BIGINT, 100) * 1073741824
)
    THROW 51035, 'Insufficient free disk space for the planned lab.', 1;

BACKUP DATABASE ITCS544_CMS_DW TO DISK = @Backup
    WITH COPY_ONLY, CHECKSUM, COMPRESSION, STATS = 10;
RESTORE VERIFYONLY FROM DISK = @Backup WITH CHECKSUM;

RESTORE DATABASE ITCS544_CMS_OLAP_LAB FROM DISK = @Backup
    WITH MOVE N'ITCS544_CMS_DW' TO @Data
       , MOVE N'ITCS544_CMS_DW_log' TO @Log
       , CHECKSUM
       , STATS = 10;

ALTER DATABASE ITCS544_CMS_OLAP_LAB SET RECOVERY SIMPLE;
SELECT @Backup AS BackupPath, @Data AS LabDataPath, @Log AS LabLogPath;
