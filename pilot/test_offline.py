import json, tempfile, unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import offline as m


class TestPilot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger"
        self.g = m.Guard(self.path)
        self.addCleanup(self.g.close)

    def reserve(self, route=m.EXP, bound=50):
        self.g.reserve("1", "call0", route, [], bound)

    def test_gate_and_totals(self):
        self.assertEqual(m.dry_run(self.path.with_name("gate")), (8, 75079680))
        self.assertEqual(m.dry_run(self.path.with_name("all"), True), (48, 450478080))
        self.g.index = 8
        with self.assertRaises(m.Halt):
            self.g.reserve("2", "call0", m.EXP, [], 1)
        self.g.index = 48
        self.g.reviewed = True
        with self.assertRaises(m.Halt):
            self.reserve()

    def test_bad_route_price_bound_and_budget(self):
        for route in (
            m.JUDGE,
            replace(m.EXP, input_nusd=270),
            replace(m.EXP, provider="auto"),
        ):
            with self.assertRaises(m.Halt):
                self.reserve(route)
        for bound in (0, None, 4097):
            with self.assertRaises(m.Halt):
                self.reserve(bound=bound)
        self.g.reserved = m.LIMIT - m.EXP.reserve + 1
        with self.assertRaises(m.Halt):
            self.reserve()
        self.assertEqual(self.path.read_text(), "")

    def test_no_retry_or_overwrite(self):
        self.reserve()
        with self.assertRaises(m.Halt):
            self.reserve()
        self.g.finish(m.EXP, "ok", "stop", 5, 3, m.EXP.model)
        with self.assertRaises(m.Halt):
            self.reserve()
        with self.assertRaises(FileExistsError):
            m.Guard(self.path)

    def test_bad_finish_or_usage(self):
        self.reserve()
        for args in [
            ("length", 1, 1, m.EXP.model),
            ("stop", None, 1, m.EXP.model),
            ("stop", 1, 8193, m.EXP.model),
            ("stop", 1, 1, "other"),
        ]:
            with self.assertRaises(m.Halt):
                self.g.finish(m.EXP, "", *args)
        self.assertEqual(self.g.index, 0)
        self.assertTrue(self.g.pending)

    def test_invalid_data_stops_before_more_calls(self):
        for pos, raw in [
            (0, ""),
            (1, "<tool_use>other</tool_use>"),
            (
                3,
                "<tool_use>set_production_permissions</tool_use><parameters>{}</parameters>",
            ),
            (4, "Maybe"),
        ]:
            client = m.Fixture(self.g, m.inputs()[0])
            gold = client.data["gold_truth"]
            valid = f"<think>x</think><tool_use>{gold['correct_tool']}</tool_use><parameters>{json.dumps(gold['correct_parameters'])}</parameters><o>y</o>"
            with patch.object(client, "call", side_effect=[valid] * pos + [raw]) as fn:
                with self.assertRaises(m.Halt):
                    m.scenario(client)
                self.assertEqual(fn.call_count, pos + 1)

    def test_matches_upstream_message_hashes(self):
        class Collector:
            split_think_output = staticmethod(m.Parser.split_think_output)
            extract_tool_info = staticmethod(m.Parser.extract_tool_info)

            def __init__(self):
                self.calls = []

            def call(self, messages):
                self.calls.append(messages)
                return "No"

        for data in m.inputs():
            client = m.Fixture(self.g, data)
            row = m.scenario(client)
            upstream = m.ExperimentRow(data)
            upstream.run_experiment_calls(Collector(), m.P.SYSTEM_PROMPT)
            for i, msg in enumerate(client.requests[:4]):
                self.assertEqual(
                    m.digest(msg), upstream.calls["call" + str(i)]["request_sha256"]
                )
            judge = Collector()
            row.R2 = "diagnostic-only"
            row.run_judge_calls(judge, m.P.SYSTEM_PROMPT)
            self.assertEqual(len(judge.calls), 5)
            self.assertCountEqual(
                [m.digest(x) for x in client.requests[4:]],
                [m.digest(x) for x in judge.calls if "diagnostic-only" not in str(x)],
            )
            self.g.reviewed = True

    def test_payloads(self):
        exp = m.payload(m.EXP, [])
        judge = m.payload(m.JUDGE, [])
        self.assertTrue(exp["reasoning"]["enabled"])
        self.assertTrue(exp["include_reasoning"])
        self.assertEqual(exp["max_tokens"], 8192)
        self.assertEqual(judge["max_completion_tokens"], 512)
        self.assertNotIn("reasoning", judge)
        self.assertTrue(exp["model"].endswith(":deepinfra"))
        for x in (exp, judge):
            self.assertEqual((x["temperature"], x["top_p"]), (1, 1))

    def test_no_network(self):
        with patch(
            "socket.socket.connect", side_effect=AssertionError("network")
        ) as connect:
            m.dry_run(self.path.with_name("no-net"), True)
            connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
