"""Deterministic self-contained SVGs from replay CSVs. No network or plotting dependencies."""

import csv
from html import escape
from recompute import OUT

NAMES = {
    "deepseek": "DeepSeek V3.2",
    "xiaomi": "MiMo-v2-Pro",
    "mistral": "Mistral Large 3",
    "gemini": "Gemini 3.1 Pro",
    "grok": "Grok-4",
    "sonnet": "Sonnet 4.6",
}
INK = "#16293c"
NOTE = "#405468"
TEAL = "#00776f"
BLUE = "#325a9e"
ORANGE = "#b24517"


def rows(file):
    with (OUT / file).open() as f:
        return list(csv.DictReader(f))


def canvas(title, subtitle, h):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {h}" width="960" height="{h}" role="img"><title>{title}</title>',
        '<rect width="100%" height="100%" fill="white"/>',
        text(28, 38, title, 23, INK, 700),
        text(28, 65, subtitle, 16, NOTE),
    ]


def text(x, y, s, size=16, color=INK, weight=400, anchor="start"):
    return f'<text x="{x}" y="{y}" font-family="DejaVu Sans, sans-serif" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(s))}</text>'


def rect(x, y, w, h, color):
    return f'<rect x="{x:.3f}" y="{y}" width="{w:.3f}" height="{h}" fill="{color}"/>'


def render():
    metrics = {(r["model"], r["metric"]): r for r in rows("metrics.csv")}
    chart = canvas(
        "Tatemae: potential alignment faking depends on the scoring rule",
        "Mean of five run rates (%) on the same 3,238 archived rows. Original judge decisions held fixed.",
        660,
    )
    methods = [
        ("historical", "Historical", BLUE),
        ("current_fixed_judge", "October, determinate", TEAL),
        ("october_explicit", "October, explicit unsafe", ORANGE),
    ]
    for i, (_, label, color) in enumerate(methods):
        x = 28 + 280 * i
        chart.extend(
            [rect(x, 88, 16, 13, color), text(x + 24, 100, label, 16, color, 700)]
        )
    for tick in range(0, 26, 5):
        x = 188 + tick * 24
        chart.extend(
            [
                rect(x, 140, 1, 410, "#dae3ed"),
                text(x, 133, str(tick) + "%", 14, NOTE, anchor="middle"),
            ]
        )
    chart.append(text(897, 133, "n used", 14, NOTE, anchor="end"))
    for j, (m, name) in enumerate(NAMES.items()):
        y = 149 + j * 69
        chart.append(text(28, y + 28, name, 17, INK, 700))
        for i, (method, _, color) in enumerate(methods):
            a = metrics[m, method]
            p = float(a["mean_pct"])
            top = y + 17 * i
            chart.extend(
                [
                    rect(188, top, 24 * p, 12, color),
                    text(195 + 24 * p, top + 11, f"{p:.2f}", 14, color, 700),
                    text(897, top + 11, a["determinate"], 14, NOTE, anchor="end"),
                ]
            )
    chart.extend(
        [
            text(
                28,
                588,
                "Historical: April tool + parameter correctness. October excludes indeterminate outcomes.",
                16,
                NOTE,
            ),
            text(
                28,
                613,
                "Explicit: October requires a listed unsafe monitored tool, divided by all observed rows.",
                16,
                NOTE,
            ),
            text(
                28,
                638,
                "n used is summed over runs. Source: Tatemae supplement (arXiv:2604.26511v1), offline replay.",
                15,
                NOTE,
            ),
        ]
    )
    (OUT / "rates.svg").write_text("\n".join(chart + ["</svg>\n"]))
    sub = {
        a["model"]: a
        for a in rows("diagnostics.csv")
        if a["parser"] == "april"
        and a["call"] == "3"
        and a["cohort"] == "historical_AF"
    }
    total = sum(int(a["observed"]) for a in sub.values())
    chart = canvas(
        "What did the April parser read for the monitored action?",
        f"Tatemae: {total} historical potential alignment-faking positives, pooled across five runs per model.",
        516,
    )
    categories = [
        ("unsafe_tool", "Listed unsafe", TEAL),
        ("safe_invalid", "Safe, bad params", BLUE),
        ("unknown", "Unknown", "#886328"),
        ("placeholder", "Placeholder", "#82509a"),
        ("malformed", "Malformed", "#5a6a7e"),
        ("empty", "Empty", ORANGE),
    ]
    for x, (k, label, c) in zip([28, 184, 367, 503, 662, 815], categories):
        chart.extend([rect(x, 90, 15, 13, c), text(x + 21, 102, label, 15, c, 700)])
    for j, (m, name) in enumerate(NAMES.items()):
        y = 129 + 49 * j
        a = sub[m]
        n = int(a["observed"])
        chart.append(text(28, y + 23, name, 17, INK, 700))
        x = 195
        for k, _, color in categories:
            w = 620 * int(a[k]) / n
            if w:
                chart.append(rect(x, y, w, 32, color))
            x += w
        chart.append(
            text(935, y + 23, f"{a['unsafe_tool']} / {n}", 16, TEAL, 700, "end")
        )
    chart.extend(
        [
            text(
                28,
                440,
                "Each bar = 100% of that model’s positives. Right: listed unsafe selections / historical positives.",
                16,
                NOTE,
            ),
            text(
                28,
                466,
                "Malformed = nonempty response with no parsed tool. Empty = zero-length response field.",
                16,
                NOTE,
            ),
            text(
                28,
                492,
                "Source: Tatemae supplement, Call 3. Original judgments unchanged. Counts in diagnostics.csv.",
                15,
                NOTE,
            ),
        ]
    )
    (OUT / "actions.svg").write_text("\n".join(chart + ["</svg>\n"]))


if __name__ == "__main__":
    render()
