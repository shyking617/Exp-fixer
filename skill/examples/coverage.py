"""Synthetic illustration. Run from the skill root with Python 3.10+."""

from pathlib import Path
import sys
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from design import assess

data = [
    ("I", "signal", True, 8),
    ("I", "ref", True, 4),
    ("II", "signal", True, 9),
    ("II", "ref", True, 0),
    ("III", "signal", False, 3),
]
if __name__ == "__main__":
    print(
        assess(
            ["I", "II", "III", "IV"],
            data,
            {"signal": 1, "ref": 1},
            lambda k, x: mean(x["signal"]) / mean(x["ref"]),
        )
    )
