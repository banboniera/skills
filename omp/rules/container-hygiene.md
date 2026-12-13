---
condition:
  - ':latest\b'
  - 'chmod\s+(-R\s+)?0?777'
  - 'curl[^|\n]*\|\s*(sudo\s+)?(ba)?sh'
  - 'wget[^|\n]*\|\s*(sudo\s+)?(ba)?sh'
  - "--privileged"
  - 'privileged:\s*true'
  - 'network_mode:\s*host'
scope:
  "tool:edit(**/Dockerfile*), tool:write(**/Dockerfile*),
  tool:edit(**/docker-compose*.yml), tool:write(**/docker-compose*.yml),
  tool:edit(**/compose*.yml), tool:write(**/compose*.yml), tool:edit(**/*.sh),
  tool:write(**/*.sh), tool:edit(**/.github/workflows/**),
  tool:write(**/.github/workflows/**), tool:edit(**/nginx/**),
  tool:write(**/nginx/**)"
---

# Container safety

- Pin image versions, never `:latest`. In production, also pin digests.
- Set only required ownership and permissions, never 777.
- Verify checksums or signatures before running downloaded scripts.
  Never pipe downloads into a shell.
- Use specific capabilities and ports instead of privileged mode or host
  networking.
