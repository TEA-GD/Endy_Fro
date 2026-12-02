using System;
using System.Web.UI;

namespace EndyFro.Portal
{
    public partial class IncidentQueue : Page
    {
        protected void Page_Load(object sender, EventArgs e)
        {
            if (!IsPostBack)
            {
                BindQueue();
            }
        }

        protected void FilterQueue(object sender, EventArgs e)
        {
            BindQueue();
        }

        protected void AddIncident(object sender, EventArgs e)
        {
            var summary = NewSummary.Text.Trim();
            if (summary.Length == 0 || summary.Length > 120)
            {
                Feedback.Text = "Enter a summary between 1 and 120 characters.";
                BindQueue();
                return;
            }

            IncidentDatabase.Add(summary);
            Response.Redirect("Default.aspx", false);
            Context.ApplicationInstance.CompleteRequest();
        }

        private void BindQueue()
        {
            var search = SearchText.Text.Trim();
            if (search.Length > 120)
            {
                search = search.Substring(0, 120);
            }

            IncidentsGrid.DataSource = IncidentDatabase.Read(search, StatusFilter.SelectedValue);
            IncidentsGrid.DataBind();
        }
    }
}
