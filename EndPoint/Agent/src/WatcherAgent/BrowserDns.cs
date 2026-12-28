using System.Diagnostics.Eventing.Reader;
using System.Runtime.Versioning;
using System.Xml.Linq;
using System.Text.RegularExpressions;

namespace WatcherAgent;

internal sealed class BrowserDns
{
    private static readonly HashSet<string> Browsers =
        ["chrome.exe","msedge.exe","firefox.exe","brave.exe","opera.exe","vivaldi.exe","browser.exe"];
    private DateTime next;
    private HashSet<long> seen = [];

    internal static Dictionary<string,string>? Parse(string xml, string host, string category, DateTime time)
    {
        var fields = XDocument.Parse(xml).Descendants()
            .Where(x => x.Name.LocalName == "Data" && x.Attribute("Name") != null)
            .ToDictionary(x => x.Attribute("Name")!.Value,x => x.Value);
        string image = fields.GetValueOrDefault("Image","").Split('\\','/').Last().ToLowerInvariant();
        string domain = fields.GetValueOrDefault("QueryName","").TrimEnd('.').ToLowerInvariant();
        if (!Browsers.Contains(image) || domain.Length > 253 || !domain.Contains('.') ||
            !Regex.IsMatch(domain, @"\A[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+\z") ||
            domain.EndsWith(".arpa") || System.Net.IPAddress.TryParse(domain,out _)) return null;
        return new()
        {
            ["EVENT_TYPE"]="BROWSER_DNS", ["EVENT_ID"]=Guid.NewGuid().ToString(),
            ["MONITORED_HOST"]=host, ["DEVICE_CATEGORY"]=category,
            ["TIMESTAMP_UTC"]=time.ToUniversalTime().ToString("o"),
            ["PROCESS_NAME"]=image, ["DOMAIN"]=domain,
            ["ACCOUNT"]=fields.GetValueOrDefault("User","")
        };
    }

    [SupportedOSPlatform("windows")]
    internal void Poll(AgentConfig cfg, Action<List<Dictionary<string,string>>> send)
    {
        if (DateTime.UtcNow < next) return;
        next = DateTime.UtcNow.AddSeconds(30);
        try
        {
            var query = new EventLogQuery("Microsoft-Windows-Sysmon/Operational",PathType.LogName,
                "*[System[EventID=22 and TimeCreated[timediff(@SystemTime) <= 120000]]]")
                { ReverseDirection = true };
            using var reader = new EventLogReader(query);
            HashSet<long> recent = [];
            List<Dictionary<string,string>> batch = [];
            for (int i=0;i<4096;i++)
            {
                using var record = reader.ReadEvent();
                if (record == null) break;
                if (record.RecordId is not long id || !recent.Add(id) || seen.Contains(id) ||
                    record.TimeCreated is not DateTime time) continue;
                var row = Parse(record.ToXml(),cfg.agent_id,cfg.device_category,time);
                if (row != null) batch.Add(row);
            }
            if (batch.Count>0) send(batch);
            seen = recent;
        }
        catch (Exception e) when (e is EventLogException or UnauthorizedAccessException or
            IOException or System.Xml.XmlException or ArgumentException or System.Security.SecurityException)
        {
            Console.Error.WriteLine("Browser DNS unavailable: "+e.GetType().Name);
        }
    }
}
