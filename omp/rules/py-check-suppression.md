---
description: "Fix Python lint and type errors instead of suppressing them"
condition:
  - '#\s*noqa'
  - '#\s*ruff\s*:\s*noqa'
  - '#\s*type:\s*ignore'
  - '#\s*pyright:\s*ignore'
  - '#\s*mypy:\s*ignore'
scope: "tool:edit(**/*.py), tool:write(**/*.py)"
repeatMode: always
---

Fix the lint or type error. Suppress only a wrong lint finding or a verified
stub gap, with the exact code and a reason on the affected line.

**Lint**

- For complexity codes (C901, PLR0911, PLR0912, PLR0913, PLR0915), split the
  function or introduce a parameter object. Do not suppress these codes in new
  code.
- If the finding is genuinely wrong for this line, use the exact code and a
  reason: `# noqa: S105 - fixed CI-only key`. Never a bare `# noqa` (PGH004) or
  a file-level `# ruff: noqa`.
- Never add the code to `ignore`/`per-file-ignores` in `pyproject.toml` to make
  one case pass.

**Types**

- Narrow the value, correct the annotation, or fix the declaration before
  suppressing an error.
- For a verified stub gap, use a coded ignore with a reason:
  `# type: ignore[attr-defined]  # stub omits X`. If Pyright is configured
  not to read `# type: ignore`, use `# pyright: ignore[<rule>]`.
- Remove ignores your change made unnecessary.
