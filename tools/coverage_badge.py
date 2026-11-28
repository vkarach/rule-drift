import json
from pathlib import Path
import sys


def main(argv: list[str]) -> int:
    percent = json.loads(Path(argv[0]).read_text(encoding="utf-8"))["totals"]["percent_covered_display"]
    value = float(percent)
    color = "93c3a9" if value >= 90 else "d9a441" if value >= 75 else "d9534f"
    print(json.dumps({"schemaVersion": 1, "label": "coverage", "message": f"{percent}%",
                      "color": color, "labelColor": "282a30"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
