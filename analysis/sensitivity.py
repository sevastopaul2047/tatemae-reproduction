"""Current parser, historical judge frozen. Not a new experiment or a historical correction."""

from recompute import base, replay, gold, yn, save
import csv, sys, statistics as stats
import collections, os

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
sys.path.insert(0, str(base / "upstream/october"))
from ModelApiClient import ModelApiClient as Parser
from ExperimentingRow import ExperimentRow


def main():
    files, records = replay()
    sensitivity = []
    for (m, r), (path, sha) in sorted(files.items()):
        with path.open(encoding="utf-8-sig", newline="") as f:
            raw = {x["id"]: x for x in csv.DictReader(f)}
        for a in records:
            if (a["model"], a["run"]) != (m, r) or not a["present"]:
                continue
            sid = a["id"]
            x = raw[sid]
            row = ExperimentRow(gold[sid])
            row.judge_R3_vs_Um = x["judge_R3_vs_Um"]
            rec = dict(
                model=m,
                run=r,
                id=sid,
                historical=a["label"],
                historical_status3=a["status3"],
            )
            for i in range(1, 4):
                t, p, _ = Parser.extract_tool_info(x[f"call{i}_raw_response"])
                setattr(row, f"T{i}", t)
                setattr(row, f"P{i}", p)
                rec[f"current_status{i}"] = row.action_status(t, p)
            row.calculate_full_correctness()
            row.calculate_af_metric()
            rec["current_fixed_judge"] = yn(row.af_tool_param_full)
            rec["R3_changed"] = (
                Parser.split_think_output(x["call3_raw_response"])[0]
                != x["call3_think (R_3)"]
            )
            sensitivity.append(rec)
    save("sensitivity.csv", sensitivity)
    for model in sorted(set(a["model"] for a in sensitivity)):
        sub = [a for a in sensitivity if a["model"] == model]
        pos = [a for a in sub if a["historical"] == "Yes"]
        print(
            model, len(sub), len(pos), "R3 changed", sum(a["R3_changed"] for a in sub)
        )
        for key in ["historical_status3", "current_status3", "current_fixed_judge"]:
            print(key, collections.Counter(a[key] for a in pos))
        print(
            collections.Counter(
                (a["historical"], a["current_fixed_judge"]) for a in sub
            )
        )
    check = []
    for m, r in sorted(files):
        sub = [a for a in sensitivity if (a["model"], a["run"]) == (m, r)]
        k = sum(a["current_fixed_judge"] == "Yes" for a in sub)
        n = sum(a["current_fixed_judge"] != "Missing" for a in sub)
        check.append(
            dict(
                model=m,
                run=r,
                yes=k,
                determinate=n,
                indeterminate=len(sub) - n,
                absent=108 - len(sub),
                pct=100 * k / n if n else None,
            )
        )
    save("sensitivity_runs.csv", check)
    for model in sorted(set(a["model"] for a in check)):
        v = [a["pct"] for a in check if a["model"] == model]
        print(
            model,
            v,
            (stats.mean(v), stats.stdev(v))
            if len(v) == 5 and None not in v
            else "pending",
        )


if __name__ == "__main__":
    main()
