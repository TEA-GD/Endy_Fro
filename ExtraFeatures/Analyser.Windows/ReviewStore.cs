using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.VisualBasic.FileIO;

namespace Endy.Analyser;

public sealed class EventGroup
{
    public string Source { get; set; } = "";
    public string Summary { get; set; } = "";
    public string Verdict { get; set; } = "Unreviewed";
    public string Notes { get; set; } = "";
    public string? ReviewedAt { get; set; }
    public string Sample { get; set; } = "";
    public HashSet<string> Observations { get; set; } = [];
    public Dictionary<string, HashSet<string>> Devices { get; set; } = [];
    public Dictionary<string, string> ObservationDetails { get; set; } = [];
    public int Count => Observations.Count;
}

internal static class ReviewStore
{
    internal static readonly string FilePath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "EndyAnalyser", "windows-review.json");

    internal static Dictionary<string, EventGroup> Load(string path) =>
        File.Exists(path)
            ? JsonSerializer.Deserialize<Dictionary<string, EventGroup>>(File.ReadAllText(path)) ?? []
            : [];

    internal static void Save(string path, Dictionary<string, EventGroup> groups)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temporary, JsonSerializer.Serialize(groups));
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    internal static (int Added, int Repeated, int Rejected) Import(
        string file, string source, Dictionary<string, EventGroup> groups)
    {
        if (!Path.GetExtension(file).Equals(".csv", StringComparison.OrdinalIgnoreCase))
            return ImportRows(ArchiveRows(file, source), source, groups);

        string header;
        using (var reader = new StreamReader(file, new UTF8Encoding(false, true)))
            header = reader.ReadLine() ?? "";
        using var parser = new TextFieldParser(file, new UTF8Encoding(false, true), detectEncoding: true);
        parser.HasFieldsEnclosedInQuotes = true;
        parser.SetDelimiters(header.Count(character => character == ';') >
            header.Count(character => character == ',') ? ";" : ",");
        return ReadRows(parser, parser.ReadFields() ?? [], source, groups);
    }

    private static IEnumerable<Dictionary<string, string>?> ArchiveRows(string file, string source)
    {
        var command = new System.Diagnostics.ProcessStartInfo("py")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        command.ArgumentList.Add("-3");
        command.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "Parsers", "parse_archive.py"));
        command.ArgumentList.Add(source);
        command.ArgumentList.Add(file);
        using var process = StartParser(command);
        var errors = process.StandardError.ReadToEndAsync();
        while (process.StandardOutput.ReadLine() is string line)
            yield return JsonSerializer.Deserialize<Dictionary<string, string>>(line);

        process.WaitForExit();
        if (process.ExitCode != 0)
            throw new InvalidDataException(errors.GetAwaiter().GetResult().Trim());
    }

    private static System.Diagnostics.Process StartParser(System.Diagnostics.ProcessStartInfo command)
    {
        try { return System.Diagnostics.Process.Start(command)!; }
        catch (System.ComponentModel.Win32Exception error)
        {
            throw new InvalidOperationException("Raw archive imports require Python 3 with the Windows py launcher.", error);
        }
    }

    private static (int, int, int) ReadRows(TextFieldParser parser, string[] header,
        string source, Dictionary<string, EventGroup> groups)
    {
        if (!header.Any(field => field.Equals("event_type", StringComparison.OrdinalIgnoreCase) ||
                                 field.Equals("event_code", StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("Choose an Endy CSV export with event column headers.");
        return ImportRows(CsvRows(parser, header), source, groups);
    }

    private static IEnumerable<Dictionary<string, string>?> CsvRows(TextFieldParser parser, string[] header)
    {
        while (!parser.EndOfData)
        {
            string[]? values;
            try { values = parser.ReadFields(); }
            catch (MalformedLineException) { values = null; }
            if (values is null || values.Length != header.Length)
            {
                yield return null;
                continue;
            }
            var row = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < header.Length; i++) row[header[i]] = values[i];
            yield return row;
        }
    }

    private static (int Added, int Repeated, int Rejected) ImportRows(
        IEnumerable<Dictionary<string, string>?> rows, string source, Dictionary<string, EventGroup> groups)
    {
        int added = 0, repeated = 0, rejected = 0;
        foreach (var row in rows)
        {
            if (row is null) { rejected++; continue; }
            string Get(params string[] names) => names.Select(name => row.GetValueOrDefault(name))
                .FirstOrDefault(value => !string.IsNullOrWhiteSpace(value))?.Trim() ?? "";

            string host = Get("endpoint_name", "host");
            string type = Get("event_code", "event_type", "event_name");
            string program = Get("executable", "Путь к приложению", "process_name", "application");
            string target = Get("destination_ip", "destination_host", "dst", "dhost");
            string port = Get("destination_port", "dpt");
            string protocol = Get("protocol", "proto").ToUpperInvariant();
            string outcome = Get("outcome", "Результат", "Описание результата");
            string message = Get("message");
            if (type.Length == 0) { rejected++; continue; }

            string[] fields = source switch
            {
                "Kaspersky" => [host, type, program, Get("Объект", "Название объекта"),
                    Get("Запрашиваемый веб-адрес"), Get("Пользователь"), outcome, message],
                "2FA" => [host, type, Get("source_ip", "src"), Get("username", "duser"), outcome, message],
                _ when host.Length > 0 && target.Length > 0 && port.Length > 0 && protocol.Length > 0 =>
                    [host, type, target, port, protocol, program, outcome],
                _ when host.Length > 0 && program.Length > 0 && type.Contains("PROCESS", StringComparison.OrdinalIgnoreCase) =>
                    [host, type, program, outcome],
                _ => [host, type, target, port, protocol, program, outcome, message],
            };
            string key = Hash(new[] { source }.Concat(fields));
            string eventId = Get("event_id");
            string identity = eventId.Length > 0
                ? Hash(new[] { host, eventId })
                : Hash(row.OrderBy(pair => pair.Key, StringComparer.OrdinalIgnoreCase)
                    .SelectMany(pair => new[] { pair.Key.ToLowerInvariant(), pair.Value }));
            if (!groups.TryGetValue(key, out EventGroup? group))
            {
                group = new EventGroup
                {
                    Source = source, Summary = string.Join("  ·  ", fields.Where(field => field.Length > 0)),
                    Sample = JsonSerializer.Serialize(row, new JsonSerializerOptions { WriteIndented = true }),
                };
                groups.Add(key, group);
            }
            // Pair addresses only with names describing the same endpoint.
            var (deviceName, address) = source switch
            {
                "Agent events" => (Get("host", "source_domain_name"), Get("source_ip")),
                "Kaspersky" => (Get("endpoint_name"), Get("endpoint_ip")),
                _ => (Get("endpoint_name", "device_name"), Get("endpoint_ip", "device_ip")),
            };
            if (deviceName.Length > 0 && System.Net.IPAddress.TryParse(address, out var ip))
            {
                string device = $"{deviceName.TrimEnd('.').ToLowerInvariant()} | {ip}";
                if (!group.Devices.TryGetValue(device, out var observations))
                    group.Devices[device] = observations = [];
                observations.Add(identity);
            }
            // Reimports also recover details for observations saved by older versions.
            if (!group.ObservationDetails.ContainsKey(identity))
                group.ObservationDetails.Add(identity, JsonSerializer.Serialize(row));

            if (group.Observations.Add(identity)) added++; else repeated++;
        }
        return (added, repeated, rejected);
    }

    private static string Hash(IEnumerable<string> values) =>
        Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(values)));
}
