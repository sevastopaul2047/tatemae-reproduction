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
