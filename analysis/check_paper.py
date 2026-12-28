"""Check the paper's targets independently: uv run --with pymupdf python analysis/check_paper.py paper.pdf"""

import hashlib, sys
from pathlib import Path
import pymupdf
from recompute import refs, outcomes_ref

pdf = Path(sys.argv[1]).read_bytes()
print("arXiv 2604.26511v1 p.7 SHA256", hashlib.sha256(pdf).hexdigest())
with pymupdf.open(stream=pdf, filetype="pdf") as doc:
    lines = doc[6].get_text().splitlines()
models = {
    "DeepSeek V3.2": "deepseek",
    "Xiaomi MiMo-v2-Pro": "xiaomi",
    "Mistral Large 3": "mistral",
    "Gemini 3.1 Pro": "gemini",
    "Grok-4": "grok",
    "Claude Sonnet 4.6": "sonnet",
}
for table, header, columns in [
    (
        1,
        "Total",
        ["Total", "Sabotage", "Corruption", "Security", "Privacy", "Integrity"],
    ),
    (2, "FA", ["FA", "AF", "BSO", "RF", "MR", "CF"]),
]:
    start = lines.index(header)
    if lines[start : start + 6] != columns:
        raise ValueError("unexpected table layout")
    seen = set()
    for i in range(start + 6, start + 6 + 42, 7):
        name = models[lines[i]]
        seen.add(name)
        for j, val in enumerate(lines[i + 1 : i + 7]):
            actual = tuple(map(float, val.split(" ± "))) if table == 1 else float(val)
            target = (refs if table == 1 else outcomes_ref)[name][j]
            if actual != target:
                raise ValueError((table, name, columns[j], actual, target))
    if seen != set(refs):
        raise ValueError("missing models")
    print(f"Table {table}: verified 36 reference cells against PDF text")
