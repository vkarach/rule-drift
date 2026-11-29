<p align="center"><img src="docs/icon.png" alt="RuleDrift icon" width="160"></p>

<h1 align="center">RuleDrift</h1>

<p align="center">
  <a href="https://github.com/vkarach/rule-drift/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/vkarach/rule-drift/ci.yml?branch=main&label=tests&style=flat-square&labelColor=282a30&logo=github&logoColor=white" alt="Tests"></a>
  <a href="#test-coverage-and-crap-scores"><img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fvkarach%2Frule-drift%2Fbadges%2Fcoverage.json&style=flat-square" alt="Test coverage"></a>
  <br>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Python-3.12%2B-93c3a9?style=flat-square&labelColor=282a30&logo=python&logoColor=white" alt="Python 3.12+"></a>
  <a href="#rules"><img src="https://img.shields.io/badge/checks-Python_%7C_JavaScript-93c3a9?style=flat-square&labelColor=282a30" alt="Checks Python and JavaScript"></a>
  <a href="#commands"><img src="https://img.shields.io/badge/report-SARIF_2.1.0-93c3a9?style=flat-square&labelColor=282a30" alt="SARIF 2.1.0 report"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/reproducible-byte_for_byte-93c3a9?style=flat-square&labelColor=282a30" alt="Reproducible byte for byte"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/Docker-ready-93c3a9?style=flat-square&labelColor=282a30&logo=docker&logoColor=white" alt="Docker ready"></a>
  <a href="#reproducibility"><img src="https://img.shields.io/badge/AI_in_verdict-none-93c3a9?style=flat-square&labelColor=282a30" alt="No AI in the verdict"></a>
  <br>
  <img src="https://img.shields.io/badge/DT_IT_Hackathon_2026-Green_CI_Lies-d9534f?style=flat-square&labelColor=282a30" alt="DT IT Hackathon 2026, Green CI Lies">
</p>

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

## Verdicts and exit codes

| Verdict | Exit | Meaning |
|---|---|---|
| ✓ PASSED | 0 | no problem at or above the `fail_on` level |
| ✗ BLOCKED | 1 | a rule was violated, the patch must not be merged |
| INCOMPLETE CHECK | 2 | some files could not be read; the rest was checked, this is not a pass |
| ! NOT CHECKED | 2 | the check could not run: wrong path, no Python or JavaScript files, bad config, unknown git revision |

## Rules

| Id | Risk | Finds |
|---|---|---|
| RD001 | MEDIUM | the same condition copied in several places |
| RD002 | HIGH | copies of a condition no longer match, for example one copy misses `label` |
| RD003 | MEDIUM | the patch adds another copy of an existing condition (only with `--base`) |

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
ruledrift check <path> [--base <rev>] [--format text|agent] [-v] [--experiment] [--verify-repro] [--no-cache] [--config <file>] [--out <dir>]
ruledrift compare <path_a> <path_b> [--verify-repro] [--out <dir>]
```

| Option | What it does |
|---|---|
| `--base main` | judge only what the patch changed since `main`, including uncommitted and untracked files; older findings are listed apart and do not block |
| `--format agent` | compact output for coding agents, see [docs/agent-integration.md](docs/agent-integration.md) |
| `--experiment` | apply a new requirement from `experiment.toml` to one copy, then to every copy, in a temporary copy of the project, and run the probes: shows which paths one edit misses |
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

## Use with an AI coding agent

```
agent writes code -> ruledrift check . --base HEAD --format agent
  exit 1 -> the agent reads the problems and the fix hints, fixes, runs again
  exit 0 -> the agent hands the code over
```

Hints are templates filled from the finding, so the loop stays reproducible.
A snippet for `AGENTS.md` and a pre-commit hook: [docs/agent-integration.md](docs/agent-integration.md).

### `ruledrift mcp`: a tool inside your AI agent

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
| `examples/switch_copies_js` | ✓ PASSED, limitation: a guard inside a `switch` case is not matched with a flat copy |
| `examples/clean/*` | ✓ PASSED: correct code that looks like a copy (shared helpers, branches of one function, distinct actions, disjoint string cases, short or generic checks, excluded tests, an ignored finding) |

`tests/test_examples.py` checks every folder; a new folder under `examples/clean` is picked up automatically.

## Check everything at once

```
uv run python tools/smoke.py
```

Runs every example and odd inputs — empty folder, syntax error, a file not in UTF-8, an unreadable
file, a bad config, git with `--base` — and compares exit codes and output with the expected ones.
The odd inputs are created in a temporary folder. Exit 0 means all 58 cases behave as expected.

## How it works

1. tree-sitter parses Python and JavaScript; a file with a syntax error is still analysed where possible.
2. The adapters extract predicates from supported returns, lambdas, arrow functions and guards.
   In Python they also follow action branches, comprehension filters and returned predicate fields.
3. Each condition is normalized: names become placeholders, terms are put in a fixed order,
   negations are pushed down.
4. Equal conditions form a group (RD001); copies that share most terms but differ are checked
   for drift (RD002).
5. Risk and the verdict come from the rules and `fail_on`; the report is written as text, JSON and SARIF.

## Limitations

- Python and JavaScript only.
- Python extracts action branches, conditional returns, single-loop comprehension filters,
  explicit predicates in returned dictionaries, and adjacent local predicate assignments.
  Earlier branches, enclosing tests and consecutive exit guards contribute to the path.
  Conditions outside this subset can require additional control-flow or data-flow analysis.
  The `coverage` field counts files read, predicates extracted and predicates eligible for comparison.
  Recognized limitations are listed under `analysis_notes` in JSON and in the console.
  The JavaScript adapter supports returns, arrow functions and guards.
- In JavaScript, a copy that destructures its fields (`({ paid }) => ...`) is not matched with a copy
  that reads them as `order.paid`.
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
