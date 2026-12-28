<%@ Page Language="C#" AutoEventWireup="true" CodeBehind="Default.aspx.cs" Inherits="EndyFro.Portal.IncidentQueue" %>
<!doctype html>
<html lang="en">
<head runat="server">
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Incident queue | Endy Service Desk</title>
    <link rel="stylesheet" href="Site.css" />
</head>
<body>
    <header>Endy Service Desk</header>
    <main>
        <h1>Incident queue</h1>
        <form id="PortalForm" runat="server">
            <div class="toolbar">
                <asp:Label ID="SearchLabel" runat="server" AssociatedControlID="SearchText" Text="Search summary" />
                <asp:TextBox ID="SearchText" runat="server" MaxLength="120" />
                <asp:Label ID="StatusLabel" runat="server" AssociatedControlID="StatusFilter" Text="Status" />
                <asp:DropDownList ID="StatusFilter" runat="server">
                    <asp:ListItem Text="All statuses" Value="" />
                    <asp:ListItem>New</asp:ListItem>
                    <asp:ListItem>In progress</asp:ListItem>
                    <asp:ListItem>Resolved</asp:ListItem>
                </asp:DropDownList>
                <asp:Button ID="FilterButton" runat="server" Text="Apply filters" OnClick="FilterQueue" />
            </div>
            <div class="grid-scroll">
                <asp:GridView ID="IncidentsGrid" runat="server" AutoGenerateColumns="False"
                    CssClass="queue" GridLines="None" EmptyDataText="No incidents match these filters.">
                    <Columns>
                        <asp:BoundField DataField="Id" HeaderText="ID" HtmlEncode="False" DataFormatString="INC-{0:D4}" />
                        <asp:BoundField DataField="Summary" HeaderText="Summary" />
                        <asp:BoundField DataField="Status" HeaderText="Status" />
                    </Columns>
                </asp:GridView>
            </div>
            <div class="editor">
                <h2>Add an incident</h2>
                <asp:Label ID="SummaryLabel" runat="server" AssociatedControlID="NewSummary" Text="Summary" />
                <asp:TextBox ID="NewSummary" runat="server" MaxLength="120" />
                <asp:Button ID="AddButton" runat="server" Text="Add incident" OnClick="AddIncident" />
                <p role="status"><asp:Label ID="Feedback" runat="server" /></p>
            </div>
        </form>
    </main>
</body>
</html>
