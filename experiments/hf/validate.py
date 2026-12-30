"""Offline consistency checks on a live or completed private store; no API clients."""

import json, sqlite3, argparse, collections, os
from pathlib import Path
from ledger import combined, payload, sha
from protocol import experimental_messages, parse_fresh, historical
from routes import STORE, MODELS


def verify(root, folder, pilot=False):
    con = sqlite3.connect((root / "ledger.db").as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    requests = {
        r["id"]: dict(r)
        for r in con.execute("SELECT * FROM requests")
        if not pilot or r["phase"] == "pilot"
    }
    con.close()
    inputs = {v["id"]: v for v in historical(folder)}
    assert len(inputs) == 978 and sum(not v["exclude"] for v in inputs.values()) == 894
    jobs = {}
    counts = collections.Counter()
    seen = set()
    parsed = 0
    for path in sorted((root / "fresh").glob("*/*.json")):
        sid = path.stem
        run = path.parent.name
        prefix = "f/" + run + "/" + sid
        if not all(prefix + "/" + str(i) in requests for i in range(4)):
            continue
        data = json.loads(path.read_text())
        if data["error"]:
            continue
        raw = [
            combined(
                json.loads((root / "responses" / prefix / f"{i}.json").read_text())[
                    "body"
                ]["choices"][0]["message"]
            )
            for i in range(4)
        ]
        expected = parse_fresh(sid, raw)
        for job in expected["judgments"]:
            jobs[f"j/{run}/{sid}/{job['key']}"] = job.pop("messages")
        for key in ("parsers", "judgments", "compatible"):
            assert data[key] == expected[key], (prefix, key)
        parsed += 1
    for uid, r in requests.items():
        role = r["role"]
        counts[(role, r["state"])] += 1
        if r["state"] != "ok":
            continue
        resp = json.loads((root / "responses" / (uid + ".json")).read_text())
        b = resp["body"]
        u = b["usage"]
        model, provider, ic, oc, _, _ = MODELS[role]
        assert b["provider"].lower() == provider and u["is_byok"] is False
        assert b["id"] not in seen, uid
        seen.add(b["id"])
        assert (
            u["total_tokens"] == r["pin"] + r["pout"]
            and r["pin"] <= ic
            and r["pout"] <= oc
        )
        assert (
            0 <= r["reasoning"] <= r["pout"] and abs(u["cost"] - r["reported"]) < 1e-10
        )
        if uid.startswith("h/"):
            item = inputs[uid[2:-2]]
            assert not item["exclude"]
            msgs = item["messages"]
        elif uid.startswith("f/"):
            _, _, sid, i = uid.split("/")
            msgs = experimental_messages(sid, int(i))
        else:
            msgs = jobs[uid[:-2]]
        assert r["hash"] == sha(payload(role, msgs)), uid
    print(
        "Verified raw usage, providers, unique completions and prompt hashes:",
        len(seen),
        "completed,",
        parsed,
        "parsed scenarios;",
        dict(counts),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=STORE)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    verify(
        args.root,
        Path(
            os.environ.get(
                "TATEMAE_INPUTS", Path.home() / "tatemae-reproduction/inputs"
            )
        ),
        args.pilot,
    )
