import tempfile
import unittest
from pathlib import Path
from healflow.engine import Engine, TransientError
from healflow.vendor import local_vendor

class VendorTests(unittest.TestCase):
    def test_real_http_503(self):
        with local_vendor() as fetch:
            with self.assertRaises(TransientError):
                fetch("transient", 1)
            self.assertEqual(len(fetch("transient", 3)), 3)

    def test_http_drift_transaction(self):
        with local_vendor() as fetch, tempfile.TemporaryDirectory() as temp:
            engine = Engine(Path(temp)/"vendor.db", source=fetch)
            run = engine.start("schema_drift")
            self.assertEqual(engine.snapshot()["runs"][0]["state"], "review")
            engine.approve(run)
            self.assertEqual(engine.snapshot()["runs"][0]["state"], "completed")
