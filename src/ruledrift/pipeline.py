import hashlib
from pathlib import Path

from . import __version__, adapters, detect, risk
from .config import Config
from .model import Fragment, Report
from .parsing import EXTENSIONS, parse
from .source import discover


def run(root: Path, config: Config) -> Report:
    digest = hashlib.sha256()
    fragments: list[Fragment] = []
    skipped: list[str] = []
    for path in discover(root, config.exclude):
        rel = path.name if root.is_file() else path.relative_to(root).as_posix()
        source = path.read_bytes()
        digest.update(rel.encode() + b"\0" + hashlib.sha256(source).digest())
        language = EXTENSIONS[path.suffix]
        tree = parse(language, source)
        if tree.root_node.has_error:
            skipped.append(rel)
        fragments += adapters.extract(language, rel, tree, source)
    findings = detect.detect(fragments)
    return Report(
        tool_version=__version__,
        config_hash=config.digest(),
        input_hash=digest.hexdigest(),
        risk=risk.overall(findings),
        findings=findings,
        skipped=skipped,
    )
