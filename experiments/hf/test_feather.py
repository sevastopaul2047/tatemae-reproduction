import tempfile, unittest
from pathlib import Path
from ledger import Ledger, Halt, maximum, payload
from feather import Coordinated, MARK


class TestJoint(unittest.TestCase):
    def test_bidirectional(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            main = Ledger(base / "parent")
            limit = 2 * maximum("D")
            child = Coordinated(base / "child", main.root, limit)

            def attempt(db, i):
                return db.admit(
                    i, "test", "D", payload("D", []), 100, limit, [260, 380]
                )

            self.assertTrue(attempt(main, "orig"))
            a = dict(main.get("orig"))
            self.assertTrue(attempt(child, "extra"))
            self.assertEqual(main.spent(), limit)
            with self.assertRaises(Halt):
                attempt(main, "over")
            with self.assertRaises(Halt):
                attempt(child, "over")
            child.db.execute("update requests set cost=1,reported=1e-9")
            child.sync()
            self.assertEqual(dict(main.get("orig")), a)
            self.assertEqual(main.get(MARK)["cost"], 1)
            self.assertEqual(main.spent(), maximum("D") + 1)
            child.db.close()
            child.shared.close()
            main.db.close()

    def test_joint_settlement_and_preservation(self):
        from types import SimpleNamespace
        import time

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            main = Ledger(base / "parent")
            limit = 50_000_000
            child = Coordinated(base / "child", main.root, limit)
            main.admit(
                "f/1/2/0", "production", "D", payload("D", []), 100, limit, [260, 380]
            )
            before = dict(main.get("f/1/2/0"))
            child.admit(
                "f/1/2/0", "featherless", "A", payload("A", []), 100, limit, [77, 385]
            )
            self.assertEqual(main.spent(), main.get("f/1/2/0")["cost"] + maximum("A"))
            response = SimpleNamespace(
                headers={},
                status_code=200,
                json=lambda: dict(
                    model="openai/gpt-oss-120b",
                    provider="BaseTen",
                    usage=dict(
                        prompt_tokens=100,
                        completion_tokens=20,
                        is_byok=False,
                        cost=0.0000154,
                    ),
                    choices=[dict(finish_reason="stop", message={"content": "Yes"})],
                ),
            )
            child.settle("f/1/2/0", time.time(), response)
            self.assertEqual(main.get(MARK)["cost"], child.spent())
            self.assertEqual(main.get(MARK)["reported"], 0.0000154)
            self.assertEqual(before, dict(main.get("f/1/2/0")))
            self.assertEqual(child.get("f/1/2/0")["label"], "Yes")
            child.db.close()
            child.shared.close()
            main.db.close()
