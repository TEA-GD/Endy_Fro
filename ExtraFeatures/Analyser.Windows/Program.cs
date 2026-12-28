namespace Endy.Analyser;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        ApplicationConfiguration.Initialize();
        using var instance = new Mutex(true, "Local\\Endy.Analyser.WinForms", out bool first);
        if (first)
            Application.Run(new ReviewForm());
        else
            MessageBox.Show("Endy Analyser is already open.", "Endy Analyser");
    }
}
