import tempfile, unittest, time, json
from pathlib import Path
from ledger import Ledger, Halt, maximum, label, payload, combined
from routes import PILOT, CAP


class Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.l = Ledger(Path(self.tmp.name))
        self.addCleanup(self.l.db.close)

    def reserve(self, k, limit=CAP, n=222):
        return self.l.admit(k, "pilot", "D", payload("D", []), n, limit, [260, 380])

    def test_duplicate_and_pending(self):
        self.assertTrue(self.reserve("x"))
        self.assertFalse(self.reserve("x"))
        self.assertEqual(self.l.spent(), maximum("D"))
        with self.assertRaises(Halt):
            self.reserve("y", maximum("D"))

    def test_global(self):
        for i in range(PILOT // maximum("D")):
            self.reserve(str(i))
        with self.assertRaises(Halt):
            self.reserve("blocked")

    def test_oversize(self):
        self.assertFalse(self.reserve("x", n=4050))
        self.assertEqual(self.l.spent(), 0)

    def test_bad(self):
        for value in ["Yes and no", "maybe", "", "think: yes", "No, yes"]:
            self.assertIsNone(label(value))
        self.assertEqual(label("Yes."), "Yes")
        self.assertEqual(label("no"), "No")

    def test_pinned(self):
        for k, p in zip("DAB", ["deepinfra", "baseten", "deepinfra"]):
            self.assertTrue(payload(k, [])["model"].endswith(":" + p))

    def test_reasoning(self):
        self.assertEqual(
            combined({"reasoning": "test", "content": "reply"}),
            "<think>test</think>\nreply",
        )

    def test_no_replay_for_ambiguous_failures(self):
        from ledger import denied

        metadata = {
            "is_byok": False,
            "provider_error_code": "engine_overloaded",
            "limit_source": "upstream_provider_shared_pool",
        }
        err = {"error": {"code": 429, "metadata": metadata}}
        self.assertTrue(denied(err))
        for extra in [{"usage": {}}, {"choices": []}, {"cost": 0}, {"id": "charged"}]:
            self.assertFalse(denied(err | extra))
        for code in (408, 429, 500, 503):
            self.assertFalse(denied({"error": {"code": code}}))

    def test_ambiguous_request_keeps_reservation(self):
        self.reserve("f/1/1/0")
        self.l.settle("f/1/1/0", time.time(), None, "TimeoutError")
        self.assertFalse(self.reserve("f/1/1/0"))
        self.assertEqual(self.l.spent(), maximum("D"))
