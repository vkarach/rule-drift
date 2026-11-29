<p align="center"><img src="docs/icon.png" alt="RuleDrift icon" width="160"></p>

<h1 align="center">RuleDrift</h1>

<p align="center">
  <a href="https://github.com/vkarach/rule-drift/actions/workflows/main-ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/vkarach/rule-drift/main-ci.yml?branch=main&label=tests&style=flat-square&labelColor=282a30&logo=github&logoColor=white" alt="Tests"></a>
  <a href="#test-coverage-and-crap-scores"><img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fvkarach%2Frule-drift%2Fbadges%2Fcoverage.json&style=flat-square" alt="Test coverage"></a>
  <a href="#test-coverage-and-crap-scores"><img src="https://img.shields.io/badge/C.R.A.P.-8.2-93c3a9?style=flat-square&labelColor=282a30" alt="C.R.A.P. score 8.2"></a>
  <br>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Python-3.12%2B-93c3a9?style=flat-square&labelColor=282a30&logo=python&logoColor=white" alt="Python 3.12+"></a>
  <a href="#rules"><img src="https://img.shields.io/badge/checks-Python_%7C_JavaScript_%7C_TypeScript-93c3a9?style=flat-square&labelColor=282a30" alt="Checks Python, JavaScript and TypeScript"></a>
  <a href="#commands"><img src="https://img.shields.io/badge/report-SARIF_2.1.0-93c3a9?style=flat-square&labelColor=282a30" alt="SARIF 2.1.0 report"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/reproducible-byte_for_byte-93c3a9?style=flat-square&labelColor=282a30" alt="Reproducible byte for byte"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/Docker-ready-93c3a9?style=flat-square&labelColor=282a30&logo=docker&logoColor=white" alt="Docker ready"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/AI_in_verdict-none-93c3a9?style=flat-square&labelColor=282a30" alt="No AI in the verdict"></a>
  <br>
  <img src="https://img.shields.io/badge/DT_IT_Hackathon_2026-Green_CI_Lies-d9534f?style=flat-square&labelColor=282a30" alt="DT IT Hackathon 2026, Green CI Lies">
</p>

| Check | Result |
|---|---|
| Tests | 1078 passed |
| Mutation matrix: 1020 Python and JavaScript drifts | 100% detected |
| Generated projects | 538 of 538 as expected |
| Real code: precision of all findings | 78.9% |
| Real code: precision of blocking findings | 80.9% |
| Smoke cases | 57 of 57 |
| RuleDrift on its own source | PASSED |

A deterministic quality gate for AI-generated code. It finds a condition — a business rule such as
`o.ready && !o.hold` — written in more than one place, and copies of it that no longer match.
That is the case where CI is green today and the next change ships a bug.

Built at the DT IT Hackathon 2026, challenge "Green CI Lies".

## The problem in one example

Two patches from the challenge pass the same CI:

```js
// Patch A                              // Patch B
const canDispatch = o =>                const checks = {
  o.ready && !o.hold;                     portal: o => o.ready && !o.hold,
                                          api:    o => o.ready && !o.hold,
const checks = {                          batch:  o => o.ready && !o.hold,
  portal: canDispatch,                  };
  api:    canDispatch,
  batch:  canDispatch,
};
```

A new requirement arrives: every dispatch path must check a shipping label. Patch A needs one edit,
patch B needs three — and if one is forgotten, the tests still pass.

```
$ ruledrift compare examples/patch_a_js examples/patch_b_js
patch_a_js is easier to change: LOW vs MEDIUM

                       patch_a_js        patch_b_js
verdict                ✓ PASSED          ✗ BLOCKED
risk                   LOW               MEDIUM
copies                 0                 3
edits per rule change  1                 3
drifted rules          0                 0
```

A token-based clone detector (jscpd 4.0.5, default settings) finds 0 clones in patch B.

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run ruledrift check examples/patch_b
```

```
✗ BLOCKED — 1 problem

1. Same condition copied in 3 places  [RD001 · MEDIUM]
   condition  o.ready and not o.hold
   copies     dispatch.py:4   portal
              dispatch.py:5   api
              dispatch.py:6   batch
   fix        Extract the rule into one function and call it from portal, api and batch.

ruledrift 0.1.0 · input be05e866a18d
```

The first line is the verdict, the only colored line (labels are dimmed). Color is off when the output is not a
terminal or `NO_COLOR` is set.

### Install as a command

To run `ruledrift` from any folder without `uv run` (also needed for `ruledrift mcp` below):

```
uv tool install .                                          # from this checkout
uv tool install git+https://github.com/vkarach/rule-drift  # or straight from GitHub
ruledrift --version
```

If the shell does not find `ruledrift`, run `uv tool update-shell` once and open a new terminal.
Without installing: `uv run ruledrift ...` from this folder, or Docker (see [Reproducibility](#reproducibility)).

## Verdicts and exit codes

| Verdict | Exit | Meaning |
|---|---|---|
| ✓ PASSED | 0 | no problem at or above the `fail_on` level |
| ✗ BLOCKED | 1 | a rule was violated, the patch must not be merged |
| INCOMPLETE CHECK | 2 | some files could not be read, or a condition could not be analysed (`critical`); the rest was checked, this is not a pass |
| ! NOT CHECKED | 2 | the check could not run: wrong path, no Python, JavaScript or TypeScript files, bad config, unknown git revision |

## Rules

| Id | Risk | Finds |
|---|---|---|
| RD001 | MEDIUM | the same condition copied in several places |
| RD002 | HIGH | copies of a condition no longer match, for example one copy misses `label` |
| RD003 | MEDIUM | the patch adds another copy of an existing condition (only with `--base`) |

A finding whose evidence may be a separate case is reported with risk LOW, which does not block with the
default `fail_on = "MEDIUM"`: copies that differ only in a string that is another word (`"paid"` vs
`"refunded"`), and copies of checks on the shape of data (`isinstance`, `len(...) == 2`, `node.type == ...`)
rather than on a business field. A slip (`"pending"` vs `"pendng"`) or other digits (`"SAVE10"` vs
`"SAVE20"`) in a copy stays HIGH.

Copies are matched after normalization, so renamed variables (`o`, `order`, `req`), reordered terms
and De Morgan forms count as the same rule. For drift, the report names the copy that differs and
gives a concrete input on which the copies disagree:

```
1. Copied conditions no longer match  [RD002 · HIGH]
   condition  order.ready and not order.hold and order.label
   copies     dispatch.py:5    portal_can_dispatch
              dispatch.py:9    api_can_dispatch
              dispatch.py:13   batch_can_dispatch
   why        missing term: label (absent in dispatch.py:13; present in 2 of 3 copies)
   example    hold=false, label=false, ready=true
   fix        Add missing 'label' to dispatch.py:13 and extract one shared function.
```

## Commands

```
ruledrift check <path> [--base <rev>] [--format text|agent] [-v] [--experiment] [--experiment-env <NAME>] [--verify-repro] [--no-cache] [--config <file>] [--out <dir>]
ruledrift compare <path_a> <path_b> [--verify-repro] [--out <dir>]
```

| Option | What it does |
|---|---|
| `--base main` | judge only what the patch changed since `main`, including uncommitted and untracked files; older findings are listed apart and do not block |
| `--format agent` | compact output for coding agents, see [docs/agent-integration.md](docs/agent-integration.md) |
| `--experiment` | apply a new requirement from `experiment.toml` to one copy, then to every copy, in a temporary copy of the project, and run the probes: shows which paths one edit misses |
| `--experiment-env NAME` | project code started by the experiment sees only basic system variables such as `PATH`, `HOME` and `TEMP`; name each further variable it needs, once per option |
| `--verify-repro` | run a second time in a fresh process, compare `report.json` byte by byte and print its SHA-256 |
| `--no-cache` | parse every file again (by default unchanged files are reused) |
| `-v`, `--verbose` | add code statistics (files, lines, functions, classes, loops, branches, variables, calls), conditions found and compared, analysis limits and cache use |
| `--out` | folder for the reports, default `ruledrift-out` |

Files written to `--out`:

- `report.json` — the full report: tool version, config hash, input hash, risk, findings with every location
- `report.sarif` — SARIF 2.1.0 for the VS Code SARIF Viewer and GitHub code scanning
- `compare.json` — from `compare`: both reports and their summaries

## Reproducibility

The verdict comes from fixed rules and a config file. No AI model is involved, and nothing depends on
the time or the machine. The same code, rules and tool version give the same `report.json`, byte for byte:

```
$ ruledrift check examples/patch_b --verify-repro
...
reproducible: report.json sha256 0af0557d0bc39c263b0179ce6dc0707c23b1d2629863e3e0022d1a56d8c1a582
```

Dependencies are pinned in `uv.lock`; the Docker image pins its base images by digest:

```
docker build -t ruledrift .
docker run --rm -v "$PWD/examples/patch_b:/project:ro" ruledrift
```

The default container command is `check /project --verify-repro --no-cache --out /out`. The image
includes pytest for `--experiment` with Python test commands; it has no Node.js.

## Config

`ruledrift.toml` in the checked folder (or `--config <file>`):

```toml
exclude = ["tests", "__pycache__"]
min_terms = 2        # shorter conditions are ignored
fail_on = "MEDIUM"   # lowest risk that blocks the merge
ignore = []          # finding ids a person accepted as intentional copies
```

With `--base` the settings come from that revision, so a patch cannot relax the check that judges it.
A changed `ruledrift.toml` is reported. `--config <file>` is used as given.

Files saved as UTF-16 or UTF-32 are not read, and the check ends as incomplete.

## Use with an AI coding agent

```
agent writes code -> ruledrift check . --base HEAD --format agent
  exit 1 -> the agent reads the problems and the fix hints, fixes, runs again
  exit 0 -> the agent hands the code over
```

Hints are templates filled from the finding, so the loop stays reproducible.
A snippet for `AGENTS.md` and a pre-commit hook: [docs/agent-integration.md](docs/agent-integration.md).

### `ruledrift mcp`: a tool inside your AI agent

Install the command first ([Install as a command](#install-as-a-command)), then:

```
claude mcp add ruledrift -- ruledrift mcp        # Claude Code
codex mcp add ruledrift -- ruledrift mcp         # Codex
gemini mcp add ruledrift ruledrift mcp           # Gemini CLI
```

Cursor and others: an MCP server with command `ruledrift` and argument `mcp` (stdio).
The agent gets two tools: `check(path, base?)` returns the verdict and every problem as data
(copies with their code, what differs, how to fix), `explain(path, id)` one problem in detail.
It fixes with its own access to the project and calls `check` again until PASSED; `ruledrift check`
in CI still has the last word.

### `ruledrift fix`: let a model fix it

```
ruledrift config        # once: pick your provider (and keys) in your own settings file
ruledrift fix           # fix the project in this folder
ruledrift fix portal.py # or the project this file is in
```

In a git project it fixes the problems your changes since the last commit brought in; when there
are none, or with `--all`, every problem. Problems go to the model one at a time, worst first.
A project with nothing to fix never reaches the model.

The model only writes code; `ruledrift check` and the project tests decide. It edits the files in
place, but saves each file before its first change (`ruledrift-out/fix-backup.json`, only touched
files). The changes are written to `ruledrift-out/fix.diff`, then it asks whether to keep them;
no means every file goes back. With `apply = yes` (or `--apply`) it keeps them without asking.
A failed run, an error or Ctrl+C always puts every file back; `ruledrift fix --undo` undoes the
last kept fix. It stops after `--tries` answers per problem (3) or when the same problem comes back.
The model cannot change `ruledrift.toml` or anything that is not a source file.
The model may also answer `NOT A PROBLEM: why` (the copies differ on purpose) or `CANNOT FIX: why`
(a person has to decide). Then nothing is changed and the console shows the reason; to accept a
finding, a person adds its id to `ignore` in `ruledrift.toml`. The model never does that itself.
pytest commands run through `uv run --with pytest`, so pytest does not have to be installed.

| `--provider` | How it signs in |
|---|---|
| `claude-cli`, `gemini-cli`, `codex-cli` | your own login in that command line tool, no key |
| `anthropic`, `openai`, `gemini`, `deepseek` | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY` |

`ruledrift config` shows a menu: every AI with a green ✓ when it is connected or a red ✗ with
the steps to connect it, and the settings `tries`, `apply`, `test`. Pick a number; a key you paste
stays hidden. One command works too: `ruledrift config tries 5`, `ruledrift config apply yes`.
`ruledrift config gemini-cli` switches in one command, `ruledrift config edit` opens the file
`~/.config/ruledrift/fix.toml` (readable only by you, never in a project): `provider`, `tries`,
`apply`, `test` and `[keys]`. An environment variable wins over a saved key.
Flags override it for one run: `ruledrift fix --provider deepseek --apply`.
Pick a model with `NAME:MODEL`, e.g. `openai:gpt-4.1`. The files sent to the provider are listed
before each request. Tests: `--test "pytest -q"`; default is `test_command` from `experiment.toml`.

## Examples

| Folder | Result |
|---|---|
| `examples/patch_a`, `examples/patch_a_js` | ✓ PASSED: the rule is defined once |
| `examples/patch_b`, `examples/patch_b_js` | ✗ BLOCKED, RD001: the rule is copied 3 times |
| `examples/drift`, `examples/drift_js` | ✗ BLOCKED, RD002: `label` reached two copies of three |
| `examples/registration` | ✗ BLOCKED, RD001: one registration check for web and mobile |
| `examples/guard_copies` | ✗ BLOCKED, RD001: guard clauses, a raise guard and a boolean return are one rule |
| `examples/de_morgan` | ✗ BLOCKED, RD001: the same rule in De Morgan form, reordered, renamed |
| `examples/boundary_drift`, `examples/boundary_drift_js` | ✗ BLOCKED, RD002: one copy has `> 18` instead of `>= 18` |
| `examples/guard_drift_js` | ✗ BLOCKED, RD002: JavaScript guards and a throw guard; one copy misses `inStock` |
| `examples/comprehension_copies` | ✗ BLOCKED, RD001: a filter repeated in list, generator and set comprehensions |
| `examples/action_branches` | ✗ BLOCKED, RD002: the same branch before one action; one copy misses `cancelled` |
| `examples/dict_fields` | ✗ BLOCKED, RD001: a rule repeated in returned permission dictionaries |
| `examples/ternary_copies` | ✗ BLOCKED, RD001: a rule repeated in conditional expressions |
| `examples/null_checks` | ✗ BLOCKED, RD001: `is not None` in one copy, a guard in the other |
| `examples/class_methods` | ✗ BLOCKED, RD001: two classes keep their own copy as a method |
| `examples/multi_file_drift` | ✗ BLOCKED, RD002: three files, `kyc_verified` never reached the batch |
| `examples/mixed_languages` | ✗ BLOCKED, RD001: Python copies are found; the JavaScript copy is not compared with them |
| `examples/range_comparisons`, `examples/range_comparisons_js` | ✗ BLOCKED, RD002: rules differ only in one threshold (`age < 12` / `age >= 65`) |
| `examples/opposite_conditions` | ✗ BLOCKED, RD002: a condition and its opposite repeat the shared terms |
| `examples/switch_copies_js` | ✗ BLOCKED, RD001: a guard inside a `switch` case matches its flat copy |
| `examples/clean/*` | ✓ PASSED: correct code that looks like a copy (shared helpers, branches of one function, distinct actions, disjoint string cases, short or generic checks, excluded tests, an ignored finding) |

`tests/test_examples.py` checks every folder; a new folder under `examples/clean` is picked up automatically.

## Check everything at once

```
uv run python tools/smoke.py
```

Runs every example and odd inputs — empty folder, syntax error, a file not in UTF-8, an unreadable
file, a bad config, git with `--base` — and compares exit codes and output with the expected ones.
The odd inputs are created in a temporary folder. Exit 0 means all 58 cases behave as expected.

```
uv run python tools/corpus.py [--seed N]       # ~540 generated projects, correct code and copies
uv run python tools/real_code.py               # real libraries against hand-checked labels
```

Synthetic projects are written from the same idea of code as the tool, so they cannot show how it
behaves on code nobody wrote for it. `tools/real_code.py` runs RuleDrift on the pinned third-party
packages (colorama, iniconfig, packaging, pathspec, pluggy, pygments; coverage and crapper with
`--group metrics`) and compares every finding with a label a person gave it in
`tests/golden/real_code.json`: true, partial, debatable or noise. It prints the precision of all
findings and of the blocking ones. `tests/test_real_code.py` fails on a finding without a label and
when precision drops; `tests/test_determinism.py` reruns with other hash seeds, folders, file
orders, the cache and in one process, and compares every output byte for byte.

## Mutation matrix

```
uv run python tools/mutation_matrix.py
```

Writes one rule in two files: the original and a copy in another code form, unchanged (RD001
expected) or with one change (RD002 expected). The changes are a missing or added term, `or`
instead of `and`, a different number, boundary or string, and a negated term. Prints the score of
each form and the total; `--all` lists every miss. Exit 0 means all cases are as expected. It
measures what is detected, not false alarms on correct code.

## How it works

1. tree-sitter parses Python, JavaScript and TypeScript; a file with a syntax error is still analysed where possible.
2. The adapters extract predicates from supported returns, lambdas, arrow functions and guards.
   In Python they also follow action branches, comprehension filters, returned predicate fields,
   `if`/`elif` guard chains, `bool(x)` and `getattr(o, "x")`. In JavaScript they also follow `if`/`else` that returns
   `true`/`false`, conditional (`?:`) returns and action branches.
   A condition with more than 10 negations in a row (`not not ...`, `!!...`) or nested too deeply
   is reported as `critical` and skipped; the rest of the project is still checked.
   Not conditions, so left out: loop conditions and `assert` (loop bounds and invariants), returned
   values (`return list(x)`, `return ".".join(parts)`, `return name or ""`, `return ERR`, a returned
   local whose value is unknown, `return NotImplemented`) and the bodies of `__eq__`, `__lt__`, ...
3. Each condition is normalized: names become placeholders, terms are put in a fixed order,
   negations are pushed down.
4. Equal conditions form a group (RD001); copies that share most terms but differ are checked
   for drift (RD002). Branches of one function that differ only in a local (`if spaces:` /
   `if tabs:`), and copies whose own tests are different single locals under the same ifs, are not
   copies.
5. Risk and the verdict come from the rules and `fail_on`; the report is written as text, JSON and SARIF.

## Limitations

- Python, JavaScript and TypeScript only (`.py`, `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.mts`, `.cts`,
  `.tsx`). TypeScript is read like JavaScript, types are ignored and both are compared with each other.
- Python extracts action branches, conditional returns, single-loop comprehension filters,
  explicit predicates in returned dictionaries, and adjacent local predicate assignments.
  Earlier branches, enclosing tests and consecutive exit guards contribute to the path.
  Conditions outside this subset can require additional control-flow or data-flow analysis.
  The `coverage` field counts files read, predicates extracted and predicates eligible for comparison.
  Recognized limitations are listed under `analysis_notes` in JSON and in the console.
  The JavaScript adapter supports returns, arrow functions, guards, `if`/`else` boolean returns,
  conditional returns and action branches.
- In JavaScript, a copy that destructures its fields (`({ paid }) => ...`) is not matched with a copy
  that reads them as `order.paid`.
- Drift covers a missing or extra term, a differing comparison, a negated term and a near-identical
  string (`"pending"` vs `"pendng"`). Between two-term rules, different strings and a negated term
  are separate cases, unless the strings are near-identical or several copies outvote the odd one.
- Copies are compared within one language. With `--base`, an unambiguous file, symbol
  and use of a condition can identify former copies even after lines move. A modeled
  difference with a counterexample supplies additional evidence for RD002.
- In `experiment.toml`, optional `[target].line` (one-based, start of the editable
  condition) selects a predicate when a function contains several. Ambiguous targets
  produce a diagnostic.

## Team

| | |
|---|---|
| Oleksii Pometun | normalization, detection, hints |
| Serhii Zarichnyi | parsing and language adapters |
| Valentyn Karachevtsev | CLI, config, cache, risk, Docker |
| Vsevolod Kutinov | reports, compare, agent output, examples |

## Test coverage and CRAP scores

CI runs the tests on every pull request and push to `main`. After a push to `main` it writes the total
branch coverage to the `badges` branch, which the badge at the top reads.

From the repository root, run:

```sh
uv run --locked --group metrics tools/crap_report.py
```

The command runs the existing pytest suite and measures branch coverage for
`src/ruledrift`. After the tests pass, Crapper prints functions in descending
CRAP score, combining cyclomatic complexity and coverage to help prioritize
regression tests.

- `target/coverage/python/coverage.json` lists missing lines and branch
  transitions from coverage.py.
- `target/coverage/python/lcov.info` supplies coverage data to Crapper.
- `.metrics/crap.edn` contains the CRAP scores.
