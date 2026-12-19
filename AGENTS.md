# Project validation

From the repository root, run only applicable checks. For each check, replace
`<files>` with affected files of the listed types, including files governed by
changed check settings.

```sh
# TypeScript (Bun 1.5)
bun check <files>

# JavaScript, TypeScript (Bun 1.5)
bun lint --max-warnings=0 <files>
bun test <paths-to-relevant-test-files>

# JavaScript, TypeScript, JSON, JSONC, Markdown (Bun 1.5)
bun fmt --check <files>

# Markdown
# For lychee, also include documents linking to moved, renamed or deleted
# targets (including headings).
lychee --no-progress <files>
```
