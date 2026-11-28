// Fails when a file under src/ui/ imports a value from src/db/.
// Allowed: `import type` (erased at build time) and files listed in
// scripts/import-allowlist.txt.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const allow = new Set(
  readFileSync('scripts/import-allowlist.txt', 'utf8')
    .split('\n')
    .map((l) => l.replace(/#.*/, '').trim())
    .filter(Boolean),
)

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const p = join(dir, name)
    return statSync(p).isDirectory() ? walk(p) : /\.tsx?$/.test(p) ? [p] : []
  })

let failed = false
for (const file of walk('src/ui')) {
  if (allow.has(file)) continue
  for (const [i, line] of readFileSync(file, 'utf8').split('\n').entries()) {
    if (/^\s*import\s+type\b/.test(line)) continue
    if (/from\s+['"][^'"]*\/db(\/|['"])/.test(line)) {
      console.error(`${file}:${i + 1}: src/ui must not import values from src/db; call a function in src/api instead`)
      failed = true
    }
  }
}
process.exit(failed ? 1 : 0)
