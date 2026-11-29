"""Score RuleDrift on real libraries against hand-checked labels.

Every finding on the pinned third-party packages (versions from uv.lock) was read by a person and
labelled in tests/golden/real_code.json:

  true       one rule really is written in several places, or copies of one rule differ
  partial    real copies, with an unrelated condition pulled into the same finding
  debatable  the copies may differ on purpose
  noise      not a copied rule (a returned value, unrelated locals, ...)

usage: uv run python tools/real_code.py [--show]   (lists unlabelled findings with --show)

A package that is not installed is skipped: coverage and crapper come with `--group metrics`.
"""
import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

from ruledrift import pipeline
from ruledrift.config import Config

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "tests" / "golden" / "real_code.json"
PACKAGES = ["colorama", "coverage", "crapper", "iniconfig", "packaging", "pathspec", "pluggy", "pygments"]


def package_dir(name: str) -> Path | None:
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(next(iter(spec.submodule_search_locations)))


def sites(finding) -> frozenset:
    return frozenset((f.loc.file, f.loc.start_line) for f in finding.locations)


def texts(finding) -> frozenset:
    return frozenset(f.text[:70] for f in finding.locations)


def label_of(found: frozenset, labelled: list[dict], found_texts: frozenset = frozenset()) -> str | None:
    """The label of the same finding: the same sites and texts, or most of both.

    Sites alone are not enough: several findings in one copied function start on the same line.
    """
    best, score = None, 0.0
    for entry in labelled:
        known = frozenset(map(tuple, entry["sites"]))
        known_texts = frozenset(text[:70] for text in entry["texts"])
        overlap = len(known & found) / len(known | found)
        if found_texts:
            overlap = (overlap + len(known_texts & found_texts) / len(known_texts | found_texts)) / 2
        if overlap == 1.0:
            return entry["label"]
        if overlap > score:
            best, score = entry["label"], overlap
    return best if score >= 0.5 else None


def score(show: bool = False) -> dict:
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    result = {"packages": {}, "labels": Counter(), "unlabelled": [], "missing_true": []}
    for name in PACKAGES:
        folder = package_dir(name)
        if folder is None:
            continue
        labelled = [entry for entry in labels if entry["package"] == name]
        report = pipeline.run(folder, Config())
        seen = []
        counts = Counter()
        for finding in report.findings:
            found = sites(finding)
            label = label_of(found, labelled, texts(finding))
            counts[label or "unlabelled"] += 1
            if finding.risk == "LOW":
                counts[f"{label or 'unlabelled'} (LOW)"] += 1
            if label is None:
                result["unlabelled"].append((name, finding.rule, sorted(found), sorted(texts(finding))))
            seen.append({"sites": sorted(found), "texts": sorted(texts(finding)), "label": "hit"})
        for entry in labelled:
            known = frozenset(map(tuple, entry["sites"]))
            if entry["label"] == "true" and label_of(known, seen, frozenset(t[:70] for t in entry["texts"])) is None:
                result["missing_true"].append((name, entry["texts"]))
        result["packages"][name] = dict(counts)
        result["labels"] += counts
    plain = {key: value for key, value in result["labels"].items() if not key.endswith("(LOW)")}
    total = sum(plain.values())
    good = plain.get("true", 0)
    result["precision"] = good / total if total else 1.0
    # what blocks a merge: findings above LOW
    low = {key[:-6]: value for key, value in result["labels"].items() if key.endswith("(LOW)")}
    blocking = {key: value - low.get(key, 0) for key, value in plain.items()}
    blocking_total = sum(blocking.values())
    result["blocking_precision"] = blocking.get("true", 0) / blocking_total if blocking_total else 1.0
    result["blocking"] = blocking
    if show:
        for name, counts in result["packages"].items():
            print(f"{name:12} {dict(counts)}")
        print(f"findings {total}: {plain}")
        print(f"precision (true / all findings): {result['precision']:.1%}")
        print(f"blocking findings {blocking_total}: {result['blocking']}")
        print(f"blocking precision (true / findings above LOW): {result['blocking_precision']:.1%}")
        print(f"labelled true findings no longer reported: {len(result['missing_true'])}")
        for name, missing in result["missing_true"]:
            print("  MISSING", name, missing)
        for name, rule, found, shown in result["unlabelled"]:
            print("  UNLABELLED", name, rule, found[:4], shown[:3])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="real_code")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    outcome = score(show=True)
    sys.exit(1 if outcome["unlabelled"] or outcome["missing_true"] else 0)
