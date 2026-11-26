# Trial reporting example
`history/seed.json` is committed test input. `history/output/` is where the local trial script writes generated JSON; keep test inputs visible to Git. `trial_report.py` is a local offline diagnostic; it uses no model or external service. Checks: `python3 -m unittest -q`.
