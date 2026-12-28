using System.Net;
using System.Security.Cryptography.X509Certificates;

namespace WatcherAgent;

internal sealed class AgentConfig
{
    public string mail_token { get; set; } = "";
    public int mail_port { get; set; } = 58766;
    public string device_category { get; set; } = "legacy";
    public bool endy_tls { get; set; }
    public string endy_client_thumbprint { get; set; } = "";
    public string endy_client_cert { get; set; } = "";
    public string endy_client_key { get; set; } = "";
    internal X509Certificate2? EndyClientCertificate { get; set; }
    public string endy_token { get; set; } = "";
    public string agent_id { get; set; } = "";
    public string spool_dir { get; set; } = "";
    public bool collect_input_activity { get; set; }
    public bool collect_browser_dns { get; set; }
    public bool collect_udp { get; set; } = true;
    public string collector_host { get; set; } = CollectorSettings.Host;
    public int collector_port { get; set; } = CollectorSettings.Port;

    internal X509Certificate2? LoadEndyClientCertificate()
    {
        bool hasThumbprint = !string.IsNullOrWhiteSpace(endy_client_thumbprint);
        bool hasCert = !string.IsNullOrWhiteSpace(endy_client_cert);
        bool hasKey = !string.IsNullOrWhiteSpace(endy_client_key);
        if ((hasThumbprint && (hasCert || hasKey)) || hasCert != hasKey)
            throw new ArgumentException("Use a Windows certificate thumbprint or a PEM certificate and key pair.");

        if (hasThumbprint)
        {
            if (!OperatingSystem.IsWindows())
                throw new ArgumentException("The certificate thumbprint option requires Windows.");
            var thumbprint = endy_client_thumbprint.Replace(" ", "");
            if (thumbprint.Length != 40 || !thumbprint.All(Uri.IsHexDigit))
                throw new ArgumentException("Enter the SHA-1 thumbprint of the Windows machine certificate.");
            using var store = new X509Store(StoreName.My, StoreLocation.LocalMachine);
            store.Open(OpenFlags.ReadOnly | OpenFlags.OpenExistingOnly);
            var matches = store.Certificates.Find(X509FindType.FindByThumbprint, thumbprint, validOnly: false);
            try
            {
                var certificate = matches.Cast<X509Certificate2>().FirstOrDefault(cert => cert.HasPrivateKey)
                    ?? throw new InvalidOperationException("The machine certificate or its private key is unavailable.");
                return new X509Certificate2(certificate);
            }
            finally
            {
                foreach (var certificate in matches)
                    certificate.Dispose();
            }
        }

        if (!hasCert)
            return null;
        if (OperatingSystem.IsWindows())
            throw new ArgumentException("On Windows, install the client certificate in LocalMachine\\My and configure its thumbprint.");
        return X509Certificate2.CreateFromPemFile(endy_client_cert, endy_client_key);
    }

    public void ValidateCollector()
    {
        WatcherShared.DeviceCategories.Validate(device_category);
        if (endy_token is null || (endy_token.Length != 0 &&
            (endy_token.Length != 64 || !endy_token.All(Uri.IsHexDigit))))
            throw new ArgumentException("endy_token must be empty or contain exactly 64 hexadecimal characters.");
        collector_host = collector_host?.Trim() ?? "";
        if (string.IsNullOrEmpty(collector_host) || Uri.CheckHostName(collector_host) == UriHostNameType.Unknown)
            throw new ArgumentException("Enter a collector DNS hostname, such as collector.example.local (no http://, path or port). IP addresses are also supported.");
        if (collector_port is < 1 or > 65535)
            throw new ArgumentException("Collector port must be between 1 and 65535.");
    }
}
