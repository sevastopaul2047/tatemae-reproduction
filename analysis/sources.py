"""Optional public metadata checks only. Save untrusted downloads under ignored scratch/."""

import urllib.request as u, concurrent.futures as c, json, pathlib

hf = "https://huggingface.co/"
org = "Neurips-2026-MLIntern-Repro/"
base = hf + "api/datasets/ML0037/tatemae-af"
papers = org + "papers"
sources = {
    "hf-author": base,
    "hf-commits": base + "/commits/main",
    "hf-refs": base + "/refs",
    "hf-discussions": base + "/discussions",
    "hf-tatemae": hf + "api/datasets?search=tatemae",
    "hf-spaces": hf + "api/spaces?search=tatemae",
    "hf-papers": hf + "api/datasets/" + papers,
    "hf-paper-row": f"https://datasets-server.huggingface.co/filter?dataset={papers}&config=default&split=train&where=%22arxiv_id%22%3D%272604.26511%27&length=1",
    "form": hf + "spaces/" + org + "neurips26-submission-form/raw/main/README.md",
    "papers-readme": hf + "datasets/" + papers + "/raw/main/README.md",
    "arxiv-src": "https://arxiv.org/src/2604.26511v1",
    "openreview": "https://api2.openreview.net/notes/search?term=Tatemae&limit=10",
    "zenodo": "https://zenodo.org/api/records?q=tatemae",
    "hf-profile": hf + "api/datasets?author=ML0037",
    "gh-author": "https://api.github.com/users/MatteoLeonesi/repos?per_page=100",
}


def get(k):
    try:
        with u.urlopen(sources[k], timeout=22) as r:
            b = r.read()
            target = pathlib.Path(__file__).resolve().parents[1] / "scratch"
            target.mkdir(exist_ok=True)
            (target / k).write_bytes(b)
            print(k, len(b))
    except Exception as e:
        print(k, e)


if __name__ == "__main__":
    list(c.ThreadPoolExecutor(8).map(get, sources))
