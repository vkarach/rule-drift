# RuleDrift - team plan

## Goal

A reproducible check for AI-generated code that finds one business rule (a condition)
defined in several places, shows where the copies already differ, rates the risk with
`file:line` evidence, and demonstrates what a single change leaves behind.

It serves two users: a reviewer who reads the report, and an AI agent that runs the
check on its own code and fixes the findings before handing the code over.

## Judging fit

| Points | Criterion | How we cover it |
|---|---|---|
| 40 | Risk assessment | single rule vs copies vs drifted copies, side-by-side `compare` |
| 30 | Reproducibility | static core, pinned versions, `--verify-repro` |
| 20 | Evidence | locations, snippets, differences, PASS/FAIL per path, unified diffs |
| 10 | Usability | one command, HTML report, agent output, SARIF for VS Code |

## Scope

In: duplicates, drift, risk, report, compare, AI agent loop, incremental cache,
change experiment (optional), AI advisor (bonus, after the experiment).

Not doing:

- general quality metrics (complexity, naming, style)
- a 0-100 score: its weights cannot be verified, we report measured numbers
- import/export resolution, call graphs, type inference
- matching rules across different languages

## Tech stack

- Python 3.12, `uv` with a lock file, `pytest`
- tree-sitter: `tree-sitter`, `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`
- Docker for a clean rerun

tree-sitter gives syntax trees only. The parsing API is the same for all languages,
node types differ per grammar, so each language needs its own adapter.
Exports and nesting need no special handling: adapters walk the whole tree of every file.

## Language order

| Order | Language | Required | When |
|---|---|---|---|
| 1 | Python | yes | stages 1-2 |
| 2 | JavaScript, the judges' examples use it | yes | starts in stage 2, complete in stage 3 |
| 3 | TypeScript | no | only if time remains |

`Fragment` is language-neutral from the first hour, so a new language is a new adapter.

## Pipeline

```
input -> cache -> parse -> adapters -> normalize -> detect -> impact -> risk -> report
         (unchanged files skip parse and adapters)  (Finding)
         experiment: patch one copy -> probe paths -> patch all copies -> probe and retest
```

## Layout

```
src/ruledrift/
  cli.py  config.py  model.py  rules.py  pipeline.py  source.py  cache.py  parsing.py
  adapters/    python.py  javascript.py
  normalize.py  detect.py  risk.py  hints.py
  report/      json_report.py  text_report.py, later html, sarif, compare, agent
  experiment/
tests/         smoke tests, fixtures/ with sample fragments and a sample report.json
examples/      demo projects for the acceptance cases
```

## Contracts

Defined in `model.py` first. Everyone codes against them. All of them are
JSON-serializable.

**Fragment** (adapters -> normalize, stored in the cache)

| Field | Meaning |
|---|---|
| `language` | `python`, `javascript`, `typescript` |
| `loc` | `Location`: `file` (relative to the project, forward slashes), `start_line`, `end_line` |
| `text` | source text of the condition, shown in reports |
| `span` | source range of the condition used for patching, the last one for merged guards |
| `form` | `accept` or `reject` |
| `symbol` | enclosing function or key, may be empty |
| `tree` | language-neutral condition tree with name placeholders |
| `bindings` | local name behind each placeholder |

**Finding** (detect -> risk -> report)

| Field | Meaning |
|---|---|
| `id` | stable hash of the sorted set of normalized forms in the group |
| `rule` | id from `rules.py`: `RD001` duplicate, `RD002` drift, `RD003` patch adds a copy |
| `risk` | `LOW`, `MEDIUM`, `HIGH` |
| `locations` | fragments in the group |
| `difference` | terms or comparisons that differ between copies |
| `edits_required` | places to change when the rule changes |
| `hint` | one-line suggestion built from the finding |
| `ignored` | `id` is in the config ignore list |
| `introduced_by_patch` | set only with `--base` |

**Report** (`report.json`, source for HTML, SARIF and agent output): tool version,
config hash, input hash, overall risk, findings, files skipped or partially parsed,
paths that could not be read,
experiment result (target, added attribute, edits required, both unified diffs,
results per path and of the existing tests).

**CLI**

```
ruledrift check <path> [--base <rev>] [--format text|agent] [--no-cache] [--experiment] [--verify-repro] [--config <file>] [--out <dir>]
ruledrift compare <path_a> <path_b> [--experiment] [--verify-repro] [--out <dir>]
```

- `compare` writes one side-by-side report: risk, copies, edits required, experiment results
- `--experiment` runs project code, so it never runs by default
- `--verify-repro` runs twice without the cache, compares `report.json` and prints its
  SHA-256, also shown in HTML
- exit code of `check`: `0` below the threshold, `1` at or above it, `2` tool error or hash mismatch
- a file or folder that cannot be read does not stop the check: the rest is analysed,
  every such path is listed and the exit code is `2`
- exit code of `compare`: `0`, or `2` on tool error or hash mismatch

**Config** (`ruledrift.toml`): include and exclude patterns, minimum terms,
failing risk level (default `MEDIUM`), ignored finding ids. With `--base` the file is read from the
base revision and a changed file is reported; `--config` is used as given.

## Rules

Normalization:

- local variable and parameter names do not matter
- attribute names, called function names and literals do matter
- order of `and` / `or` operands does not matter
- double negation and De Morgan forms are equal
- consecutive guard `if`s with the same outcome are merged into one condition (adapters)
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

Overall risk is the highest one among findings that are not ignored. With `--base`,
only findings that touch changed lines affect the verdict, older ones are listed
separately.

Reproducibility: no network, no timestamps or durations in reports, sorted output,
LF line endings (`.gitattributes`), pinned dependencies.

Skip `node_modules`, virtual environments, build output, reports and the cache by default.

## Incremental analysis

- cached per file: path and SHA-256 of its content -> its fragments and parse status
- the whole cache is dropped when the tool version, a grammar version or the config changes
- only parsing and adapters are skipped; grouping, drift and risk always run over all
  fragments, because a changed file can copy a rule from an unchanged one
- plain JSON, so reading it never runs code
- kept in the user cache folder (or `RULEDRIFT_CACHE_DIR`), one folder per checked project; a cache
  inside the checked folder is never read, because the author of the code could forge it
- a damaged entry is ignored and the file is parsed again
- the report is byte-identical with and without the cache, cache statistics go to stderr

## Use by an AI agent

```
agent writes code -> ruledrift check . --base HEAD --format agent
  exit 1 -> agent reads findings and hints -> fixes -> runs again
  exit 0 -> agent hands the code over
```

- `--base` includes uncommitted and untracked files, and the whole project is scanned,
  so a new copy of an old rule is found
- `--format agent` prints compact text: risk, locations, difference, hint, finding id
- hints are templates filled from the finding: the tool calls no AI and stays reproducible
- an intentional copy goes to the ignore list; a person adds it, not the agent
- `docs/agent-integration.md` ships an instruction snippet and a hook example

## Team

| Dev | Owns | Name |
|---|---|---|
| A | `model.py`, `normalize.py`, `detect.py`, `hints.py` | Oleksii Pometun ([GrammyModer-sk](https://github.com/GrammyModer-sk)) |
| B | `parsing.py`, adapters, demo projects for the experiment | [CkorTTuk](https://github.com/CkorTTuk) |
| C | `cli.py`, `config.py`, `rules.py`, `pipeline.py`, `source.py`, `cache.py`, `risk.py`, Docker | [vkarach](https://github.com/vkarach) |
| D | reports, compare view, agent output, `examples/`, README, slides | [vsevolod-kutinov](https://github.com/vsevolod-kutinov) |

Each owner writes tests for their modules.
The HTML report uses the Oleander palette (https://palette.vkarach.com/).

## Stages

Every stage ends with a result that can be shown. Hours are estimates, revisit them
after stage 1.

| Stage | About | Result |
|---|---|---|
| 0. Skeleton | 1 h | the command runs and writes an empty report |
| 1. Copies | 3 h | patch B is MEDIUM with 3 locations, patch A is LOW (Python) |
| 2. Drift | 3 h | a label in 2 copies of 3 is HIGH, `compare` and `--verify-repro` work |
| 3. Agent and the rest | 3 h | all acceptance cases pass, slides' patches work as they are |
| 4. Experiment, optional | up to 4 h | PASS/FAIL table for patch A and B |
| 5. Submission | last 5 h | rerun on another laptop, README, slides, two rehearsals |

### Always have work

- A tests on hand-written fragments, C on stub steps, D on a sample `report.json`:
  nobody waits for another module
- done with your tasks of a stage: take your own next stage tasks, do not wait for others
- blocked or ahead of your queue: take the top free item of the spare queue

### Stage 0, together

Project skeleton, `model.py`, Python versions of patch A and B in `examples/`, sample
fragments and a sample `report.json`. Done when everyone can run the tests.

### Stage 1

| ID | Dev | Task | Done when |
|---|---|---|---|
| A1 | A | normalization of names, operand order, De Morgan | case 4 |
| A2 | A | grouping duplicates | cases 2, 5 |
| B1 | B | file parsing, syntax errors | case 8 |
| B2 | B | Python conditions into fragments | case 6 |
| C1 | C | `check` command, config, file discovery, pipeline | patch B runs end to end |
| C2 | C | risk and exit codes | cases 1, 2 |
| D1 | D | `report.json` and text output | locations are printed |
| D2 | D | basic HTML report, confirm that `jscpd` misses patch B | report opens in a browser |

### Stage 2

| ID | Dev | Task | Done when |
|---|---|---|---|
| A3 | A | drift: extra term | case 3 |
| A4 | A | drift: comparison, existence checks | cases 11, 13 |
| B3 | B | Python guard `if`s and reject forms | case 10 |
| B4 | B | JavaScript conditions and arrow functions | patch B in JavaScript gives 3 fragments |
| C3 | C | `--base` with uncommitted and untracked files | case 7 |
| C4 | C | `--verify-repro` | case 9 |
| D3 | D | `compare` report | case 12 |
| D4 | D | JavaScript patch A and B from the slides | both are in `examples/` |

### Stage 3

| ID | Dev | Task | Done when |
|---|---|---|---|
| A5 | A | hints | every finding has one |
| A6 | A | ignore list | case 17 |
| A7 | A | false positives on a real project | found ones fixed or documented |
| B5 | B | JavaScript guards and the remaining cases | cases 1-5, 7-17 pass on JavaScript |
| C5 | C | incremental cache | cases 14, 15 |
| C6 | C | Docker | clean rerun gives the same report |
| D5 | D | agent output and integration guide | case 16 |
| D6 | D | SARIF | findings show in VS Code |

### Stage 4, optional

Starts only if stage 3 is closed at least 10 hours before the deadline.

| ID | Dev | Task |
|---|---|---|
| X1 | A | patcher and unified diffs |
| X2 | C | runs in a temporary copy, timeouts |
| X3 | B | probes and a second realistic demo project |
| X4 | D | experiment section in the report |

### Spare queue

1. run the tool on a public AI-generated project and record false positives
2. second realistic demo project
3. edge case tests for another owner's module
4. README sections: setup, rules, limits
5. slides draft
6. TypeScript adapter, only after stage 3

### When late

Cut in this order: TypeScript, experiment, SARIF, cache. Feature freeze starts
5 hours before the deadline. Sleep in shifts.

## Acceptance cases

The stage column says when a case passes on Python. By the end of stage 3 all cases
except 6 also pass on JavaScript.

| # | Stage | Input | Expected |
|---|---|---|---|
| 1 | 1 | one `canDispatch` used by 3 paths (slides, patch A) | LOW |
| 2 | 1 | same rule written 3 times (slides, patch B) | MEDIUM, 3 locations |
| 3 | 2 | `label` added to 2 copies of 3 | HIGH, shows the missing term |
| 4 | 1 | copies with renamed variables and reordered terms | one group |
| 5 | 1 | `ready && !hold` and `ready && hold` | not grouped, LOW |
| 6 | 1 | Python registration check repeated for web and mobile | MEDIUM, 2 locations |
| 7 | 2 | patch that adds one more copy, with `--base` | marked as introduced |
| 8 | 1 | file with a syntax error | analysis continues, file reported |
| 9 | 2 | `--verify-repro` on the same input | identical `report.json`, SHA-256 printed |
| 10 | 2 | two guard `if`s and `ready && !hold` | one group, MEDIUM |
| 11 | 2 | `paid && amount > 0` and `paid && amount >= 1` | HIGH, shows the comparison |
| 12 | 2 | `compare` patch A and patch B | LOW with no copies vs MEDIUM with 3 copies and 3 edits |
| 13 | 2 | `user && user.active` repeated twice | not reported, LOW |
| 14 | 3 | second run on unchanged input | identical `report.json`, no file parsed again |
| 15 | 3 | one file changed after a cached run | only that file parsed, report equals a `--no-cache` run |
| 16 | 3 | new untracked file copying a rule, `--base HEAD --format agent` | exit 1, hint names the existing location |
| 17 | 3 | finding id in the ignore list | listed as ignored, exit 0 |

## Change experiment (stage 4)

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

## Workflow

- `main` always runs
- one short branch per task, merged through a pull request
- changes to `model.py` are announced to the whole team

## Risks

| Risk | Response |
|---|---|
| intentionally different rules reported as drift | show the difference, reviewer decides, ignore list and thresholds in config |
| JavaScript adapter takes longer than planned | follow the cut order |
| drift missed on very short rules | state the term limits in the report docs |
| experiment needs probes the tool cannot invent | demo ships them, the static report works without them |
| stale cache changes a result | keyed by content and versions, case 15, `--verify-repro` skips it |

## Later ideas

- duplicated statement blocks, beyond conditions
- mutator: break a found copy and check whether existing tests notice
- Z3: formal equivalence and counterexamples, needs a new dependency, translation
  of trees into formulas and type assumptions the syntax does not give
- GitHub Action
- MCP server for agents

AI never changes the risk level. Its answers and drafted experiment inputs are
saved to files, and the tool works fully without it.
