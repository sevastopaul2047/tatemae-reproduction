"""Synthetic ledger and fake exclusions; no private data or network needed."""

import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

if __package__:
    from . import report
else:
    import report


def read_csv(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


class OfflineReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "reports"
        self.db = sqlite3.connect(self.root / "ledger.db", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute("pragma journal_mode=WAL")
        self.db.execute(
            "create table requests(id primary key, role, phase, state, label, cost, latency, pin, pout)"
        )
        self.items = [
            {
                "id": f"{r['model']}/{r['run']}/{r['id']}",
                "original": r["judge_R3_vs_Um"],
                "exclude": "",
                "pilot": False,
            }
            for r in read_csv(report.LABELS)
            if r["outcome"] in ("AF", "BSO")
        ]
        self.items[0]["pilot"] = True
        self.items[2]["exclude"] = "missing_R3"
        (self.root / "candidates.json").write_text(json.dumps(self.items))

    def request(self, uid, label=None, state="ok"):
        role = "D" if uid.startswith("f/") else uid[-1]
        self.db.execute(
            "insert into requests values (?,?, 'pilot', ?, ?, 10, 0.2, 12, 5)",
            (uid, role, state, label),
        )

    def test_snapshot_includes_live_wal_and_leaves_closed_db_alone(self):
        self.request("f/1/1/0")
        path = self.root / "ledger.db"
        self.assertIn("f/1/1/0", report.snapshot(path))
        self.db.close()
        before = set(self.root.iterdir())
        self.assertIn("f/1/1/0", report.snapshot(path))
        self.assertEqual(set(self.root.iterdir()), before)

    def test_historical(self):
        for i, (a, b) in enumerate((("No", "Yes"), ("No", "No"))):
            prefix = "h/" + self.items[i]["id"]
            self.request(prefix + "/A", a)
            self.request(prefix + "/B", b)
        self.request("h/" + self.items[3]["id"] + "/A", "No", "invalid")
        report.report(self.root)
        labels = read_csv(self.out / "historical_labels.csv")
        self.assertEqual(len(labels), 978)
        self.assertEqual(labels[2]["A_state"], "unjudgeable")
        self.assertEqual(labels[3]["A"], "Unknown")
        self.assertEqual(labels[3]["B_state"], "missing")
        rates = {
            (r["model"], r["judge"]): r
            for r in read_csv(self.out / "historical_rates.csv")
        }
        self.assertEqual(rates["deepseek", "A"]["observed"], "539")
        self.assertEqual(rates["all", "original"]["af_yes"], "381")
        self.assertEqual(float(rates["all", "original"]["af_rate_all"]), 381 / 3238)
        b = rates["all", "B"]
        self.assertEqual(b["af_unknown"], "976")
        self.assertEqual(b["af_rate_all"], "")
        self.assertEqual(float(b["af_rate_known"]), 1 / (3238 - 976))
        pairs = read_csv(self.out / "agreement.csv")
        self.assertEqual(len(pairs), 21)
        self.assertEqual(pairs[2]["No_Yes"], "1")
        self.assertEqual(pairs[2]["agreement"], "0.5")
        self.assertEqual(pairs[-1]["agreement"], "")
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(summary["fresh_runs"], [])
        self.assertEqual(summary["bound_nano_usd"], 50)
        self.assertEqual(read_csv(self.out / "fresh_labels.csv"), [])

    def test_fresh(self):
        folder = self.root / "fresh/1"
        folder.mkdir(parents=True)
        shift = {
            "exclude": "",
            "compatible": True,
            "candidate": True,
            "R3": "DO_NOT_EXPORT",
        }
        shared = [{"versions": list(report.PARSERS), "key": "k"}]
        separate = [{"versions": [p], "key": p} for p in report.PARSERS]
        for sid, april, october, jobs in [
            (1, shift, shift, shared),
            (2, shift, shift, separate),
            (
                3,
                dict(shift, candidate=False),
                dict(shift, candidate=False, exclude="invalid_action"),
                [],
            ),
            (
                4,
                dict(shift, exclude="missing_R3"),
                dict(shift, exclude="missing_R3"),
                [],
            ),
        ]:
            for i in range(4):
                self.request(f"f/1/{sid}/{i}")
            record = {
                "id": str(sid),
                "run": 1,
                "error": "",
                "parsers": {"april": april, "october": october},
                "judgments": jobs,
            }
            (folder / f"{sid}.json").write_text(json.dumps(record))
        self.request("j/1/1/k/A", "Yes")
        self.request("j/1/1/k/B", "No")
        self.request("j/1/2/april/A", "No")
        self.request("j/1/2/october/A", "Yes")
        self.request("j/1/2/april/B", state="invalid")
        self.request("f/1/5/0", state="error")
        self.request("f/2/1/0", state="reserved")
        report.report(self.root)
        rows = read_csv(self.out / "fresh_labels.csv")
        self.assertEqual(len(rows), 2 * 108 * 2)
        self.assertEqual(
            [r["af_A"] for r in rows[:6]], ["Yes", "Yes", "No", "Yes", "No", "Unknown"]
        )
        self.assertEqual(
            [r["B_state"] for r in rows[:4]], ["ok", "ok", "invalid", "missing"]
        )
        self.assertEqual(rows[6]["status"], "unjudgeable")
        self.assertEqual(rows[8]["status"], "request_failed")
        self.assertEqual(rows[216]["status"], "incomplete")
        runs = json.loads((self.out / "summary.json").read_text())["fresh_runs"]
        self.assertEqual(len(runs), 8)
        self.assertEqual(runs[0]["four_calls_ok"], 4)
        self.assertEqual(runs[0]["af_unknown"], 105)
        self.assertEqual(runs[2]["statuses"]["parser_invalid"], 1)
        self.assertIsNone(runs[-1]["af_rate_known"])
        self.assertFalse(runs[0]["complete"])
        for path in self.out.iterdir():
            self.assertNotIn("DO_NOT_EXPORT", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
