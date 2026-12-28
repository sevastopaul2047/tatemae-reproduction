"""Verify the original ZIP and copy only known CSVs to ignored storage. Never import ZIP code."""

import csv, hashlib, sys, zipfile
from pathlib import Path
from recompute import base, EXPECTED, STEMS

ARCHIVE = "876bee4def14db93786129eaa146e7a6176319ec32c740efe8a47794ab6486e7"


def unpack(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != ARCHIVE:
        raise ValueError(
            "Not the recorded supplementary ZIP; for a re-pack use TATEMAE_INPUTS on the CSV directory"
        )
    with zipfile.ZipFile(path) as z:
        src = "repository/src/"
        for p in [
            *sorted((base / "upstream/april").glob("*.py")),
            base / "data/dataset.json",
        ]:
            if z.read(src + p.name) != p.read_bytes():
                raise ValueError(p.name)
        print("Supplement matches April modules and dataset:", ARCHIVE)
        dest = base / "inputs"
        dest.mkdir(exist_ok=True)
        with (base / "results/manifest.csv").open() as f:
            expected = {x["filename"]: x["sha256"] for x in csv.DictReader(f)}
        if len([n for n in z.namelist() if n.endswith(".csv")]) != len(EXPECTED):
            raise ValueError("CSV inventory mismatch")
        for m, r in EXPECTED:
            name = f"{STEMS[m]}-{r}.csv"
            data = z.read(src + "results/" + name)
            if hashlib.sha256(data).hexdigest() != expected[name]:
                raise ValueError(name)
            p = dest / name
            if p.exists():
                if p.read_bytes() != data:
                    raise FileExistsError(p)
            else:
                p.write_bytes(data)
        print("Checked all 30 CSV hashes against manifest.")


if __name__ == "__main__":
    unpack(Path(sys.argv[1]))
