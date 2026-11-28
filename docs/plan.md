# RuleDrift - team plan

Draft for team review. Edit this file in the `docs/plan` branch, then merge into `main`.

## Goal

A reproducible check for AI-generated code that finds one business rule defined in
several places, shows where the copies already differ, and rates the risk with
`file:line` evidence.

## Judging fit

| Points | Criterion | How we cover it |
|---|---|---|
| 40 | Risk assessment | single rule vs copies vs drifted copies, patch-aware verdict |
| 30 | Reproducibility | static core, pinned versions, byte-identical reports |
| 20 | Evidence | every finding lists locations, snippets and differences |
| 10 | Usability | one command, HTML report, SARIF for VS Code |

## Scope

| Phase | Content | Starts when |
|---|---|---|
| 1. Static analyzer | duplicates, drift, risk, report | immediately, mandatory |
| 2. Mutator | check whether tests notice a broken copy | phase 1 passes all acceptance cases |
| 3. AI advisor | explain findings and suggest a refactor | phase 2 is done or dropped |

Not doing:

- general quality metrics (complexity, naming, style)
- import/export resolution, call graphs, type inference
- matching rules across different languages
- mutating code outside the found copies

## Tech stack

- Python 3.12, `uv` with a lock file, `pytest`
- tree-sitter: `tree-sitter`, `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`
- analyzed languages: see "Language order"
- Docker for a clean rerun

tree-sitter gives syntax trees only. The parsing API is the same for all languages,
node types differ per grammar, so each language needs its own adapter.
Exports and nesting need no special handling: adapters walk the whole tree of every file.

## Language order

| Order | Language | Required | Done by |
|---|---|---|---|
| 1 | Python, from parsing to JSON report | yes | hour 8 |
| 2 | JavaScript, the judges' examples use it | yes | hour 12 |
| 3 | TypeScript | no | only if time remains |

`Fragment` is language-neutral from the first hour, so a new language is a new adapter.

## Pipeline

```
input -> parse -> adapters -> normalize -> detect -> impact -> risk -> report
         (tree-sitter)  (Fragment)                  (Finding)
                                   phase 2: mutate + run tests -> risk
```

## Layout

```
src/ruledrift/
  cli.py  config.py  model.py  source.py  parsing.py
  adapters/   python.py  javascript.py
  normalize.py  detect.py  risk.py
  report/     json, html, sarif
  mutate/     phase 2
tests/
examples/     demo projects for the acceptance cases
```

## Contracts

Defined in `model.py` first. Everyone codes against them.

**Fragment** (adapters -> normalize)

| Field | Meaning |
|---|---|
| `language` | `python`, `javascript`, `typescript` |
| `file` | path relative to the project, forward slashes |
| `start_line`, `end_line` | source location |
| `kind` | `condition` or `block` |
| `symbol` | enclosing function or key, may be empty |
| `tree` | language-neutral expression or statement tree |

**Finding** (detect -> risk -> report)

| Field | Meaning |
|---|---|
| `id` | stable hash of the normalized form |
| `type` | `duplicate` or `drift` |
| `risk` | `LOW`, `MEDIUM`, `HIGH` |
| `locations` | fragments in the group |
| `difference` | terms present in some copies only |
| `edits_required` | places to change when the rule changes |
| `introduced_by_patch` | set only with `--base` |

**Report** (`report.json`, source for HTML and SARIF): tool version, config hash,
input revisions, overall risk, findings, files skipped or partially parsed.

**CLI**

```
ruledrift check <path> [--base <rev>] [--config <file>] [--out <dir>]
```

Exit code: `0` below the threshold, `1` at or above it, `2` tool error.

**Config** (`ruledrift.toml`): include and exclude patterns, minimum terms,
failing risk level, test command (phase 2).

## Rules

Normalization:

- local variable and parameter names do not matter
- attribute names, called function names and literals do matter
- order of `and` / `or` operands does not matter
- double negation and De Morgan forms are equal
- a condition counts from 2 terms (configurable), to avoid noise
- conditions come first, then repeated statement blocks

Risk:

| Found | Risk |
|---|---|
| no copies | LOW |
| identical copies | MEDIUM |
| copies sharing 2+ terms and differing by one | HIGH |

Overall risk is the highest one. With `--base`, only findings that touch changed
lines affect the verdict, older ones are listed separately.

Reproducibility: no network, no timestamps in reports, sorted output,
LF line endings (`.gitattributes`), pinned dependencies.

## Acceptance cases

Phase 1 is done when all of these pass as tests. Cases 1, 2, 4-6, 8 and 9 pass on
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
| 9 | two runs on the same input | identical `report.json` |

Skip `node_modules`, virtual environments and build output by default.

## Phase 2: mutator

- works only on fragments from findings
- runs in a temporary copy, the original is never modified
- the untouched project must pass its tests twice before mutating
- fixed mutant order: drop a term, negate a term, swap `and` / `or`
- each mutant is `caught` or `survived`, with a timeout
- a surviving mutant raises the finding to HIGH
- no test command: phase 2 is skipped and the report says so

## Team

| Dev | Owns | Name |
|---|---|---|
| A | `model.py`, `normalize.py`, `detect.py` | |
| B | `parsing.py`, adapters: Python, then JavaScript | |
| C | `cli.py`, `config.py`, `source.py`, `risk.py`, then mutator | |
| D | reports, `examples/`, Docker, README, slides | |

Each owner writes tests for their modules. A joins C on the mutator.
The HTML report uses the Oleander palette (https://palette.vkarach.com/).

## Timeline

| Hours | Work | Checkpoint |
|---|---|---|
| 0-2 | contracts, project skeleton, examples | everyone can run tests |
| 2-8 | modules in parallel, Python only | duplicates found end to end in Python |
| 8-12 | JavaScript adapter, drift, `--base`, HTML report | all acceptance cases pass |
| 12-17 | phase 2 | mutator demo works or is dropped |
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
| similar but intentionally different rules reported as drift | show the difference, reviewer decides, thresholds in config |
| JavaScript adapter takes longer than planned | drop TypeScript, delay phase 2 |
| drift missed on very short rules | state the 2 shared terms limit in the report docs |

## Later ideas

- change experiment: AI proposes a new requirement and tests, saved as files and
  reviewed by a person, then the tool measures how many places must change
- GitHub Action

AI never changes the risk level. Its answers are saved to files, and the tool
works fully without it.
