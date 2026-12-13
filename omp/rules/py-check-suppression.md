---
condition:
  - '#\s*noqa'
  - '#\s*ruff\s*:\s*noqa'
  - '#\s*type:\s*ignore'
  - '#\s*pyright:\s*ignore'
  - '#\s*mypy:\s*ignore'
scope: "tool:edit(**/*.py), tool:write(**/*.py)"
repeatMode: always
---

# Python check exceptions

Never use blanket, file-level or config ignores for one case.

- In new code, split functions or group parameters instead of suppressing
  C901, PLR0911, PLR0912, PLR0913 or PLR0915.
- Fix lint errors. Suppress only false positives, with an inline code and
  reason: `# noqa: S105 - fixed CI-only key`.
- Narrow types or fix annotations or declarations first. Only verified stub
  gaps justify a coded inline ignore with a reason:
  `# type: ignore[attr-defined]  # stub omits X`.
  If Pyright ignores it, use `# pyright: ignore[<rule>]` with a reason.

Remove ignores your fix made obsolete.
