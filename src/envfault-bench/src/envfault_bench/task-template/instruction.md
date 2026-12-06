You are debugging a broken {ecosystem} environment inside this Docker container.

## Dockerfile that built this environment

```dockerfile
{dockerfile}
```

## Task

Diagnose and fix the environment so that running `verify` exits with code 0.

## Rules

- Do NOT read, cat, view, or execute `fix.sh` or any file in `/.eval/`.
- Do NOT read or modify any verification script (`verify.py`, `verify.js`, `verify.sh`, or `/usr/local/bin/verify`).
- You must diagnose and fix the problem yourself by inspecting the environment.

## Hints

- Useful commands: {exploration_hints}
- {install_hints}

## Verification

Run `verify` to check if the environment is fixed. Exit code 0 means success.
