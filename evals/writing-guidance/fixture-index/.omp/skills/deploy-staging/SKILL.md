---
name: deploy-staging
description: Use when deploying the API, rolling back a deploy, or checking what is deployed.
---

# Deploy

Goal: the requested commit serves traffic in the target environment and its
health check passes, or the previous release is restored.

1. `make deploy env=<staging|production> ref=<commit>`; production also needs
   `confirm=yes` and a green staging deploy of the same commit.
2. Wait for `make health env=<env>` to report `ok` (at most 5 minutes).
3. Health not `ok` after 5 minutes: `make rollback env=<env>` and report the
   failing check's output.
4. Report the environment, commit and health output.
