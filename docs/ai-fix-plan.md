# ruledrift fix: an AI repair loop (draft for discussion)

Mentors suggested: when RuleDrift blocks a patch, an AI model should try to fix it, rerun the check and
repeat until it passes, and stop and tell the user when it goes in circles.

## Principle

The verdict stays deterministic. The model only writes code; `ruledrift check` and the project tests
decide whether the fix is accepted. No LLM call ever decides PASS or BLOCKED.

## Loop

```
ruledrift fix <path> [--model ...] [--max-tries 3]

1. ruledrift check <path> --format agent      -> findings + short fix advice (already exists)
2. ask the model for a patch (unified diff) using: the advice, the files at every copy location,
   the test command
3. apply the patch in a scratch copy (git worktree / temp dir), never in place
4. run the project tests, then ruledrift check
5. PASSED and tests green  -> show the diff, write it only with --apply
   still BLOCKED           -> feed the new output back, go to 2
```

## Stop conditions

- `--max-tries` reached (default 3)
- the same finding id comes back twice in a row (the model is going in circles)
- the patch does not apply, or tests that passed before now fail
- on stop: print what was tried, the last finding and the last test failure; exit code 1

## Model

- default: an OpenAI-compatible endpoint (PERUN models we already measured, e.g. gpt-oss-120b);
  key from the environment, never in the repo or the report
- local option: Ollama (e.g. qwen2.5-coder) through the same OpenAI-compatible API, one setting
- no fine-tuning: the `--format agent` advice plus the copy locations is the whole prompt

## Demo

`examples/telecom_roaming/patch_b` -> `ruledrift fix` -> the rule is moved into one function
called from portal, api and batch -> tests green -> PASSED.

## Open questions for the team

1. Command name and flags: `ruledrift fix`, `--apply`, `--max-tries`, `--model`?
2. Patch format from the model: unified diff, or whole files for the touched functions?
3. Do we run project tests ourselves (which command, from config?) or only `ruledrift check`?
4. Record every attempt in report.json / a separate fix-log.json for the jury?
5. Which local model is good enough on our laptops (VRAM)?
