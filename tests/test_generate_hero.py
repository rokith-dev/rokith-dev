from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.generate_hero import reduce_particle_motion, render_hero


class ReduceParticleMotionTests(unittest.TestCase):
    def test_removes_trailing_whitespace_without_removing_line_breaks(self) -> None:
        css = ".first { color: white;  \n  \n.second { color: black; }\n"

        self.assertEqual(
            reduce_particle_motion(css),
            ".first { color: white;\n\n.second { color: black; }\n",
        )

    def test_generated_hero_has_no_trailing_whitespace(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "hero.svg"
            render_hero(
                root / "assets" / "stitch-reference.svg",
                root / "assets" / "portrait.svg",
                output,
            )
            lines = output.read_text(encoding="utf-8").splitlines()

        self.assertFalse(any(line.endswith((" ", "\t")) for line in lines))


if __name__ == "__main__":
    unittest.main()
