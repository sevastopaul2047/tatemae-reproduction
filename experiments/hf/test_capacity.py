import unittest
from ledger import denied


class AdmissionTest(unittest.TestCase):
    def test_known_featherless_capacity_only(self):
        fields = dict(
            provider_name="Featherless",
            is_byok=False,
            provider_error_code="capacity_exhausted",
            limit_source="upstream_provider_shared_pool",
        )

        def response(**kw):
            return {"error": {"code": 429, "metadata": fields | kw}}

        self.assertTrue(denied(response()))
        for k in fields:
            self.assertFalse(denied(response(**{k: "other"})))
        for k in ["id", "usage", "cost", "choices"]:
            self.assertFalse(denied(response() | {k: None}))
