# RuleDrift - team plan

Draft for team review. Edit this file in the `docs/plan` branch, then merge into `main`.

## Goal

A reproducible check for AI-generated code that finds one business rule (a condition)
defined in several places, shows where the copies already differ, rates the risk with
`file:line` evidence, and demonstrates what a single change leaves behind.

## Judging fit

| Points | Criterion | How we cover it |
|---|---|---|
| 40 | Risk assessment | single rule vs copies vs drifted copies, side-by-side `compare` |
| 30 | Reproducibility | static core, pinned versions, `--verify-repro` |
| 20 | Evidence | locations, snippets, differences, PASS/FAIL per path, unified diffs |
| 10 | Usability | one command, HTML report, SARIF for VS Code |

## Scope

| Phase | Content | Starts when |
|---|---|---|
| 1. Static analyzer | duplicates, drift, risk, report, compare | immediately, mandatory |
| 2. Change experiment | add a requirement in one copy, then in all copies, see which paths follow | phase 1 passes all acceptance cases |
| 3. AI advisor | explain findings, suggest a refactor, draft experiment inputs | phase 2 is done or dropped |

Not doing:

- general quality metrics (complexity, naming, style)
- a 0-100 score: its weights cannot be verified, we report measured numbers
- import/export resolution, call graphs, type inference
- matching rules across different languages

## Tech stack

- Python 3.12, `uv` with a lock file, `pytest`
- tree-sitter: `tree-sitter`, `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`
- analyzed languages: see "Language order"
- Docker for a clean rerun

tree-sitter gives syntax trees only. The parsing API is the same for all languages,
node types differ per grammar, so each language needs its own adapter.
Exports and nesting need no special handling: adapters walk the whole tree of every file.

## Language order

| Order | Language | Required | Schedule |
|---|---|---|---|
| 1 | Python | yes | JSON report end to end by hour 8 |
| 2 | JavaScript, the judges' examples use it | yes | starts at hour 5, conditions, arrow functions and guards by hour 8, all cases by hour 12 |
| 3 | TypeScript | no | only if time remains |

`Fragment` is language-neutral from the first hour, so a new language is a new adapter.

## Pipeline

```
input -> parse -> adapters -> normalize -> detect -> impact -> risk -> report
         (tree-sitter)  (Fragment)                  (Finding)
         phase 2: patch one copy -> probe paths -> patch all copies -> probe and retest
```

## Layout

```
src/ruledrift/
  cli.py  config.py  model.py  source.py  parsing.py
  adapters/    python.py  javascript.py
  normalize.py  detect.py  risk.py
  report/      json, html, sarif, compare
  experiment/  phase 2
tests/
examples/      demo projects for the acceptance cases
```

## Contracts

Defined in `model.py` first. Everyone codes against them.

**Fragment** (adapters -> normalize)

| Field | Meaning |
|---|---|
| `language` | `python`, `javascript`, `typescript` |
| `file` | path relative to the project, forward slashes |
| `start_line`, `end_line` | source location |
| `span` | source range of the condition used for patching, the last one for merged guards |
| `form` | `accept` or `reject` |
| `symbol` | enclosing function or key, may be empty |
| `tree` | language-neutral condition tree with name placeholders |
| `bindings` | local name behind each placeholder |

**Finding** (detect -> risk -> report)

| Field | Meaning |
|---|---|
| `id` | stable hash of the sorted set of normalized forms in the group |
| `type` | `duplicate` or `drift` |
| `risk` | `LOW`, `MEDIUM`, `HIGH` |
| `locations` | fragments in the group |
| `difference` | terms or comparisons that differ between copies |
| `edits_required` | places to change when the rule changes |
| `introduced_by_patch` | set only with `--base` |

**Report** (`report.json`, source for HTML and SARIF): tool version, config hash,
input revisions, overall risk, findings, files skipped or partially parsed,
experiment result (target, added attribute, edits required, both unified diffs,
results per path and of the existing tests).

**CLI**

```
ruledrift check <path> [--base <rev>] [--experiment] [--verify-repro] [--config <file>] [--out <dir>]
ruledrift compare <path_a> <path_b> [--experiment] [--verify-repro] [--out <dir>]
```

- `compare` writes one side-by-side report: risk, copies, edits required, experiment results
- `--experiment` runs project code, so it never runs by default
- `--verify-repro` runs twice, compares `report.json` and prints its SHA-256, also shown in HTML
- exit code of `check`: `0` below the threshold, `1` at or above it, `2` tool error or hash mismatch
- exit code of `compare`: `0`, or `2` on tool error or hash mismatch

**Config** (`ruledrift.toml`): include and exclude patterns, minimum terms,
failing risk level.

## Rules

Normalization:

- local variable and parameter names do not matter
- attribute names, called function names and literals do matter
- order of `and` / `or` operands does not matter
- double negation and De Morgan forms are equal
- consecutive guard `if`s with the same outcome are merged into one condition
- reject outcomes are exactly: `return false`, `return False`, `return null`,
  `return None`, `throw`, `raise`
- a rejecting guard is compared as the negated accept condition
- an existence check (`x`, `x != null`, `x is not None`) followed by `x.attr` in the
  same rule is dropped before comparing and counting
- a condition counts from 2 terms (configurable, applied last), to avoid noise

Risk:

| Found | Risk |
|---|---|
| no copies | LOW |
| identical copies | MEDIUM |
| copies sharing 2+ terms, one has an extra term | HIGH |
| copies of 2+ terms differing in one comparison on the same operand (operator, literal or both) | HIGH |

Overall risk is the highest one. With `--base`, only findings that touch changed
lines affect the verdict, older ones are listed separately.

Reproducibility: no network, no timestamps or durations in reports, sorted output,
LF line endings (`.gitattributes`), pinned dependencies.

## Acceptance cases

Phase 1 is done when all of these pass as tests. Cases 1, 2, 4-6, 8-10 and 13 pass on
Python at hour 8. All cases pass at hour 12 on Python and JavaScript, case 6 on
Python only.

| # | Input | Expected |
|---|---|---|
| 1 | one `canDispatch` used by 3 paths (slides, patch A) | LOW |
| 2 | same rule written 3 times (slides, patch B) | MEDIUM, 3 locations |
| 3 | `label` added to 2 copies of 3 | HIGH, shows the missing term |
| 4 | copies with renamed variables and reordered terms | one group |
| 5 | `ready && !hold` and `ready && hold` | not grouped, LOW |
| 6 | Python registration check repeated for web and mobile | MEDIUM, 2 locations |
| 7 | patch that adds one more copy, with `--base` | marked as introduced |
| 8 | file with a syntax error | analysis continues, file reported |
| 9 | `--verify-repro` on the same input | identical `report.json`, SHA-256 printed |
| 10 | two guard `if`s and `ready && !hold` | one group, MEDIUM |
| 11 | `paid && amount > 0` and `paid && amount >= 1` | HIGH, shows the comparison |
| 12 | `compare` patch A and patch B | LOW with no copies vs MEDIUM with 3 copies and 3 edits |
| 13 | `user && user.active` repeated twice | not reported, LOW |

Skip `node_modules`, virtual environments and build output by default.

## Phase 2: change experiment

Shows what happens when a requirement changes: "no dispatch without a label".

Inputs in `experiment.toml`, saved with the project and reviewed by a person:

- target: the one place to edit (file and symbol)
- attribute to require, for example `attribute = "label"`; the patcher takes the local
  object name from the `bindings` of each copy and negates the term for reject guards;
  no candidate object, or more than one, is an `error`
- test command for the existing tests
- one probe test command per path (portal, API, batch), separate from the existing tests
- timeout, set generously

Steps, in a temporary copy of the project (the original is never modified):

1. existing tests pass twice
2. every probe fails before the change
3. patch the target only
4. run every probe again: shows which paths one edit misses
5. patch every copy in the group containing the target, then run every probe and the
   existing tests: shows that these edits are enough for the probed paths and that
   existing tests still pass

Both patches are saved as unified diffs. A failing existing test is reported as a
result, so demo tests give valid orders the new attribute from the start.

Result per path: `PASS` (follows the new requirement), `FAIL` (keeps the old
behavior) or `error` (timeout or crash, never counted as PASS or FAIL).
Edits required: copies in the group containing the target, 1 if it has none.

The experiment is evidence, it does not change the static risk level.
Without `experiment.toml` the report says the experiment was not run.

| Case | Input | Expected |
|---|---|---|
| E1 | patch A, target `canDispatch` | one edit: all PASS, 1 edit required |
| E2 | patch B, target `portal` | one edit: PASS, FAIL, FAIL; 3 edits: all PASS, existing tests pass |
| E3 | probe exceeds the timeout | `error` |
| E4 | copies using `order`, `req` and `job` | each patched with its own name |

## Team

| Dev | Owns | Name |
|---|---|---|
| A | `model.py`, `normalize.py`, `detect.py` | |
| B | `parsing.py`, adapters: Python, then JavaScript from hour 5, then a second realistic demo project | |
| C | `cli.py`, `config.py`, `source.py`, `risk.py`, then experiment | |
| D | reports and compare view, `examples/` with probes, Docker, README, slides | |

Each owner writes tests for their modules. A joins C on the experiment.
The HTML report uses the Oleander palette (https://palette.vkarach.com/).

## Timeline

| Hours | Work | Checkpoint |
|---|---|---|
| 0-2 | contracts, project skeleton, examples | everyone can run tests |
| 2-5 | modules in parallel, Python | Python adapter passes contract tests |
| 5-8 | Python end to end, JavaScript adapter | Python duplicates found, JavaScript basics parse |
| 8-12 | JavaScript cases, drift, `--base`, `compare`, HTML report | all acceptance cases pass |
| 12-17 | phase 2 | PASS/FAIL table for patch A and B, or dropped |
| 17-19 | fixes, Docker, rerun on another laptop | feature freeze at 19 |
| 19-24 | README, slides, two rehearsals | submission |

Sleep in shifts. In hour 1, D runs `jscpd` with default settings on patch B
to confirm it misses the short copies.

## Workflow

- `main` always runs
- one short branch per task, merged through a pull request
- changes to `model.py` are announced to the whole team

## Risks

| Risk | Response |
|---|---|
| intentionally different rules reported as drift | show the difference, reviewer decides, thresholds in config |
| JavaScript adapter takes longer than planned | drop TypeScript, delay phase 2 |
| drift missed on very short rules | state the term limits in the report docs |
| experiment needs probes the tool cannot invent | demo ships them, the static report works without them |

## Later ideas

- duplicated statement blocks, beyond conditions
- mutator: break a found copy and check whether existing tests notice
- Z3: formal equivalence and counterexamples, needs a new dependency, translation
  of trees into formulas and type assumptions the syntax does not give
- GitHub Action

AI never changes the risk level. Its answers and drafted experiment inputs are
saved to files, and the tool works fully without it.
