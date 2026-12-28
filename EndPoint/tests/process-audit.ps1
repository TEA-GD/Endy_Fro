# Isolated tests. No Windows policy is read or changed.
$ErrorActionPreference = "Stop"
$source = Get-Content -Raw "$PSScriptRoot/../Agent/src/WatcherAgent/ProcessAudit.cs"
Add-Type -TypeDefinition ($source + @'

public static class AuditTests
{
    public static void Verify()
    {
        int writes = 0;
        ProcessAudit.EnsureEnabled(() => true, () => writes++);
        if (writes != 0) throw new Exception("Changed an enabled policy");
        ProcessAudit.EnsureEnabled(() => writes > 0, () => writes++);
        if (writes != 1) throw new Exception("Unexpected number of changes");
        try
        {
            ProcessAudit.EnsureEnabled(() => false, () => writes++);
            throw new Exception("Failed verification was not reported");
        }
        catch (IOException) { }
        try
        {
            ProcessAudit.EnsureEnabled(() => throw new UnauthorizedAccessException(), () => writes++);
            throw new Exception("Access failure was ignored");
        }
        catch (UnauthorizedAccessException) { }
        if (writes != 2) throw new Exception("Retried or changed unreadable policy");
    }
}
'@)
[WatcherAgent.AuditTests]::Verify()
'Local audit checks passed'
