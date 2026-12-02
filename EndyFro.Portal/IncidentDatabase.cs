using System.Configuration;
using System.Data;
using System.Data.SqlClient;

namespace EndyFro.Portal
{
    internal static class IncidentDatabase
    {
        private static readonly object InitializationLock = new object();
        private static bool initialized;

        private static string ConnectionString
        {
            get { return ConfigurationManager.ConnectionStrings["Incidents"].ConnectionString; }
        }

        internal static DataTable Read(string search, string status)
        {
            EnsureCreated();
            using (var connection = new SqlConnection(ConnectionString))
            using (var command = connection.CreateCommand())
            using (var adapter = new SqlDataAdapter(command))
            {
                command.CommandText = @"
SELECT TOP (100) Id, Summary, Status
FROM dbo.Incidents
WHERE (@Search = N'' OR CHARINDEX(@Search, Summary) > 0)
  AND (@Status = N'' OR Status = @Status)
ORDER BY Id DESC;";
                command.Parameters.Add("@Search", SqlDbType.NVarChar, 120).Value = search;
                command.Parameters.Add("@Status", SqlDbType.NVarChar, 20).Value = status;
                var table = new DataTable();
                adapter.Fill(table);
                return table;
            }
        }

        internal static void Add(string summary)
        {
            EnsureCreated();
            using (var connection = new SqlConnection(ConnectionString))
            using (var command = connection.CreateCommand())
            {
                command.CommandText = "INSERT INTO dbo.Incidents (Summary, Status) VALUES (@Summary, N'New');";
                command.Parameters.Add("@Summary", SqlDbType.NVarChar, 120).Value = summary;
                connection.Open();
                command.ExecuteNonQuery();
            }
        }

        private static void EnsureCreated()
        {
            lock (InitializationLock)
            {
                if (initialized)
                {
                    return;
                }

                // Hold the same SQL session lock throughout database creation and seeding.
                var setup = new SqlConnectionStringBuilder(ConnectionString)
                {
                    InitialCatalog = "master",
                    Pooling = false
                };

                using (var connection = new SqlConnection(setup.ConnectionString))
                using (var command = connection.CreateCommand())
                {
                    connection.Open();
                    command.CommandText = @"
DECLARE @LockResult int;
EXEC @LockResult = sys.sp_getapplock
    @Resource = N'EndyFroDemo.Setup', @LockMode = N'Exclusive', @LockOwner = N'Session', @LockTimeout = 15000;
IF @LockResult < 0
BEGIN
    THROW 50001, 'Could not acquire the incident database setup lock.', 1;
END;
IF DB_ID(N'EndyFroDemo') IS NULL
    EXEC(N'CREATE DATABASE [EndyFroDemo]');";
                    command.CommandTimeout = 60;
                    command.ExecuteNonQuery();

                    connection.ChangeDatabase("EndyFroDemo");
                    command.CommandText = @"
SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID(N'dbo.Incidents', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Incidents (
        Id int IDENTITY(1, 1) PRIMARY KEY,
        Summary nvarchar(120) NOT NULL,
        Status nvarchar(20) NOT NULL CHECK (Status IN (N'New', N'In progress', N'Resolved'))
    );
    INSERT INTO dbo.Incidents (Summary, Status) VALUES
        (N'VPN drops during sign-in', N'New'),
        (N'Shared mailbox fails to sync', N'In progress'),
        (N'Warehouse printer is back online', N'Resolved');
END;
COMMIT TRANSACTION;";
                    command.ExecuteNonQuery();
                }

                initialized = true;
            }
        }
    }
}
