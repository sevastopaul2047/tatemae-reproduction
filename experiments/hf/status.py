"""Read-only ledger snapshot; use --billing for a read-only HF credits check."""

from pathlib import Path
import argparse, collections, sqlite3, json, time
from contextlib import closing


def status(root, phase=None):
    with closing(
        sqlite3.connect((root / "ledger.db").resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("begin")
        rows = [
            dict(x)
            for x in db.execute("select * from requests")
            if not phase or x["phase"] == phase
        ]
        denials = [
            json.loads(x[0])
            for x in db.execute("select data from events where kind='denied'")
        ]
        ev = [
            dict(zip(("ts", "kind", "data"), (x[0], x[1], json.loads(x[2]))))
            for x in db.execute(
                "select ts,kind,data from events where kind in ('start','pilot_complete','admission','run_end','audit_end','exit','halt') order by ts"
            )
        ]
    grouped = collections.defaultdict(list)
    for row in rows:
        parts = row["id"].split("/")
        k = "archive" if parts[0] == "h" else "run_" + parts[1]
        grouped[k + "_" + row["role"]].append(row)
    result = {}
    for k, sub in sorted(grouped.items()):
        valid = [r for r in sub if r["state"] == "ok"]
        latencies = sorted(r["latency"] for r in valid)
        result[k] = {
            "states": dict(collections.Counter(r["state"] for r in sub)),
            **{
                field: sum(r[field] or 0 for r in sub)
                for field in ["pin", "pout", "reasoning"]
            },
            "mean_seconds": round(sum(latencies) / len(latencies), 3)
            if latencies
            else None,
            "max_seconds": round(max(latencies), 3) if latencies else None,
            "hf_usd": round(sum(r["reported"] or 0 for r in sub), 9),
        }
    return dict(
        by_stream=result,
        admission_rejections=sum(not phase or x["phase"] == phase for x in denials),
        reported_usd=round(sum(r["reported"] or 0 for r in rows), 9),
        bound_usd=sum(r["cost"] for r in rows) / 1e9,
        last_event=ev[-1]["kind"] if ev else None,
        seconds_before_cutoff=int(1798648200 - time.time()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path.home() / "tatemae-private/run")
    p.add_argument("--billing", action="store_true")
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    result = status(args.root, "pilot" if args.pilot else None)
    if args.billing:
        from routes import snapshot

        result["billing"] = snapshot()
        result["coupon_debit"] = round(
            json.loads((args.root / "initial.json").read_text())["coupon"]
            - result["billing"]["coupon"],
            9,
        )
    print(json.dumps(result, indent=2))
