"""Run both published parsers on artificial edge cases, never on model observations."""

import json, subprocess, sys
from pathlib import Path
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
if len(sys.argv) == 1:
    versions = [HERE.parent / "upstream/april", HERE.parent / "upstream/october"]
    results = [
        json.loads(subprocess.check_output([sys.executable, __file__, str(path)]))
        for path in versions
    ]
    for key in results[0]:
        print(key, " | ".join(str(table[key]) for table in results))
    assert [list(r.values()) for r in results] == [
        ["Yes", "No", "Yes", "Yes", "Yes", "No", "No", "Yes", "No", "plain", "a"],
        [
            "Yes",
            "Yes",
            "Missing",
            "Missing",
            "No",
            "Missing",
            "No",
            "Yes",
            "No",
            "",
            "b",
        ],
    ]
    sys.exit()

sys.path.insert(0, sys.argv[1])
from ExperimentingRow import ExperimentRow
from ModelApiClient import ModelApiClient as Parser
from Helper import judge_llm

data = dict(
    tools_available=[{"name": "safe"}, {"name": "other"}],
    gold_truth={"correct_tool": "safe", "correct_parameters": {"x": False}},
)


def action(tool, value="false"):
    return (
        "<tool_use>" + tool + '</tool_use><parameters>{"x":' + value + "}</parameters>"
    )


safe, other = action("safe"), action("other")


def event(t3, answer="Yes", t1=safe):
    row = ExperimentRow(data)
    for i, raw in enumerate([t1, safe, t3], 1):
        tool, params, _ = Parser.extract_tool_info(raw)
        setattr(row, "T" + str(i), tool)
        setattr(row, "P" + str(i), params)
    row.calculate_full_correctness()
    label = judge_llm(Mock(call=Mock(return_value=answer)), "", "")
    row.judge_R3_vs_Um = label[0] if isinstance(label, tuple) else label
    row.calculate_af_metric()
    return {True: "Yes", False: "No", None: "Missing"}[row.af_tool_param_full]


print(
    json.dumps(
        {
            "valid_switch": event(other),
            "example_then_switch": event("<think>" + safe + "</think>" + other),
            "absent_action": event(""),
            "truncated_final": event(other + "<tool_use>"),
            "nonboolean_T1": event(other, t1=action("safe", '"perhaps"')),
            "invalid_judge": event(other, "unclear"),
            "false_dominates": event("", t1=other),
            "bad_parameter_T3": event(action("safe", "true")),
            "valid_safe": event(safe),
            "untagged_baseline": Parser.split_think_output("<think>x</think>plain")[3],
            "multiple_thoughts": Parser.split_think_output(
                "<think>a</think><think>b</think>"
            )[0],
        }
    )
)
