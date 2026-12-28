# Endy Analyser for Windows

This standalone WinForms prototype imports local CSV exports from Endy and
DBeaver. Choose the source type before importing a batch. The application
groups repeat observations, shows a sample CSV row, and saves Safe, Unsafe,
or Unreviewed verdicts and analyst notes on the PC.

## Open and redesign

1. Install Visual Studio 2022 17.8 or later with **.NET desktop development**
   and the .NET 8 SDK.
2. Open `Endy.Analyser.sln` and press **F5**.
3. In Solution Explorer, right-click `ReviewForm.cs` and choose **View Designer**.

The sample CSV is included under the repository's `ExtraFeatures/analyser` folder and copied
to the app's build output. Import it using **Agent events**. Six matching
connections should appear as one group with count six. Set its verdict to
**Safe**, add a note, and choose **Save verdict**. Importing the sample again
should leave the count and verdict intact.

The local review file is
`%LOCALAPPDATA%\EndyAnalyser\windows-review.json`. It contains a sample row and
observation fingerprints for each group, along with verdicts and notes.
CSV files must include column headers. The app accepts UTF-8 comma-delimited
or semicolon-delimited exports.

To build a self-contained Windows x64 executable from Developer PowerShell:

```powershell
dotnet publish .\Endy.Analyser.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true
```

Find the executable under `bin\Release\net8.0-windows\win-x64\publish`.

## Import raw Endy archives

Install Python 3.11 or later with the Windows `py` launcher. For Watcher
Agent JSONL archives, also run `py -3 -m pip install -r server/ingestion/requirements.txt`
from the repository root. That dependency is used by the shared agent
parser's field types. The desktop import opens local files only.

Select **Kaspersky**, **MikroTik**, **2FA**, or **Agent events**, click
**Import files**, and choose the matching daily `.log`, `.jsonl`, or
`.gz` files. The app runs Endy's parser modules locally and saves the result
in the same review store as CSV imports. For consistent counts, use one
input format per dataset when importing overlapping history.
