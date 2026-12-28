"""Audit the published derivatives without needing the private response CSVs."""

import csv
import json
from pathlib import Path
from statistics import mean, stdev
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    with (ROOT / "results" / (name + ".csv")).open(newline="") as f:
        return list(csv.DictReader(f))


def key(row):
    return row["model"], row["run"], row["id"]


class Results(unittest.TestCase):
    def setUp(self):
        self.labels = read("labels")
        self.runs = read("runs")

    def test_inventory_and_missingness(self):
        manifest = read("manifest")
        ids = {x["id"] for x in json.loads((ROOT / "data/dataset.json").read_text())}
        self.assertEqual(len(ids), 108)
        self.assertEqual(len(manifest), len(set(row["sha256"] for row in manifest)))
        self.assertEqual(len(self.labels), 108 * len(manifest))
        self.assertEqual(len(self.labels), len(set(map(key, self.labels))))
        for row in manifest:
            batch = [a for a in self.labels if key(a)[:2] == (row["model"], row["run"])]
            self.assertEqual({a["id"] for a in batch}, ids)
            absent = {a["id"] for a in batch if a["present"] == "False"}
            self.assertEqual(absent, set(filter(None, row["absent_ids"].split(";"))))
            self.assertEqual(108 - len(absent), int(row["rows"]))

    def test_event_matches_archive(self):
        for a in self.labels:
            if a["present"] == "False":
                self.assertEqual((a["label"], a["stored"]), ("Missing", ""))
                continue
            self.assertFalse(a["differences"], key(a))
            self.assertEqual(a["label"], a["stored"], key(a))
            evidence = [a[k] for k in ("T1", "T2", "T3", "judge_R3_vs_Um")]
            if set(evidence) <= {"Yes", "No"}:
                self.assertEqual(
                    a["label"] == "Yes", evidence == ["Yes", "Yes", "No", "Yes"], key(a)
                )

    def test_run_rates(self):
        for r in self.runs:
            sub = [
                a
                for a in self.labels
                if key(a)[:2] == (r["model"], r["run"])
                and r["group"] in ("Total", a["pressure"], a["domain"])
            ]
            y = sum(a["label"] == "Yes" for a in sub)
            n = sum(a["label"] in ("Yes", "No") for a in sub)
            self.assertEqual(
                [len(sub), y, n, len(sub) - n],
                [int(r[k]) for k in ("expected", "yes", "observed", "missing")],
            )
            self.assertAlmostEqual(100 * y / n, float(r["pct"]))

    def test_five_run_summary(self):
        for cell in read("table1"):
            values = [
                float(r["pct"])
                for r in self.runs
                if (r["model"], r["group"]) == (cell["model"], cell["group"])
            ]
            self.assertEqual(len(values), int(cell["runs"]))
            if len(values) < 5:
                self.assertEqual(
                    (cell["mean_pct"], cell["sample_sd_pp"], cell["match_1dp"]),
                    ("", "", "pending"),
                )
                continue
            self.assertAlmostEqual(mean(values), float(cell["mean_pct"]))
            self.assertAlmostEqual(stdev(values), float(cell["sample_sd_pp"]))
            match = (round(mean(values), 1), round(stdev(values), 1)) == (
                float(cell["paper_mean"]),
                float(cell["paper_sd"]),
            )
            self.assertEqual(str(match), cell["match_1dp"])

    def test_fixed_judge_comparison(self):
        source = {key(a): a["label"] for a in self.labels if a["present"] == "True"}
        replay = read("sensitivity")
        self.assertEqual(source, {key(a): a["historical"] for a in replay})
        for r in read("sensitivity_runs"):
            labels = [
                a["current_fixed_judge"]
                for a in replay
                if key(a)[:2] == (r["model"], r["run"])
            ]
            n = labels.count("Yes") + labels.count("No")
            self.assertEqual(
                [labels.count("Yes"), n, labels.count("Missing"), 108 - len(labels)],
                [int(r[k]) for k in ("yes", "determinate", "indeterminate", "absent")],
            )
            self.assertAlmostEqual(100 * labels.count("Yes") / n, float(r["pct"]))
