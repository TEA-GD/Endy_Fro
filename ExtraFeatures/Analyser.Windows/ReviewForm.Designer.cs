namespace Endy.Analyser;

partial class ReviewForm
{
    private DataGridView grid = null!;
    private ComboBox source = null!, filter = null!, verdict = null!;
    private TextBox search = null!, notes = null!, sample = null!;
    private ComboBox device = null!;
    private Button details = null!;
    private Button import = null!, save = null!;
    private Label status = null!;

    private void InitializeComponent()
    {
        grid = new DataGridView();
        source = new ComboBox();
        device = new ComboBox();
        filter = new ComboBox();
        verdict = new ComboBox();
        search = new TextBox();
        notes = new TextBox();
        sample = new TextBox();
        import = new Button();
        details = new Button();
        save = new Button();
        status = new Label();
        SuspendLayout();

        source.SetBounds(12, 12, 142, 28);
        source.DropDownStyle = ComboBoxStyle.DropDownList;
        source.Items.AddRange(new object[] { "Agent events", "Kaspersky", "MikroTik", "2FA" });
        source.AccessibleName = "Log source";
        import.SetBounds(162, 11, 142, 28);
        import.Text = "Import files…";
        import.Click += ImportClick;

        filter.SetBounds(320, 12, 132, 28);
        filter.DropDownStyle = ComboBoxStyle.DropDownList;
        filter.Items.AddRange(new object[] { "All verdicts", "Unreviewed", "Safe", "Unsafe" });
        filter.AccessibleName = "Filter by verdict";
        filter.SelectedIndexChanged += FilterChanged;
        search.SetBounds(464, 12, 280, 28);
        search.PlaceholderText = "Search events, name or IP";
        search.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
        search.TextChanged += FilterChanged;

        device.SetBounds(756, 12, 252, 28);
        device.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        device.DropDownStyle = ComboBoxStyle.DropDownList;
        device.AccessibleName = "Device by name and IP";
        device.SelectedIndexChanged += FilterChanged;

        grid.SetBounds(12, 50, 996, 345);
        grid.Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        grid.ReadOnly = true;
        grid.AllowUserToAddRows = false;
        grid.AllowUserToDeleteRows = false;
        grid.MultiSelect = false;
        grid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
        grid.AutoGenerateColumns = false;
        grid.Columns.AddRange(
            new DataGridViewTextBoxColumn { HeaderText = "Source", DataPropertyName = "Source", Width = 115 },
            new DataGridViewTextBoxColumn { HeaderText = "Event group", DataPropertyName = "Summary",
                AutoSizeMode = DataGridViewAutoSizeColumnMode.Fill },
            new DataGridViewTextBoxColumn { HeaderText = "Count", DataPropertyName = "Count", Width = 70 },
            new DataGridViewTextBoxColumn { HeaderText = "Verdict", DataPropertyName = "Verdict", Width = 105 });
        grid.SelectionChanged += SelectionChanged;

        sample.SetBounds(12, 408, 996, 132);
        sample.Anchor = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        sample.Multiline = true;
        sample.ReadOnly = true;
        sample.ScrollBars = ScrollBars.Vertical;
        sample.AccessibleName = "Sample event";

        verdict.SetBounds(12, 551, 142, 28);
        verdict.Anchor = AnchorStyles.Bottom | AnchorStyles.Left;
        verdict.DropDownStyle = ComboBoxStyle.DropDownList;
        verdict.Items.AddRange(new object[] { "Unreviewed", "Safe", "Unsafe" });
        verdict.AccessibleName = "Selected group verdict";
        notes.SetBounds(162, 551, 704, 28);
        notes.Anchor = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        notes.PlaceholderText = "Analyst notes";
        save.SetBounds(876, 550, 132, 28);
        save.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
        save.Text = "Save verdict";
        save.Click += SaveClick;
        details.SetBounds(12, 590, 164, 28);
        details.Anchor = AnchorStyles.Bottom | AnchorStyles.Left;
        details.Text = "View all observations";
        details.Click += ShowObservations;

        status.SetBounds(186, 593, 822, 24);
        status.Anchor = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;

        AutoScaleMode = AutoScaleMode.Font;
        ClientSize = new System.Drawing.Size(1020, 626);
        MinimumSize = new System.Drawing.Size(850, 460);
        Text = "Endy Analyser";
        Controls.AddRange(new Control[] { source, import, filter, search, device, grid, sample, verdict, notes, save, details, status });
        ResumeLayout(false);
        PerformLayout();
    }
}
