import json
from dataclasses import asdict

from ..model import Report


def to_json(report: Report) -> str:
    """Byte-stable: sorted keys, no timestamps."""
    return json.dumps(asdict(report), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
