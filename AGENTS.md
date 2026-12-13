# Project validation

From the repository root, run only applicable checks. Replace `<files>`
with affected files of that type. Include files governed by changed check
settings and, for lychee, documents linking to moved, renamed or deleted
targets (including headings).

```sh
# Python
uvx ruff@0.17.7 check <files>
uvx ruff@0.17.7 format --check <files>

# JavaScript, TypeScript, JSON
bunx -p @biomejs/biome@2.6.10 biome check <files>

# Markdown
bunx -p markdownlint-cli@0.50.1 markdownlint <files>
lychee --no-progress <files>
```
