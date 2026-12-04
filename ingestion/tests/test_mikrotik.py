import json
from pathlib import Path
import subprocess
import sys
import unittest


IMPORTER = Path(__file__).resolve().parents[1] / "import_logs.py"


class MikroTikImportTests(unittest.TestCase):
    def preview(self, records):
        result = subprocess.run(
            [sys.executable, str(IMPORTER), "import", "--module", "mikrotik",
             "--source", "test-router", "--dry-run", "-"],
            input=records, text=True, capture_output=True, check=False,
        )
        events = [json.loads(line) for line in result.stdout.splitlines()]
        return result, events

    def test_concatenated_routeros_records(self):
        records = [
            ("<62>2026-12-04T12:12:20.0002+0300 router local query: #123 example.test. A",
             "dns_query", {"query_id": "123", "query_name": "example.test.", "query_type": "A"}),
            ("<62>2026-12-04T12:12:20.0003+0300 router done query: #123 dns name does not exist",
             "dns_response", {"query_id": "123", "rcode": "NXDOMAIN"}),
            ("<63>2026-12-04T12:12:20.0004+0300 router     Msg-Type = ack",
             "dhcp_option", {"option": "Msg-Type", "value": "ack"}),
            ("<63>2026-12-04T12:12:20.0005+0300 router default on bridge sending ack with id 42",
             "dhcp_packet", {"interface": "bridge", "id": "42", "type": "ack"}),
            ("<63>2026-12-04T12:12:20.0006+0300 router ether5 rx bpdu protoId: 0x0",
             "bridge_stp", {"interface": "ether5", "direction": "rx"}),
        ]
        result, events = self.preview("".join(raw for raw, _, _ in records) + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(events), len(records))
        for event, (raw, event_type, fields) in zip(events, records):
            self.assertEqual(event["raw_line"], raw)
            self.assertEqual(event["event_type"], event_type)
            self.assertEqual(event["host"], "router")
            for name, value in fields.items():
                self.assertEqual(event["details"][name], value)
        self.assertEqual(events[0]["occurred_at"], "2026-12-04 12:12:20.000200+03:00")

    def test_keeps_valid_records_after_a_partial_prefix(self):
        raw = "<63>2026-12-04T12:12:20.0000+0300 router lease bound, extending"
        result, events = self.preview("partial fragment" + raw + "\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("parsed=1 rejected=1", result.stderr)
        self.assertEqual(events[0]["raw_line"], raw)

    def test_priority_like_text_stays_inside_message(self):
        raw = "<63>2026-12-04T12:12:20.0000+0300 router debug value <62> is literal"
        result, events = self.preview(raw + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([event["raw_line"] for event in events], [raw])

    def test_bare_cef_still_imports(self):
        raw = "CEF:0|MikroTik|RouterOS|7.20|login|Router login|5|suser=admin"
        result, events = self.preview(raw + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events[0]["username"], "admin")


if __name__ == "__main__":
    unittest.main()
