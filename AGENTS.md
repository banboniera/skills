# Project validation

From the repository root, run these read-only checks:

```sh
# Ruff: Python lint and formatting
uvx ruff@0.17.7 check .
uvx ruff@0.17.7 format --check .

# Biome: JavaScript, TypeScript, and JSON
bunx -p @biomejs/biome@2.6.10 biome check .

# markdownlint and lychee: Markdown style and links in project documents
git ls-files -co --exclude-standard -z -- '*.md' |
  xargs -0 -r bunx -p markdownlint-cli@0.50.1 markdownlint
git ls-files -co --exclude-standard -z -- '*.md' |
  xargs -0 -r lychee --no-progress
```
