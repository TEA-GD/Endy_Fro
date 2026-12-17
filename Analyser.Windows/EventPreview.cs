using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Endy.Analyser;

internal static class EventPreview
{
    private const string RussianLetters = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя";
    private static readonly string[] LatinLetters =
    [
        "a", "b", "v", "g", "d", "e", "yo", "zh", "z", "i", "y", "k", "l",
        "m", "n", "o", "p", "r", "s", "t", "u", "f", "kh", "ts", "ch", "sh",
        "shch", "'", "y", "'", "e", "yu", "ya"
    ];

    internal static string Format(string sample)
    {
        if (string.IsNullOrEmpty(sample)) return "";
        using var document = JsonDocument.Parse(sample);
        var lines = document.RootElement.EnumerateObject()
            .Select(field => $"{field.Name}: {field.Value.GetString()}");
        return ToAscii(string.Join(Environment.NewLine, lines)).ReplaceLineEndings(Environment.NewLine);
    }

    private static string ToAscii(string text)
    {
        var result = new StringBuilder(text.Length);
        foreach (Rune character in text.Normalize(NormalizationForm.FormC).EnumerateRunes())
        {
            if (character.IsAscii)
            {
                if (!Rune.IsControl(character) || character.Value is '\r' or '\n' or '\t')
                    result.Append((char)character.Value);
                continue;
            }

            int letter = RussianLetters.IndexOf(Rune.ToLowerInvariant(character).ToString(), StringComparison.Ordinal);
            if (letter >= 0)
            {
                string replacement = LatinLetters[letter];
                result.Append(Rune.IsUpper(character)
                    ? char.ToUpperInvariant(replacement[0]) + replacement[1..]
                    : replacement);
                continue;
            }

            string decomposed = character.ToString().Normalize(NormalizationForm.FormD);
            if (decomposed[0] <= 127 && decomposed.Skip(1).All(mark =>
                char.GetUnicodeCategory(mark) == UnicodeCategory.NonSpacingMark))
            {
                result.Append(decomposed[0]);
                continue;
            }

            result.Append(character.Value switch
            {
                0x00A0 => " ",
                0x2013 or 0x2014 => "-",
                0x2018 or 0x2019 => "'",
                0x00AB or 0x00BB or 0x201C or 0x201D => "\"",
                0x2026 => "...",
                _ => "?"
            });
        }
        return result.ToString();
    }
}
