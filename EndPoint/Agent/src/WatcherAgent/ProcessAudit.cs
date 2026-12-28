using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;

namespace WatcherAgent;

internal static class ProcessAudit
{
    // Audit Process Creation, independent of the Windows display language.
    private static readonly Guid Creation = new("0cce922b-69ae-11d9-bed3-505054503030");

    [StructLayout(LayoutKind.Sequential)]
    private struct Policy
    {
        public Guid Subcategory;
        public uint Flags;
        public Guid Category;
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.U1)]
    private static extern bool AuditQuerySystemPolicy(ref Guid id, uint count, out IntPtr result);

    [DllImport("advapi32.dll")]
    private static extern void AuditFree(IntPtr buffer);

    private static bool Enabled()
    {
        var id = Creation;
        if (!AuditQuerySystemPolicy(ref id, 1, out var buffer))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        try
        {
            var policy = Marshal.PtrToStructure<Policy>(buffer);
            return policy.Subcategory == Creation && (policy.Flags & 1) != 0;
        }
        finally { AuditFree(buffer); }
    }

    internal static void Enable(Func<string, string[], string> run)
    {
        if (!OperatingSystem.IsWindows())
            throw new PlatformNotSupportedException("Process creation auditing requires Windows.");
        EnsureEnabled(Enabled, () => run(Path.Combine(Environment.SystemDirectory, "auditpol.exe"),
            new[] { "/set", $"/subcategory:{Creation:B}", "/success:enable" }));
    }

    internal static void EnsureEnabled(Func<bool> check, Action enable)
    {
        if (check()) return;
        enable();
        if (!check())
            throw new IOException("Process Creation success auditing is still disabled. Check effective policy.");
    }
}
