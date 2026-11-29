# ruledrift fix: an AI repair loop

Mentors suggested: when RuleDrift blocks a patch, an AI model should try to fix it, rerun the check and
repeat until it passes, and stop and tell the user when it goes in circles.

## Principle

The verdict stays deterministic. The model only writes code; `ruledrift check` and the project tests
decide whether the fix is accepted. No LLM call ever decides PASS or BLOCKED.

## Loop

```
ruledrift fix <path> --provider NAME [--tries 3]

1. ruledrift check <path> --format agent      -> findings + short fix advice (already exists)
2. ask the model for a patch (unified diff) using: the advice, the files at every copy location,
   the test command
3. apply the patch in a scratch copy (git worktree / temp dir), never in place
4. run the project tests, then ruledrift check
5. PASSED and tests green  -> show the diff, write it only with --apply
   still BLOCKED           -> feed the new output back, go to 2
```

## Stop conditions

- `--tries` reached (default 3)
- the same finding id comes back twice in a row (the model is going in circles)
- the patch does not apply, or tests that passed before now fail
- on stop: print what was tried, the last finding and the last test failure; exit code 1

## Model

The task is narrow: the report already says which copies, where, what differs and how to fix it.
The model only turns that into a small edit, so it does not need to be strong.

- `--provider claude-cli | gemini-cli | codex-cli`: the user's own login, no key
- `--provider anthropic | openai | gemini | deepseek`: API key from the environment, never from a file
- the prompt is the `--format agent` output plus every file named in it; answers are whole files
- no local model: a small one on a 4 GB laptop GPU was too slow and too unreliable for a demo

## Demo

`examples/telecom_roaming/patch_b` -> `ruledrift fix` -> the rule is moved into one function
called from portal, api and batch -> tests green -> PASSED.

## Decided

1. `ruledrift fix PATH --provider NAME[:MODEL] [--tries 3] [--test CMD] [--apply]`
2. Whole files between `=== FILE: path ===` and `=== END ===`; only source files inside the copy are written
3. Tests: `--test`, else `test_command` from `experiment.toml`; a fix that breaks passing tests is rejected
4. Attempts are printed (verdict and tests per try); a fix log file is still open
