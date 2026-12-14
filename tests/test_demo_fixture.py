"""CI target: the synthetic demo fixture end to end.

Generates the demo station, fits both models, exports, lifts, runs the signature CQs on Oxigraph and checks
SPARQL = pandas = demo/expected_answers.json. About 10 s on CPU.
"""
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")


class DemoFixture(unittest.TestCase):
    def test_end_to_end(self):
        import run_demo
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = run_demo.main([])
        self.assertEqual(status, 0, out.getvalue()[-4000:])


if __name__ == "__main__":
    unittest.main()
