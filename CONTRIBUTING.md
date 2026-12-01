# Contributing to ResolveAI

ResolveAI is developed task by task against the [development roadmap](docs/DEVELOPMENT_ROADMAP.md).
These conventions keep the history readable and the project honest.

## Task workflow

Every roadmap task (`P<phase>-T<n>`) follows the same steps:

1. **Explain** the task and its purpose.
2. **Identify** files to create or modify.
3. **Describe** the implementation approach.
4. **Implement** only that task.
5. **Test.** Run the relevant tests. A task is not done until they pass.
6. **Report** the results, including failures.
7. **Update documentation** if architecture or behaviour changed.
8. **Summarise** what is complete and what remains.

The next task starts only after the current one is reviewed and approved.

## Branches and pull requests

- `main` is always in a working state. No direct commits for task work.
- One branch per task: `<type>/p<phase>-t<n>-<short-description>`, e.g. `feat/p2-t3-auth-endpoints`.
- Each task is merged through a pull request that links its roadmap task ID and lists the tests run.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<optional scope>): <summary in imperative mood>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, `build`, `perf`, `ml` (model training/evaluation changes).

Examples: `feat(tickets): add status transition validation` · `ml(classifier): add Linear SVM comparison`.

## Honesty rules

- Never describe a planned feature as implemented. The README separates the two.
- Never commit fabricated test results or model metrics. Every reported number must be produced by a committed script.
- A rule-based component is never presented as a trained model.

## Security

- Never commit `.env` files, keys, tokens, passwords or real customer data. Only `.env.example` with placeholder values is committed.
- Datasets and trained model artifacts are not committed. They are downloaded or published as release assets.
- Report security issues privately to the repository owner rather than opening a public issue.

## Code style (applies once code exists)

- Python: Ruff (lint + format), mypy, pytest.
- TypeScript: ESLint, Prettier, `strict` mode, Vitest, Playwright.
- Editor settings are defined in `.editorconfig`.
