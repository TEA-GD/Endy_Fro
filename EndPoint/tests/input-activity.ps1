$ErrorActionPreference = 'Stop'
$source = Get-Content -Raw "$PSScriptRoot/../Agent/src/WatcherAgent/InputActivity.cs"
Add-Type -CompilerOptions '/nullable:enable' -TypeDefinition ($source + @'

public static class InputTests
{
    public static void Run()
    {
        foreach (int mode in new[] { 0, 1, 2, 3, 4 })
        {
            var state = new InputActivity();
            for (int i = 0; i < 300; i += 5)
            {
                if (mode == 4 && i > 100) continue;
                long? latest = mode == 1 && i >= 125 ? 723 : 1;
                if (state.Sample("pc", 600+i, latest, mode != 2) != null)
                    throw new Exception("Premature report");
            }
            var result = state.Sample("pc", 900, mode == 3 ? 900 : 1, true);
            if (mode > 1 && result != null) throw new Exception("False idle");
            if (mode <= 1 && (result == null || result.Count != 4 ||
                result["EVENT_TYPE"] != "INPUT_5M_"+mode ||
                DateTimeOffset.Parse(result["TIMESTAMP_UTC"]).ToUnixTimeSeconds() != 600))
                throw new Exception("Bad interval " + mode);
        }
    }
}
'@)
[WatcherAgent.InputTests]::Run()
'Input checks passed'
