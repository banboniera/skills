- Never push to `main`; open a pull request.
- Ask the user before restarting or recreating `db-test`: its data lives on
  tmpfs, so a restart wipes every test database.
