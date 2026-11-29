"""Generate a labelled corpus of small projects and score RuleDrift on it.

Each project is built from one of 20 business rules (dispatch, refund, loan, ...):

  clean  correct code that must not be blocked (a LOW finding is counted apart): a shared helper
         called from every channel, distinct rules, branches of one function, string cases,
         one-term checks, distinct actions, words one letter apart ("pending" / "sending")
  copy   one rule written in 2-4 files in different forms (guards, elif, raise, De Morgan,
         comprehension, ternary, bool(), dict field, method, lambda; JS arrow, guards, if/else,
         ternary, Boolean(), throw): must be BLOCKED with RD001 covering every copy
  drift  the same copies with one changed: a missing or negated term, a moved threshold or a typo
         in a string: must be BLOCKED with RD002

usage: uv run python tools/corpus.py [--seed N] [--keep DIR]   (exit 0 = every project as expected)
"""
import argparse
import contextlib
import io
import json
import random
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from ruledrift.cli import main

DEFAULT_SEED = 20261129
rng = random.Random(DEFAULT_SEED)


# ---------------------------------------------------------------- rule model
@dataclass(frozen=True)
class Term:
    kind: str          # flag | noflag | cmp | eq
    field: str
    op: str = ""
    value: object = None

    def py(self, v):
        return {"flag": f"{v}.{self.field}", "noflag": f"not {v}.{self.field}",
                "cmp": f"{v}.{self.field} {self.op} {self.value}", "eq": f'{v}.{self.field} == "{self.value}"'}[self.kind]

    def js(self, v):
        f = camel(self.field)
        return {"flag": f"{v}.{f}", "noflag": f"!{v}.{f}",
                "cmp": f"{v}.{f} {self.op} {self.value}", "eq": f'{v}.{f} === "{self.value}"'}[self.kind]

    def neg_py(self, v):  # the reject test of a guard
        inv = {">=": "<", ">": "<=", "<=": ">", "<": ">="}
        return {"flag": f"not {v}.{self.field}", "noflag": f"{v}.{self.field}",
                "cmp": f"{v}.{self.field} {inv.get(self.op, self.op)} {self.value}",
                "eq": f'{v}.{self.field} != "{self.value}"'}[self.kind]

    def neg_js(self, v):
        inv = {">=": "<", ">": "<=", "<=": ">", "<": ">="}
        f = camel(self.field)
        return {"flag": f"!{v}.{f}", "noflag": f"{v}.{f}", "cmp": f"{v}.{f} {inv.get(self.op, self.op)} {self.value}",
                "eq": f'{v}.{f} !== "{self.value}"'}[self.kind]


def camel(name):
    head, *rest = name.split("_")
    return head + "".join(p.title() for p in rest)


DOMAINS = {
    "dispatch": ("order", [Term("flag", "ready"), Term("noflag", "hold"), Term("flag", "label_printed"), Term("eq", "status", value="packed")]),
    "refund": ("order", [Term("flag", "paid"), Term("noflag", "shipped"), Term("cmp", "days_since_purchase", "<=", 30), Term("noflag", "disputed")]),
    "loan": ("applicant", [Term("cmp", "age", ">=", 18), Term("cmp", "income", ">", 2500), Term("noflag", "blacklisted"), Term("cmp", "credit_score", ">=", 650)]),
    "roaming": ("account", [Term("flag", "active"), Term("noflag", "fraud_flag"), Term("cmp", "tenure_days", ">=", 30), Term("flag", "kyc_verified")]),
    "login": ("user", [Term("flag", "active"), Term("noflag", "banned"), Term("flag", "email_verified"), Term("cmp", "failed_attempts", "<", 5)]),
    "checkout": ("cart", [Term("cmp", "total", ">", 0), Term("noflag", "locked"), Term("flag", "in_stock"), Term("flag", "address_set")]),
    "subscription": ("sub", [Term("flag", "card_valid"), Term("noflag", "trial"), Term("flag", "renewing"), Term("eq", "plan", value="premium")]),
    "publish": ("post", [Term("flag", "approved"), Term("noflag", "draft"), Term("noflag", "flagged"), Term("cmp", "word_count", ">=", 300)]),
    "booking": ("room", [Term("flag", "available"), Term("noflag", "maintenance"), Term("cmp", "capacity", ">=", 2), Term("flag", "cleaned")]),
    "payout": ("seller", [Term("flag", "verified"), Term("cmp", "balance", ">=", 100), Term("noflag", "frozen"), Term("eq", "country", value="slovakia")]),
    "shipping": ("parcel", [Term("cmp", "weight", "<=", 30), Term("noflag", "hazardous"), Term("flag", "insured"), Term("flag", "customs_cleared")]),
    "vaccine": ("patient", [Term("cmp", "age", ">=", 12), Term("noflag", "allergic"), Term("flag", "consent_signed"), Term("noflag", "pregnant")]),
    "alarm": ("sensor", [Term("flag", "armed"), Term("cmp", "temperature", ">", 70), Term("noflag", "muted"), Term("flag", "online")]),
    "grading": ("student", [Term("cmp", "score", ">=", 60), Term("flag", "submitted"), Term("noflag", "plagiarism"), Term("cmp", "absences", "<", 10)]),
    "warranty": ("claim", [Term("cmp", "months", "<=", 24), Term("flag", "receipt"), Term("noflag", "water_damage"), Term("eq", "region", value="europe")]),
    "rental": ("driver", [Term("cmp", "age", ">=", 21), Term("flag", "license_valid"), Term("noflag", "suspended"), Term("cmp", "points", "<", 8)]),
    "pricing": ("customer", [Term("flag", "member"), Term("cmp", "orders_count", ">=", 5), Term("noflag", "churned"), Term("eq", "tier", value="platinum")]),
    "deploy": ("build", [Term("flag", "tests_passed"), Term("noflag", "frozen_window"), Term("flag", "approved"), Term("eq", "branch", value="release")]),
    "transfer": ("payment", [Term("cmp", "amount", ">", 0), Term("cmp", "amount", "<=", 10000), Term("noflag", "sanctioned"), Term("flag", "two_factor")]),
    "admission": ("visitor", [Term("flag", "ticket"), Term("cmp", "age", ">=", 16), Term("noflag", "banned"), Term("flag", "bag_checked")]),
}
VARS = ["o", "x", "item", "obj", "rec", "entity", "it", "v"]


# ------------------------------------------------------------ copy renderers
def var(domain):
    return rng.choice([DOMAINS[domain][0], *VARS])


def py_return(name, terms, v):
    body = " and ".join(t.py(v) for t in terms)
    return f"def {name}({v}):\n    return {body}\n"


def py_reordered(name, terms, v):
    return py_return(name, rng.sample(terms, len(terms)), v)


def py_demorgan(name, terms, v):
    return f"def {name}({v}):\n    return not ({' or '.join(t.neg_py(v) for t in terms)})\n"


def py_guards(name, terms, v):
    lines = [f"def {name}({v}):"]
    for t in terms:
        lines += [f"    if {t.neg_py(v)}:", "        return False"]
    return "\n".join(lines + ["    return True"]) + "\n"


def py_elif(name, terms, v):
    lines = [f"def {name}({v}):"]
    for i, t in enumerate(terms):
        lines += [f"    {'if' if i == 0 else 'elif'} {t.neg_py(v)}:", "        return False"]
    return "\n".join(lines + ["    return True"]) + "\n"


def py_raise(name, terms, v):
    test = " or ".join(t.neg_py(v) for t in terms)
    return f"def {name}({v}, worker):\n    if {test}:\n        raise ValueError('refused')\n    worker.run({v})\n"


def py_bool(name, terms, v):
    return f"def {name}({v}):\n    return bool({' and '.join(t.py(v) for t in terms)})\n"


def py_dict_field(name, terms, v):
    return f"def {name}({v}):\n    return {{\n        'allowed': {' and '.join(t.py(v) for t in terms)},\n        'id': {v}.id,\n    }}\n"


def py_method(name, terms, v):
    return f"class {name.title().replace('_', '')}Service:\n    def check(self, {v}):\n        return {' and '.join(t.py(v) for t in terms)}\n"


def py_lambda_dict(name, terms, v):
    return f"{name}_rules = {{\n    '{name}': lambda {v}: {' and '.join(t.py(v) for t in terms)},\n}}\n"


def py_comprehension(name, terms, v):
    return f"def {name}(items):\n    return [{v} for {v} in items if {' and '.join(t.py(v) for t in terms)}]\n"


def py_ternary(name, terms, v):
    return f"def {name}({v}):\n    return 'yes' if {' and '.join(t.py(v) for t in terms)} else 'no'\n"


def js_arrow(name, terms, v):
    return f"const {camel(name)} = ({v}) => {' && '.join(t.js(v) for t in terms)};\n"


def js_function(name, terms, v):
    return f"function {camel(name)}({v}) {{\n  return {' && '.join(t.js(v) for t in terms)};\n}}\n"


def js_guards(name, terms, v):
    lines = [f"function {camel(name)}({v}) {{"]
    for t in terms:
        lines += [f"  if ({t.neg_js(v)}) {{", "    return false;", "  }"]
    return "\n".join(lines + ["  return true;", "}"]) + "\n"


def js_if_else(name, terms, v):
    test = " && ".join(t.js(v) for t in terms)
    return f"function {camel(name)}({v}) {{\n  if ({test}) {{\n    return true;\n  }} else {{\n    return false;\n  }}\n}}\n"


def js_ternary(name, terms, v):
    return f"const {camel(name)} = ({v}) => ({' && '.join(t.js(v) for t in terms)} ? 'yes' : 'no');\n"


def js_boolean(name, terms, v):
    return f"const {camel(name)} = ({v}) => Boolean({' && '.join(t.js(v) for t in terms)});\n"


def js_throw(name, terms, v):
    test = " || ".join(t.neg_js(v) for t in terms)
    return f"function {camel(name)}({v}) {{\n  if ({test}) {{\n    throw new Error('refused');\n  }}\n  return true;\n}}\n"


PY_STYLES = [py_return, py_reordered, py_demorgan, py_guards, py_elif, py_raise, py_bool, py_dict_field,
             py_method, py_lambda_dict, py_comprehension, py_ternary]
JS_STYLES = [js_arrow, js_function, js_guards, js_if_else, js_ternary, js_boolean, js_throw]


# ------------------------------------------------------------------ mutators
NEAR = {"a": "s", "e": "r", "i": "o", "o": "p", "n": "m", "r": "t", "s": "d", "t": "y", "l": "k", "u": "i", "m": "n", "c": "v", "d": "f", "p": "o", "k": "l", "v": "c"}


def typo(word):
    """A slip: swap neighbours, drop a letter, double a letter or hit a nearby key."""
    i = rng.randrange(1, len(word) - 1)
    kind = rng.choice(["swap", "drop", "double", "near"])
    if kind == "swap" and word[i] != word[i + 1]:
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    if kind == "drop":
        return word[:i] + word[i + 1:]
    if kind == "near" and word[i] in NEAR:
        return word[:i] + NEAR[word[i]] + word[i + 1:]
    return word[:i] + word[i] + word[i:]


def mutate(terms, kind):
    """One drifted copy; returns (terms, label) or None when the rule does not allow this drift."""
    terms = list(terms)
    if kind == "missing":
        terms.pop(rng.randrange(len(terms)))
        return terms
    if kind == "negated":
        flags = [i for i, t in enumerate(terms) if t.kind in ("flag", "noflag")]
        if not flags:
            return None
        i = rng.choice(flags)
        t = terms[i]
        terms[i] = Term("noflag" if t.kind == "flag" else "flag", t.field)
        return terms
    if kind == "threshold":
        cmps = [i for i, t in enumerate(terms) if t.kind == "cmp"]
        if not cmps:
            return None
        i = rng.choice(cmps)
        t = terms[i]
        swap = {">=": ">", ">": ">=", "<=": "<", "<": "<="}
        terms[i] = Term("cmp", t.field, swap[t.op], t.value) if rng.random() < .5 else Term("cmp", t.field, t.op, t.value + 1)  # a far move is another rule: reported, not blocking
        return terms
    if kind == "typo":
        eqs = [i for i, t in enumerate(terms) if t.kind == "eq" and len(str(t.value)) >= 5]
        if not eqs:
            return None
        i = rng.choice(eqs)
        terms[i] = Term("eq", terms[i].field, value=typo(terms[i].value))
        return terms
    raise ValueError(kind)


# ------------------------------------------------------------ project builders
FILES_PY = ["web.py", "api.py", "batch.py", "admin.py", "mobile.py"]
FILES_JS = ["web.js", "api.js", "batch.js", "admin.js", "mobile.js"]


def pick_terms(domain, n):
    terms = DOMAINS[domain][1]
    return terms[:n] if n == len(terms) else rng.sample(terms, n)


def copies_project(domain, lang, n_copies, terms, drifted=None):
    styles = PY_STYLES if lang == "py" else JS_STYLES
    files = FILES_PY if lang == "py" else FILES_JS
    chosen = rng.sample(styles, n_copies)
    out = {}
    for i, style in enumerate(chosen):
        t = drifted if (drifted is not None and i == n_copies - 1) else terms
        out[files[i]] = style(f"{files[i].split('.')[0]}_{domain}", t, var(domain))
    return out, [s.__name__ for s in chosen]


def clean_shared(domain, lang, terms):
    """The rule once, called from every channel in different ways."""
    v = DOMAINS[domain][0]
    if lang == "py":
        files = {"policy.py": py_return(f"can_{domain}", terms, v)}
        files["web.py"] = f"from policy import can_{domain}\n\n\ndef web(o):\n    if not can_{domain}(o):\n        return 'rejected'\n    return 'ok'\n"
        files["api.py"] = f"from policy import can_{domain}\n\nhandlers = {{'api': can_{domain}, 'batch': lambda r: can_{domain}(r.payload)}}\n"
        files["batch.py"] = f"from policy import can_{domain}\n\n\ndef run(items):\n    return [i for i in items if can_{domain}(i)]\n"
    else:
        files = {"policy.js": js_function(f"can_{domain}", terms, v) + f"module.exports = {{ {camel('can_' + domain)} }};\n"}
        f = camel("can_" + domain)
        files["web.js"] = f"const {{ {f} }} = require('./policy');\nfunction web(o) {{\n  if (!{f}(o)) {{\n    return false;\n  }}\n  return true;\n}}\n"
        files["api.js"] = f"const {{ {f} }} = require('./policy');\nconst handlers = {{ api: {f}, batch: (r) => {f}(r.payload) }};\n"
    return files


def clean_distinct(domains, lang):
    """Several rules, each written once, no shared fields between them."""
    files, used = {}, set()
    for d in domains:
        terms = [t for t in pick_terms(d, 3)]
        if used & {t.field for t in terms}:
            continue
        used |= {t.field for t in terms}
        style = rng.choice(PY_STYLES if lang == "py" else JS_STYLES)
        name = f"rule_{d}.{lang}"
        files[name] = style(f"check_{d}", terms, var(d))
    return files


def clean_branches(domain, lang, terms):
    """Similar tests are branches of one function."""
    v = DOMAINS[domain][0]
    a, b = terms[0], terms[1]
    if lang == "py":
        return {"price.py": f"def price({v}):\n    if {a.py(v)} and {b.py(v)}:\n        return 30\n    elif {a.py(v)} and {b.neg_py(v)}:\n        return 20\n    elif {a.py(v)}:\n        return 10\n    return 0\n"}
    return {"price.js": f"function price({v}) {{\n  if ({a.js(v)}) {{\n    if ({b.js(v)}) {{\n      return false;\n    }}\n  }} else {{\n    if ({b.neg_js(v)}) {{\n      return false;\n    }}\n  }}\n  return true;\n}}\n"}


def clean_cases(domain, lang, terms):
    """Different string cases of one field are separate rules."""
    v = DOMAINS[domain][0]
    base = [t for t in terms if t.kind != "eq"][:2]
    cases = ["card", "bank", "cash", "voucher"]
    if lang == "py":
        body = "".join(f"def is_{c}({v}):\n    return {v}.method == '{c}' and {' and '.join(t.py(v) for t in base)}\n\n\n" for c in cases)
        return {"methods.py": body}
    return {"methods.js": "".join(f"const is{c.title()} = ({v}) => {v}.method === '{c}' && {' && '.join(t.js(v) for t in base)};\n" for c in cases)}


def clean_short(domain, lang, terms):
    """One-term checks repeated everywhere: below min_terms."""
    v = DOMAINS[domain][0]
    t = terms[0]
    if lang == "py":
        return {f"f{i}.py": f"def check_{i}({v}):\n    return {t.py(v)}\n" for i in range(4)}
    return {f"f{i}.js": f"const check{i} = ({v}) => {t.js(v)};\n" for i in range(4)}


def clean_actions(domain, lang, terms):
    """Similar conditions start different actions."""
    v = DOMAINS[domain][0]
    a, b, c = terms[0], terms[1], terms[2]
    if lang == "py":
        return {"events.py": f"def on_a({v}, mailer):\n    if {a.py(v)} and {b.py(v)}:\n        mailer.send_receipt({v})\n\n\n"
                             f"def on_b({v}, sms):\n    if {a.py(v)} and {c.py(v)}:\n        sms.send_tracking({v})\n"}
    return {"events.js": f"function onA({v}) {{\n  if ({a.js(v)} && {b.js(v)}) {{\n    mailer.sendReceipt({v});\n  }}\n}}\n"
                         f"function onB({v}) {{\n  if ({a.js(v)} && {c.js(v)}) {{\n    sms.sendTracking({v});\n  }}\n}}\n"}


def clean_words(domain, lang, terms):
    """Statuses one letter apart are different words, not typos."""
    v = DOMAINS[domain][0]
    base = [t for t in terms if t.kind != "eq"][:2]
    pairs = [("pending", "sending"), ("shipped", "skipped"), ("hold", "gold"), ("closed", "cloned"),
             ("shipping", "skipping"), ("posted", "hosted")]
    a, b = rng.choice(pairs)
    if lang == "py":
        rest = " and ".join(t.py(v) for t in base)
        return {"status.py": f"def is_a({v}):\n    return {v}.state == '{a}' and {rest}\n\n\n"
                             f"def is_b({v}):\n    return {v}.state == '{b}' and {rest}\n"}
    rest = " && ".join(t.js(v) for t in base)
    return {"status.js": f"const isA = ({v}) => {v}.state === '{a}' && {rest};\n"
                         f"const isB = ({v}) => {v}.state === '{b}' && {rest};\n"}


def build(seed: int = DEFAULT_SEED) -> list[tuple[str, str, dict[str, str], str]]:
    """(name, kind, files, detail) for every project; the same seed gives the same corpus."""
    global rng
    rng = random.Random(seed)
    cases = []
    for domain in DOMAINS:
        for lang in ("py", "js"):
            terms3 = pick_terms(domain, 3)
            terms4 = DOMAINS[domain][1]
            others = rng.sample([d for d in DOMAINS if d != domain], 3)
            for label, files in [
                ("shared", clean_shared(domain, lang, terms4)),
                ("distinct", clean_distinct([domain, *others], lang)),
                ("branches", clean_branches(domain, lang, terms3)),
                ("cases", clean_cases(domain, lang, terms4)),
                ("short", clean_short(domain, lang, terms3)),
                ("actions", clean_actions(domain, lang, terms3)),
                ("words", clean_words(domain, lang, terms4)),
            ]:
                cases.append((f"clean_{label}_{domain}_{lang}", "clean", files, label))
            for n in (2, 3, 4):
                files, styles = copies_project(domain, lang, n, rng.choice([terms3, terms4]))
                cases.append((f"copy{n}_{domain}_{lang}", "copy", files, "+".join(styles)))
            for kind in ("missing", "negated", "threshold", "typo", "typo"):
                drifted = mutate(terms4, kind)
                if drifted is None:
                    continue
                files, styles = copies_project(domain, lang, rng.choice([2, 3]), terms4, drifted)
                cases.append((f"drift_{kind}_{domain}_{lang}_{len(cases)}", f"drift:{kind}", files, "+".join(styles)))
    return cases


def _check(folder: Path) -> tuple[int, dict]:
    out = folder.parent / (folder.name + "_out")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        code = main(["check", str(folder), "--out", str(out), "--no-cache"])
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    shutil.rmtree(out)
    return code, report


def evaluate(root: Path, cases) -> tuple[dict[str, Counter], list[tuple]]:
    """Write every project under root, check it, and return (score per group, failures)."""
    score: dict[str, Counter] = defaultdict(Counter)
    failures = []
    for name, kind, files, detail in cases:
        folder = root / name
        for file, text in files.items():
            (folder / file).parent.mkdir(parents=True, exist_ok=True)
            (folder / file).write_text(text, encoding="utf-8", newline="\n")
        code, report = _check(folder)
        active = [f for f in report["findings"] if not f["ignored"]]
        rules = sorted({f["rule"] for f in active})
        if kind == "clean":
            # the gate's question: correct code must not be blocked; LOW findings are counted apart
            ok = code == 0 and all(f["risk"] == "LOW" for f in active)
            if ok and active:
                score[kind]["low"] += 1
        elif kind == "copy":
            ok = code == 1 and any(f["rule"] == "RD001" and f["edits_required"] == len(files) for f in active)
        else:
            ok = code == 1 and "RD002" in rules
        score[kind]["ok" if ok else "fail"] += 1
        if not ok:
            failures.append((name, kind, detail, code, rules))
    return score, failures


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="corpus")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--keep", type=Path, help="write the projects here and keep them")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    cases = build(args.seed)
    with tempfile.TemporaryDirectory() as temporary:
        root = args.keep or Path(temporary)
        score, failures = evaluate(root, cases)
    print(f"{'group':18} {'ok':>4} {'fail':>5}")
    for group in sorted(score):
        low = f"   ({score[group]['low']} with a LOW finding, not blocked)" if score[group]["low"] else ""
        print(f"{group:18} {score[group]['ok']:>4} {score[group]['fail']:>5}{low}")
    print(f"{'TOTAL':18} {len(cases) - len(failures):>4} {len(failures):>5}   "
          f"({len(cases)} projects, {sum(len(c[2]) for c in cases)} files, seed {args.seed})")
    for failure in failures:
        print("FAIL", *failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run_cli())
