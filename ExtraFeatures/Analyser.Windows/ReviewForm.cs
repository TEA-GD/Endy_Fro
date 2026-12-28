namespace Endy.Analyser;

public partial class ReviewForm : Form
{
    private Dictionary<string, EventGroup> groups = [];

    public ReviewForm()
    {
        InitializeComponent();
        if (System.ComponentModel.LicenseManager.UsageMode == System.ComponentModel.LicenseUsageMode.Designtime)
            return;
        source.SelectedIndex = 0;
        filter.SelectedIndex = 0;
        try { groups = ReviewStore.Load(ReviewStore.FilePath); }
        catch (Exception error)
        {
            MessageBox.Show(this, "Could not read your local review file. " + error.Message, Text);
            import.Enabled = false;
            return;
        }
        RefreshDevices();
        RefreshGrid();
        status.Text = ReviewStore.FilePath;
    }

    private async void ImportClick(object? sender, EventArgs e)
    {
        using var picker = new OpenFileDialog { Filter = "Endy logs (*.csv;*.log;*.jsonl;*.gz)|*.csv;*.log;*.jsonl;*.gz", Multiselect = true };
        if (picker.ShowDialog(this) != DialogResult.OK) return;
        string dataset = source.Text;
        import.Enabled = save.Enabled = false;
        status.Text = "Importing log files…";
        try
        {
            var result = await Task.Run(() =>
            {
                var updated = ReviewStore.Load(ReviewStore.FilePath);
                int added = 0, repeated = 0, rejected = 0;
                foreach (string filename in picker.FileNames)
                {
                    var counts = ReviewStore.Import(filename, dataset, updated);
                    added += counts.Added;
                    repeated += counts.Repeated;
                    rejected += counts.Rejected;
                }
                ReviewStore.Save(ReviewStore.FilePath, updated);
                return (updated, added, repeated, rejected);
            });
            groups = result.updated;
            RefreshDevices();
            RefreshGrid();
            status.Text = $"Added {result.added:N0}   ·   Already imported {result.repeated:N0}   ·   Rejected {result.rejected:N0}";
        }
        catch (Exception error) { MessageBox.Show(this, error.Message, "Import failed"); }
        finally { import.Enabled = true; SelectionChanged(null, EventArgs.Empty); }
    }

    private void FilterChanged(object? sender, EventArgs e) => RefreshGrid();

    private sealed record DeviceChoice(string Key, string Label)
    {
        public override string ToString() => Label;
    }

    private void RefreshDevices()
    {
        string previous = (device.SelectedItem as DeviceChoice)?.Key ?? "";
        var choices = groups.Values.SelectMany(group => group.Devices)
            .GroupBy(entry => entry.Key, StringComparer.Ordinal)
            .OrderBy(pair => pair.Key, StringComparer.Ordinal)
            .Select(pair => new DeviceChoice(pair.Key,
                $"{pair.Key} ({pair.Sum(entry => entry.Value.Count):N0})"));
        var all = choices.Prepend(new DeviceChoice("", "All devices")).ToList();
        device.DataSource = all;
        device.SelectedIndex = Math.Max(0, all.FindIndex(choice => choice.Key == previous));
    }

    private void RefreshGrid()
    {
        string query = search.Text.Trim();
        string selectedDevice = (device.SelectedItem as DeviceChoice)?.Key ?? "";
        grid.DataSource = groups.Values.Where(group =>
            (selectedDevice.Length == 0 || group.Devices.ContainsKey(selectedDevice)) &&
            (filter.SelectedIndex <= 0 || group.Verdict == filter.Text) &&
            (group.Summary.Contains(query, StringComparison.OrdinalIgnoreCase) ||
             group.Source.Contains(query, StringComparison.OrdinalIgnoreCase) ||
             group.Devices.Keys.Any(key => key.Contains(query, StringComparison.OrdinalIgnoreCase))))
            .OrderByDescending(group => group.Count).ThenBy(group => group.Summary).ToList();
        SelectionChanged(null, EventArgs.Empty);
    }

    private void SelectionChanged(object? sender, EventArgs e)
    {
        var group = grid.CurrentRow?.DataBoundItem as EventGroup;
        sample.Text = EventPreview.Format(group?.Sample ?? "");
        notes.Text = group?.Notes ?? "";
        verdict.SelectedItem = group?.Verdict ?? "Unreviewed";
        save.Enabled = group is not null && import.Enabled;
        details.Enabled = group is not null;
    }

    private void ShowObservations(object? sender, EventArgs e)
    {
        if (grid.CurrentRow?.DataBoundItem is not EventGroup group) return;
        using var window = new ObservationsForm(group);
        window.ShowDialog(this);
    }

    private void SaveClick(object? sender, EventArgs e)
    {
        if (grid.CurrentRow?.DataBoundItem is not EventGroup group) return;
        var previous = (group.Verdict, group.Notes, group.ReviewedAt);
        group.Verdict = verdict.Text;
        group.Notes = notes.Text;
        group.ReviewedAt = DateTimeOffset.UtcNow.ToString("O");
        try { ReviewStore.Save(ReviewStore.FilePath, groups); }
        catch (Exception error)
        {
            (group.Verdict, group.Notes, group.ReviewedAt) = previous;
            MessageBox.Show(this, error.Message, "Could not save verdict");
            return;
        }
        status.Text = $"Saved {group.Verdict} verdict.";
        RefreshGrid();
    }
}
