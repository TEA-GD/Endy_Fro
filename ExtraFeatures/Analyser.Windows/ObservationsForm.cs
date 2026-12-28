
namespace Endy.Analyser;

internal sealed class ObservationsForm : Form
{
    public ObservationsForm(EventGroup group)
    {
        Text = "Event observations";
        StartPosition = FormStartPosition.CenterParent;
        ClientSize = new System.Drawing.Size(920, 520);
        MinimumSize = new System.Drawing.Size(650, 380);

        var toolbar = new FlowLayoutPanel
        {
            Dock = DockStyle.Top,
            Height = 48,
            Padding = new Padding(8),
            WrapContents = false,
        };
        var picker = new NumericUpDown
        {
            Minimum = 1,
            Maximum = Math.Max(1, group.Count),
            Width = 85,
            Enabled = group.Count > 0,
            AccessibleName = "Observation number",
        };
        var status = new Label { AutoSize = true, Margin = new Padding(8, 6, 0, 0) };
        int missing = group.Count - group.ObservationDetails.Count;
        status.Text = missing > 0
            ? $"of {group.Count:N0}. Reimport the original logs to recover {missing:N0} missing records."
            : $"of {group.Count:N0}";
        toolbar.Controls.Add(new Label { Text = "Observation", AutoSize = true, Margin = new Padding(3, 6, 3, 0) });
        toolbar.Controls.Add(picker);
        toolbar.Controls.Add(status);

        var view = new TextBox
        {
            Dock = DockStyle.Fill,
            Multiline = true,
            ReadOnly = true,
            ScrollBars = ScrollBars.Vertical,
            AccessibleName = "Observation details",
        };
        Controls.Add(view);
        Controls.Add(toolbar);

        var identities = group.Observations.ToArray();
        void Display()
        {
            int index = (int)picker.Value - 1;
            view.Text = index < identities.Length &&
                group.ObservationDetails.TryGetValue(identities[index], out string? record)
                ? EventPreview.Format(record)
                : "Details are unavailable for this observation. Reimport the original file to recover them.";
        }
        picker.ValueChanged += (_, _) => Display();
        Display();
    }
}
