# Using ruledrift with an AI coding agent

## The loop

1. The agent writes or changes code.
2. It runs `ruledrift check . --base HEAD --format agent`.
3. Exit code 1: the agent reads the output, fixes every problem, and runs the same command again.
4. Exit code 0: the agent hands the code over.

`--base HEAD` judges only conditions the current change touched. Older findings are listed but do not block.

## Exit codes

| Code | Meaning | What the agent does |
|------|---------|---------------------|
| 0 | No problem at or above the limit | Hand the code over |
| 1 | Problems found (`BLOCKED`) | Fix them, run again |
| 2 | Check could not run, or some files could not be read | Stop and tell a person. This is not a pass |

## Paste into AGENTS.md or CLAUDE.md

```markdown
## ruledrift

After every code change, run:

    ruledrift check . --base HEAD --format agent

- Exit 1: fix every listed problem (use the `fix:` line), then run the same command again.
- Exit 2: stop and tell a person. Do not treat it as a pass.
- Never add ids to the ignore list yourself.
- Hand the code over only when the exit code is 0.
```

## Git pre-commit hook

Save as `.git/hooks/pre-commit` and run `chmod +x .git/hooks/pre-commit`:

```sh
#!/bin/sh
ruledrift check . --base HEAD --format agent || exit 1
```
