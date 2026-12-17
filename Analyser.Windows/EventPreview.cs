using System.Text.Json;

namespace Endy.Analyser;

internal static class EventPreview
{
    internal static string Format(string sample)
    {
        if (string.IsNullOrEmpty(sample)) return "";

        using var document = JsonDocument.Parse(sample);
        var lines = document.RootElement.EnumerateObject()
            .Select(field => $"{field.Name}: {field.Value.GetString()}");
        return string.Join(Environment.NewLine, lines).ReplaceLineEndings(Environment.NewLine);
    }
}
