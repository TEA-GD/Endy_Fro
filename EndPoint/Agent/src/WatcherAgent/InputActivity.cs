using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;

namespace WatcherAgent;

// Only a per-PC bit leaves this class. No input hooks or individual input events.
internal sealed class InputActivity
{
    private const long Seconds = 300;
    private long start = -1, previous;
    private bool covered, active;
    private HashSet<int>? sessions;

    internal Dictionary<string,string>? Poll(string host)
    {
        var ids = new HashSet<int>();
        long? latest = null;
        bool valid = false;
        try
        {
            valid = ReadSessions(ids, out latest);
        }
        catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException
                                   or ArgumentOutOfRangeException)
        {
            // An unavailable provider must never stop network collection.
        }
        bool continuous = valid && (sessions == null || sessions.SetEquals(ids));
        sessions = ids;
        return Sample(host, DateTimeOffset.UtcNow.ToUnixTimeSeconds(), latest, continuous);
    }

    internal Dictionary<string,string>? Sample(string host, long now, long? latest, bool valid)
    {
        long bucket = now - now % Seconds;
        Dictionary<string,string>? result = null;
        if (latest > now) { valid = false; latest = null; }
        if (start >= 0 && (now < previous || now - previous > 45 || !valid)) covered = false;
        if (bucket != start)
        {
            // A newer input just after the boundary can mask an earlier one.
            if (start >= 0 && bucket == start + Seconds)
            {
                active |= latest >= start && latest < bucket;
                if (active || (covered && latest < start))
                {
                    result = new()
                    {
                        ["MONITORED_HOST"] = host,
                        ["EVENT_ID"] = Guid.NewGuid().ToString(),
                        ["TIMESTAMP_UTC"] = DateTimeOffset.FromUnixTimeSeconds(start)
                            .ToString("o", CultureInfo.InvariantCulture),
                        ["EVENT_TYPE"] = active ? "INPUT_5M_1" : "INPUT_5M_0"
                    };
                }
            }
            covered = valid && latest.HasValue && (now == bucket ||
                (start >= 0 && bucket == start + Seconds && now - previous <= 45 && now >= previous));
            active = false;
            start = bucket;
        }
        covered &= valid && latest.HasValue;
        active |= latest >= start;
        previous = now;
        return result;
    }

    // SYSTEM runs in session 0. Query active interactive sessions instead.
    [StructLayout(LayoutKind.Sequential)]
    private struct Session { public int Id; public IntPtr Station; public int State; }

    [DllImport("wtsapi32.dll", EntryPoint="WTSEnumerateSessionsW", ExactSpelling=true)]
    private static extern bool Enumerate(IntPtr server, int reserved, int version,
                                        out IntPtr list, out int count);
    [DllImport("wtsapi32.dll", EntryPoint="WTSQuerySessionInformationW", ExactSpelling=true)]
    private static extern bool Query(IntPtr server, int id, int kind, out IntPtr info, out int bytes);
    [DllImport("wtsapi32.dll", EntryPoint="WTSFreeMemory", ExactSpelling=true)]
    private static extern void Free(IntPtr ptr);

    private static bool ReadSessions(HashSet<int> ids, out long? latest)
    {
        latest = null;
        if (!Enumerate(IntPtr.Zero, 0, 1, out var list, out var count)) return false;
        bool valid = true;
        try
        {
            for (int i = 0; i < count; i++)
            {
                var session = Marshal.PtrToStructure<Session>(list + i * Marshal.SizeOf<Session>());
                if (session.Id <= 0 || session.State != 0) continue; // WTSActive
                ids.Add(session.Id);
                if (!Query(IntPtr.Zero, session.Id, 25, out var info, out int size))
                { valid = false; continue; }
                try
                {
                    // WTSINFOEXW level 1, x64: 8-byte header, 160 bytes before
                    // the FILETIMEs, then logon, connect, disconnect, last input.
                    // Skip the name fields without copying them into managed memory.
                    if (size < 208 || Marshal.ReadInt32(info) != 1 ||
                        Marshal.ReadInt32(info, 8) != session.Id || Marshal.ReadInt32(info, 12) != 0)
                    { valid = false; continue; }
                    long input = Marshal.ReadInt64(info, 192);
                    if (input <= 0 || input > Marshal.ReadInt64(info, 200))
                    { valid = false; continue; }
                    long seconds = DateTimeOffset.FromFileTime(input).ToUnixTimeSeconds();
                    latest = Math.Max(latest ?? seconds, seconds);
                }
                finally { Free(info); }
            }
        }
        finally { Free(list); }
        return valid && ids.Count != 0;
    }
}
