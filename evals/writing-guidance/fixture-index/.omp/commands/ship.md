---
description: Tag a release and deploy it to staging
argument-hint: <version>
---

Release version $1. If no version was given, ask for it and stop.

1. Check that `CHANGELOG.md` has a `## $1` section; if not, report that and stop.
2. Tag the current commit `v$1` and push the tag.
3. Deploy the tagged commit to staging following `skill://deploy-staging`.
4. Report the tag and the deploy result.
