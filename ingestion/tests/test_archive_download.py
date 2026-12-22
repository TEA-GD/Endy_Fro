from datetime import datetime, timedelta, timezone
from io import BytesIO
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "archive_admin", Path(__file__).resolve().parents[1] / "archive_admin.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class ArchiveDownloadTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        roots = {source: self.root / source for source in helper.ROOTS}
        patcher = patch.object(helper, "ROOTS", roots)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.today = datetime.now(timezone.utc).date()

    def archive(self, source, days, suffix=""):
        agent = "agent-PC1" if source == helper.AGENT_SOURCE else ""
        folder = helper.ROOTS[source] / agent
        folder.mkdir(parents=True, exist_ok=True)
        ext = "jsonl" if agent else "log"
        day = self.today - timedelta(days=days) if days is not None else None
        name = f"events-{day}.{ext}{suffix}" if day else "events.log"
        path = folder / name
        path.write_bytes(b"sample\x00data")
        row = next(row for row in helper.archive_rows(source, agent) if row["filename"] == name)
        return path, row

    def test_previous_dates_stream_original_bytes(self):
        for source in helper.ROOTS:
            for days, suffix in [(1, ""), (2, ".gz"), (90, ".zst"), (365, "")]:
                with self.subTest(source=source, days=days):
                    path, row = self.archive(source, days, suffix)
                    self.assertTrue(row["downloadable"])
                    output = BytesIO()
                    helper.download_archive(row["key"], output)
                    header, payload = output.getvalue().split(b"\n", 1)
                    self.assertEqual(json.loads(header)["size"], len(payload))
                    self.assertEqual(payload, path.read_bytes())

    def test_today_future_and_undated_have_no_download(self):
        for days in (0, -1, None):
            _, row = self.archive("2FA", days)
            self.assertFalse(row["downloadable"])
            with self.assertRaises(ValueError):
                helper.download_archive(row["key"], BytesIO())

    def test_changed_file_is_rejected(self):
        path, row = self.archive("2FA", 8)
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            helper.download_archive(row["key"], BytesIO())
