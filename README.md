# Endy Service Desk

A small browser-based incident queue built with ASP.NET Web Forms and C#. The page can be edited with the Visual Studio Web Forms designer.

## Run on Windows

1. In Visual Studio Installer, install the **ASP.NET and web development** workload, the **.NET Framework 4.8 targeting pack**, and **SQL Server Express LocalDB**.
2. Clone this repository and open **EndyFro.sln** in Visual Studio 2022.
3. Select **IIS Express** and press **F5**. If Visual Studio asks for a start page, right-click **Default.aspx** and choose **Set as Start Page**.

The first run creates the **EndyFroDemo** database on `(LocalDB)\MSSQLLocalDB` using your Windows account. It inserts three sample incidents. Use the search and status fields to filter the latest 100 matching rows. Use **Add incident** to save a new row that persists across app restarts. You can inspect the database in **View → SQL Server Object Explorer** by connecting to `(LocalDB)\MSSQLLocalDB` and opening **EndyFroDemo → Tables → dbo.Incidents**.

## Edit the page visually

Open **Default.aspx** in Solution Explorer and select **Design** or **Split**. Open **View → Toolbox** to drag Web Forms controls into the server form. Select a control and press **F4** to edit its properties. The grid fills from the database when the app runs. The C# event handlers are in **Default.aspx.cs**.

This demo uses SQL Server Express LocalDB. Moving it to PostgreSQL would involve changing the data access in **IncidentDatabase.cs** and supplying a PostgreSQL connection string on the server. The root **index.html** is the original static prototype.

## Log ingestion

See [Import system logs into PostgreSQL](ingestion/README.md).

## Log analysis and forwarding

See [Analyze and forward collected events](analysis/README.md).

## Browse PostgreSQL logs in a web browser

See the [Endy Log Browser setup](browser/README.md).

## Collect endpoint events with the Endy Agent

See the [Endy Agent setup](ingestion/ENDY-AGENT.md).

## Archive logs by source and day

See the [daily archive setup](ingestion/DAILY-ARCHIVES.md).
