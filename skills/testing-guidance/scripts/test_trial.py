import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import common
import evalfile
import state
import trial
import trial_sessions
import workspace
from common import cost_cap, eval_env_hash, git, usd
from probes import query_verdict
from test_sandbox import SANDBOX
from test_support import write


def pinned(options: tuple[str, ...]) -> list[str]:
    """The run options an approved plan pins (access and the session cap), to approve them."""
    kept, rest = [], list(options)
    while rest:
        option = rest.pop(0)
        if option == "--hide-references":
            kept.append(option)
        elif option in ("--max-cost", "--sandbox-ro") and rest:
            kept += [option, rest.pop(0)]
    return kept


class RunCLI(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.agent = self.root / "agent"
        self.repo = self.root / "repo"
        self.target = write(self.repo / ".omp/commands/example.md", "Example")
        git(self.repo, "init", "-q")
        workspace.commit_all(self.repo, "target")
        self.out = self.root / "output/iteration-1"
        self.evals = self.root / "evals.json"
        env = f"#!{sys.executable}\n"
        omp = write(
            self.root / "bin/omp",
            env  # noqa: S608 - This string is the fake omp program, not a SQL query.
            + """\
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

if sys.argv[1:3] == ["auth-gateway", "stdio"]:
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        model = {"provider": "p", "id": "test", "maxTokens": 4000,
                 "cost": {"input": 1, "output": 10, "cacheWrite": 1}}
        print(json.dumps({"id": json.loads(line)["id"], "status": 200, "body": {"models": [model]}}), flush=True)
elif sys.argv[1] == "config":
    print('{"value": null}')
elif sys.argv[1] == "ttsr":
    print('[{"name": "example", "path": "/wrong/example.md"}]')
elif sys.argv[1] == "skill":
    configs = os.environ.get("PI_CONFIG_FILES")
    overlay = json.loads(Path(configs.split(os.pathsep)[-1]).read_text()) if configs else {}
    directories = overlay.get("skills", {}).get("customDirectories", [])
    if not configs:  # the sandbox's skill-list check: the agent directory's own skills
        directories = [Path(os.environ["PI_CODING_AGENT_DIR"]) / "skills"]
    else:  # project skills, as omp loads them from the session's directory
        directories = [*directories, Path.cwd() / ".omp/skills"]
    skills = []
    if not os.getenv("DROP_SKILL"):
        for directory in directories:
            skills.extend({"name": p.parent.name, "filePath": str(p)} for p in Path(directory).glob("*/SKILL.md"))
    print(json.dumps({"skills": skills}))
elif "--mode" in sys.argv and sys.argv[sys.argv.index("--mode") + 1] == "rpc":
    request = json.load(sys.stdin)
    capture = Path(sys.argv[sys.argv.index("--session-dir") + 1])
    if os.getenv("WRONG_CAPTURE"):
        capture = Path(os.environ["PI_CODING_AGENT_DIR"]) / "sessions"
    tools = sys.argv[sys.argv.index("--tools") + 1].split(",") if "--tools" in sys.argv else ["read", "bash"]
    tools += os.getenv("EXTRA_TOOLS", "").split()
    print(json.dumps({"id": request["id"], "type": "response", "command": request["type"],
                      "success": True, "data": {"sessionFile": str(capture / "trial.jsonl"), "model": {"id": "test"},
                                                "dumpTools": [{"name": t} for t in tools]}}))
else:
    prompt = sys.argv[-1]
    session = Path(sys.argv[sys.argv.index("--session-dir") + 1])
    session.mkdir(parents=True, exist_ok=True)
    assistant = {"role": "assistant", "provider": "p", "model": "alternate" if "alternate" in prompt else "test",
                 "content": []}
    if os.getenv("COST"):  # what the provider bills for the session
        assistant["usage"] = {"cost": {"total": float(os.environ["COST"])}}
    messages = [assistant]
    if prompt.startswith("probe") and os.getenv("PROBE_AFTER"):  # ends once the cases' index exists
        index = Path(os.environ["PROBE_AFTER"])
        POLL_SECONDS, POLLS = 0.05, 1200  # a failsafe: a loaded machine runs the cases slowly
        for _ in range(POLLS):
            if index.exists():
                break
            time.sleep(POLL_SECONDS)
        Path(f"{index}.seen").write_text(index.read_text() if index.exists() else "missing")
    if prompt.startswith("probe") and os.getenv("PROBE_TOUCH"):  # another session's edit
        Path(os.environ["PROBE_TOUCH"]).write_text("edited while probes ran")
    if prompt.startswith("probe"):
        scheme = "rule" if "wrong-scheme" in prompt else "skill"
        assistant["content"].append({"type": "toolCall", "name": "read", "id": "read-1",
                                     "arguments": {"path": f"{scheme}://example"}})
        messages.append({"role": "toolResult", "toolCallId": "read-1", "isError": "failed" in prompt})
    (session / "main.jsonl").write_text("".join(json.dumps({"type": "message", "message": m}) + "\\n" for m in messages))
    if prompt.startswith("probe"):
        if os.getenv("ARGV_LOG"):
            with open(os.environ["ARGV_LOG"], "a") as log:
                log.write(json.dumps(sys.argv) + "\\n")
        for message in messages:
            print(json.dumps({"type": "message_end", "message": message}), flush=True)
        sys.exit(0)
    if os.getenv("MOVE_HEAD"):
        subprocess.run(["git", "-c", "user.email=trial@omp", "-c", "user.name=trial", "commit",
                        "--allow-empty", "-qm", "agent commit"], check=True)
    if os.getenv("STAGE"):
        Path("tracked").write_text("staged\\n")
        subprocess.run(["git", "add", "tracked"], check=True)
    overlay = Path(os.environ["PI_CONFIG_FILES"].split(os.pathsep)[-1])
    for tool in os.getenv("CALL_STAND_INS", "").split():  # the agent tries a refused command
        subprocess.run([tool, "pr", "list"], check=False, capture_output=True)
    observed = {k: os.getenv(k) for k in ("TOP", "LOCAL", "SHARED")}
    observed["lsp"] = json.loads(overlay.read_text()).get("lsp")
    deploy = Path(os.environ.get("PI_CODING_AGENT_DIR", ".")) / "commands/deploy.md"
    if deploy.is_file():  # the command the frozen-guidance test edits mid-run
        observed["deploy"] = deploy.read_text()
    if context := os.getenv("TEST_CONTEXT"):
        path = Path(context)
        observed["context"] = path.read_text().strip() if path.is_file() else None
    Path("tracked").write_text(json.dumps(observed) + "\\n")
    Path("untracked").write_text("new file")
    if os.getenv("TOUCH_IGNORED"):  # gitignored files: changed, created as build output, deleted
        Path(".env").write_text("changed by the agent\\n")
        Path("target").mkdir(exist_ok=True)
        Path("target/out").write_text("build output\\n")
        Path("gone.local").unlink()
    if os.getenv("TEST_PROFILE"):
        profile = Path(os.environ["PI_CODING_AGENT_DIR"])
        assert profile.stat().st_mode & 0o777 == 0o700
        assert (profile / "sessions/sample.jsonl").is_file()
        assert not (profile / "sessions/canary.jsonl").exists()
        assert (profile / "config.yml").read_text() == "original config"
        (profile / "config.yml").write_text("changed config")
        with sqlite3.connect(profile / "agent.db") as conn:
            assert list(conn.execute("SELECT item FROM fixture")) == [("original auth",)]
            conn.execute("INSERT INTO fixture VALUES ('new auth')")
        (profile / "extensions/example.ts").write_text("changed extension")
        Path("profile_path").write_text(str(profile))
""",
        )
        omp.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{omp.parent}{os.pathsep}{os.environ['PATH']}",
            "PI_CODING_AGENT_DIR": str(self.agent),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            # outside the eval set's directory, which checks reading it hash whole
            "XDG_STATE_HOME": self.state_home(),
        }
        self.plan: int | None = None  # the newest plan approve recorded
        self.batches: dict[Path, str] = {}  # registered held-out files and their ids
        for name in ("OMP_TRIAL", "OMP_PROFILE", "PI_PROFILE"):
            self.env.pop(name, None)

    def state_home(self) -> str:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        return home.name

    def state_db(self) -> Path:
        return Path(self.env["XDG_STATE_HOME"]) / "omp-trials/trials.db"

    def register(self) -> subprocess.CompletedProcess:
        res = subprocess.run(
            [sys.executable, trial.__file__, "register", "--evals", str(self.evals)],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        if batch := re.search(r"registered batch (\w+)", res.stdout):
            self.batches[self.evals.resolve()] = batch[1]
        return res

    def cli(
        self,
        data: dict,
        *options: str,
        command: str = "run",
        out: Path | None = None,
        arms: tuple[str, ...] = ("with",),
        model: str | None = "p/test",
    ) -> subprocess.CompletedProcess:
        """Write the eval file and run trial.py; a paid run or triggers is approved first,
        as it asks, with the access and cap settings it uses (run_trial runs one
        unapproved); a held-out batch is registered first."""
        self.write_evals(data)
        if data.get("heldout") is True and self.evals.resolve() not in self.batches:
            self.register()
            self.write_evals(data)
        if model and "--dry-run" not in options:
            default = ("without", "with") if command == "run" else ("with",)
            self.approve(*pinned(options), arms=arms or default, model=model)
        return self.run_trial(
            *options, command=command, out=out, arms=arms, model=model
        )

    def run_trial(
        self,
        *options: str,
        command: str = "run",
        out: Path | None = None,
        arms: tuple[str, ...] = ("with",),
        model: str | None = "p/test",
    ) -> subprocess.CompletedProcess:
        """trial.py on the eval file as it is; `options` override the defaults."""
        return subprocess.run(
            [
                sys.executable,
                trial.__file__,
                command,
                "--target",
                str(self.target),
                "--evals",
                str(self.evals),
                "--out",
                str(out or self.out),
                "--reps",
                "1",
                *(("--model", model) if model else ()),
                *(part for arm in arms for part in ("--arm", arm)),
                *(("--no-sandbox",) if command in ("run", "triggers") else ()),
                *(
                    ("--plan", str(self.plan))
                    if self.plan is not None
                    and command in ("run", "triggers")
                    and "--plan" not in options
                    else ()
                ),
                *options,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def approve(
        self,
        *options: str,
        arms: tuple[str, ...] = ("with",),
        model: str = "p/test",
        answer: str | None = "yes, run it",
    ) -> subprocess.CompletedProcess:
        """`approve` the eval file as it is now, 1 rep and iteration within $3, for runs
        without the sandbox, unless `options` override them: the preview, then, with an
        `answer`, the recording of its receipt (self.plan); one result with both outputs.
        A file it refuses stays unapproved; with `answer` None, approve only previews."""
        command = [
            sys.executable,
            trial.__file__,
            "approve",
            *("--target", str(self.target), "--evals", str(self.evals)),
            *("--model", model, "--reps", "1", "--budget", "3"),
            *("--iterations", "1", "--goal", "does it help", "--no-sandbox"),
            *(part for arm in arms for part in ("--arm", arm)),
            *options,
        ]
        preview = subprocess.run(
            command, env=self.env, capture_output=True, text=True, check=False
        )
        receipt = re.search(r"^Receipt: (\S+)$", preview.stdout, re.MULTILINE)
        if answer is None or receipt is None:
            return preview
        recorded = subprocess.run(
            [*command, "--receipt", receipt[1], "--answer", answer],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        if plan := re.search(r"approved: plan (\d+)", recorded.stdout):
            self.plan = int(plan[1])
        return subprocess.CompletedProcess(
            recorded.args,
            recorded.returncode,
            preview.stdout + recorded.stdout,
            preview.stderr + recorded.stderr,
        )

    def write_evals(self, data: dict) -> None:
        """Evals with neither `checks` nor `expectations` get a passing check: the runner refuses unscored evals."""
        if isinstance(data.get("evals"), list):
            data = {
                **data,
                "evals": [
                    e
                    if not isinstance(e, dict) or "checks" in e or "expectations" in e
                    else {**e, "checks": [{"name": "ok", "run": "true"}]}
                    for e in data["evals"]
                ],
            }
        if (batch := self.batches.get(self.evals.resolve())) and "batch" not in data:
            data = {"batch": batch, **data}
        self.evals.parent.mkdir(parents=True, exist_ok=True)
        self.evals.write_text(json.dumps(data))

    def recheck(self, data: dict) -> subprocess.CompletedProcess:
        self.write_evals(data)
        return subprocess.run(
            [
                sys.executable,
                trial.__file__,
                "recheck",
                str(self.out),
                "--evals",
                str(self.evals),
                "--no-sandbox",
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def tool(self, script: str, *args: str) -> subprocess.CompletedProcess:
        """Another script beside trial.py (report.py), or a trial.py subcommand."""
        path = Path(trial.__file__).with_name(script)
        return subprocess.run(
            [sys.executable, str(path), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_reports_feed_history_per_invocation_and_ledger_shows_spend(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go", "env": {"COST": "0.5"}}]}
        for out in (self.out, self.out.parent / "iteration-2"):
            cap = ("--max-cost", "1")
            res = (
                self.cli(data, *cap, out=out)
                if out == self.out
                else self.run_trial(*cap, out=out)
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            report = self.tool("report.py", str(out))
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
        history = self.tool("trial.py", "history", "--plan", str(self.plan))
        self.assertIn("| case | arm | iteration-1 | iteration-2 |", history.stdout)
        self.assertIn("| one | with | 1/1 | 1/1 |", history.stdout)
        ledger = self.tool("trial.py", "ledger", "--evals", str(self.evals))
        self.assertIn(
            "settled $1.0, reserved $0 by 0 unsettled sessions", ledger.stdout
        )
        self.assertIn("left $2.0", ledger.stdout)
        self.assertIn("answer: yes, run it", ledger.stdout)
        self.assertEqual(self.recheck(data).returncode, 0)
        history = self.tool("trial.py", "history", "--plan", str(self.plan))
        self.assertIn(
            "| case | arm | iteration-2 |", history.stdout, "stale rows dropped"
        )

    def test_a_report_without_the_database_still_writes_its_files(self) -> None:
        res = self.cli({"evals": [{"id": "one", "prompt": "go"}]})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.state_db().unlink()
        report = self.tool("report.py", str(self.out))
        self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
        self.assertIn("summary rows not written", report.stderr)
        self.assertTrue((self.out / "benchmark.md").exists())
        self.assertFalse(self.state_db().exists(), "a report never recreates it")

    def test_free_commands_create_no_database(self) -> None:
        for args in (("ledger",), ("history", "--plan", "1")):
            res = self.tool("trial.py", *args)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("no trials.db at", res.stdout)
        self.assertFalse(self.state_db().exists())

    def test_a_rechecked_run_leaves_the_plans_history(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        data["evals"][0]["checks"] = [{"name": "ok", "run": "test -f seed"}]
        self.assertEqual(self.recheck(data).returncode, 0)
        report = self.tool("report.py", str(self.out))
        self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
        self.assertTrue((self.out / "benchmark.md").exists(), "the files stand")
        self.assertIn(
            "rechecked: its scores are not the approved criteria", report.stderr
        )
        history = self.tool("trial.py", "history", "--plan", str(self.plan))
        self.assertIn("no reported runs yet", history.stdout)

    def test_triggers_fit_a_plan_with_a_lower_case_cap(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {"triggers": [{"query": "probe success", "should_trigger": True}]}
        self.write_evals(data)
        self.assertEqual(self.approve("--max-cost", "0.5").returncode, 0)
        res = self.run_trial(command="triggers")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_register_retries_with_the_id_it_gave(self) -> None:
        data = self.batch(1)
        self.write_evals(data)
        self.evals.parent.chmod(
            0o555
        )  # the publish fails after the database recorded it
        try:
            failed = self.register()
        finally:
            self.evals.parent.chmod(0o755)
        self.assertNotEqual(failed.returncode, 0)
        retried = self.register()
        self.assertEqual(retried.returncode, 0, retried.stdout + retried.stderr)
        self.assertEqual(
            json.loads(self.evals.read_text())["batch"],
            self.batches[self.evals.resolve()],
        )

    def test_an_eval_key_survives_spaces_in_the_repository_path(self) -> None:
        repo = self.root / "My Project"
        evals = write(repo / "evals/x/evals.json", "{}")
        git(repo, "init", "-q")
        self.assertTrue(trial.eval_key(evals).endswith(":evals/x/evals.json"))

    def test_ledger_shows_one_plan(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        self.write_evals(data)
        self.approve()
        first = self.plan
        self.approve("--budget", "5")
        ledger = self.tool("trial.py", "ledger", "--plan", str(first))
        self.assertEqual(ledger.returncode, 0, ledger.stderr)
        self.assertIn(f"plan {first} (superseded)", ledger.stdout)
        self.assertNotIn(f"plan {self.plan}:", ledger.stdout)

    def test_a_preview_hashes_the_cases_it_shows(self) -> None:
        self.write_evals({"evals": [{"id": "one", "prompt": "go"}]})
        edited = json.dumps({"evals": [{"id": "one", "prompt": "changed", "checks": [
            {"name": "ok", "run": "true"}]}]})  # fmt: skip
        real = evalfile.criteria_id

        def edit_then_hash(path: Path, data: dict) -> str:
            path.write_text(
                edited
            )  # another session edits between the read and the hash
            return real(path, data)

        args = trial.cli().parse_args([
            "approve", "--target", str(self.target), "--evals", str(self.evals),
            "--model", "p/m", "--arm", "with", "--reps", "1", "--iterations", "1",
            "--budget", "1", "--goal", "g",
        ])  # fmt: skip
        with (
            patch.object(evalfile, "criteria_id", edit_then_hash),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as refused,
        ):
            trial.cmd_approve(args)
        self.assertIn("changed while the plan was shown", str(refused.exception))

    def test_only_held_out_batches_carry_a_batch_id(self) -> None:
        self.write_evals({"evals": [{"id": "one", "prompt": "go"}]})
        res = self.register()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("is not a held-out batch", res.stderr)
        res = self.cli(
            {"batch": "x", "evals": [{"id": "one", "prompt": "go"}]}, "--dry-run"
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("batch is the id `trial.py register` writes", res.stderr)

    def test_paid_run_and_triggers_require_a_model(self) -> None:
        for command in ("run", "triggers"):
            with self.subTest(command=command):
                res = self.cli({}, command=command, model=None)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("require --model", res.stderr)
                self.assertFalse(self.out.exists())

    def test_triggers_count_only_successful_reads_of_the_right_kind(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {
                "triggers": [
                    {
                        "query": f"probe {mode}",
                        "should_trigger": mode.startswith("success"),
                    }
                    for mode in (
                        "failed",
                        "wrong-scheme",
                        "success",
                        "success alternate",
                    )
                ]
            },
            "--jobs",
            "1",
            command="triggers",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers/with/triggers.json").read_text())
        self.assertEqual(report["arm"], "with")
        rows = report["queries"]
        self.assertEqual(
            [row["verdict"] for row in rows],
            ["unloaded", "unloaded", "loaded", "loaded"],
        )
        self.assertEqual(
            [row["probes"][0]["models"] for row in rows],
            [["p/test"]] * 3 + [["p/alternate"]],
        )
        self.assertNotIn("METRIC trigger_accuracy", res.stdout)
        self.assertIn("mixed/unknown models", res.stdout)
        self.assertIn(
            "Should load: 2/2 loaded, 0 inconclusive; near misses: 2/2 stayed unloaded, 0 inconclusive",
            res.stdout,
        )
        self.assertIn("2 composition gaps (listed by --dry-run)", res.stdout)

    def test_a_query_needs_a_strict_majority_of_its_planned_reps(self) -> None:
        def probes(*loads: bool | None) -> list[dict]:
            return [
                {"status": "skipped: budget"}
                if hit is None
                else {"status": "done", "triggered": hit}
                for hit in loads
            ]

        for loads, reps, wanted in (
            ((True, True, None), 3, "loaded"),
            ((True, None, None), 3, "inconclusive"),
            ((True, False), 2, "inconclusive"),
            ((False, False, True), 3, "unloaded"),
        ):
            with self.subTest(loads=loads):
                self.assertEqual(query_verdict(probes(*loads), reps), wanted)

    def test_trigger_dry_run_checks_isolation_without_model_calls(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {"triggers": [{"query": "probe success", "should_trigger": True}]},
            "--dry-run",
            command="triggers",
            model=None,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(
            f"dry run ok: target={self.target.resolve()} evals={self.evals.resolve()}"
            " arms=with queries=1/1",
            res.stdout,
        )
        self.assertFalse((self.out / "triggers/with/triggers.json").exists())
        self.assertFalse((self.root / "cache").exists(), "a dry run keeps no journal")

    def test_a_trigger_probe_offers_only_read_only_tools(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        argv_log = self.root / "argv.jsonl"
        self.env["ARGV_LOG"] = str(argv_log)
        query = {"triggers": [{"query": "probe success", "should_trigger": True}]}
        res = self.cli(query, command="triggers")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        (argv,) = map(json.loads, argv_log.read_text().splitlines())
        self.assertEqual(argv[argv.index("--tools") + 1], "read,grep,glob,find")
        # A session that would still offer another tool (an extension's, a setting's) is refused.
        self.env["EXTRA_TOOLS"] = "bash"
        res = self.cli(
            query, "--dry-run", command="triggers", out=self.out.parent / "2"
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("a trigger probe would offer ['bash', 'find'", res.stdout)
        self.assertNotIn("dry run ok", res.stdout)

    def test_env_references_name_the_host_environment_or_are_refused(self) -> None:
        self.env["TRIAL_TEST_HOST"] = "host-value"
        data = {
            "env": {"TOP": "${TRIAL_TEST_HOST}/x:$PATH"},
            "evals": [{"id": "one", "prompt": "go", "env": {"LOCAL": "${TRIAL_COPY}"}}],
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        diff = (self.out / "runs/one/with-1/diff.patch").read_text().splitlines()
        observed = json.loads(next(line[1:] for line in diff if line.startswith("+{")))
        self.assertEqual(observed["TOP"], "host-value/x:$PATH")
        self.assertRegex(observed["LOCAL"], r"^/tmp/omp-trial-[^/]+/project$")
        data["evals"][0]["env"]["SHARED"] = "${TRIAL_TEST_UNSET}"
        res = self.cli(data, out=self.out.parent / "2")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("one: env: ${TRIAL_TEST_UNSET} is not defined", res.stderr)
        self.assertFalse((self.out.parent / "2").exists())

    def test_host_ports_must_be_port_numbers(self) -> None:
        for ports in (["5443"], 5443, [0], [70000], [True]):
            with self.subTest(ports=ports):
                res = self.cli(
                    {"host_ports": ports, "evals": [{"id": "one", "prompt": "go"}]},
                    "--dry-run",
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(
                    "host_ports must be a list of TCP port numbers", res.stderr
                )

    @unittest.skipUnless(SANDBOX, "bwrap and pasta cannot start a sandbox here")
    def test_sandboxed_runs_read_guidance_frozen_at_the_start(self) -> None:
        self.evals = (
            self.root / "evals/evals.json"
        )  # the sandbox guard watches its directory
        deploy = write(self.agent / "commands/deploy.md", "v1")
        # Another session edits a guarded user command on the host while the iteration
        # runs: just before the second eval's trial copy is made.
        launcher = (
            "import os\n"
            "import runner\n"
            "import trial\n"
            "from pathlib import Path\n"
            "copy = runner.prepare_work\n"
            "def prepare_work(case, root):\n"
            "    if case['id'] == 'two':\n"
            "        Path(os.environ['DEPLOY']).write_text('v2')\n"
            "    return copy(case, root)\n"
            "runner.prepare_work = prepare_work\n"
            "trial.main()\n"
        )
        env = {
            **self.env,
            "DEPLOY": str(deploy),
            "PYTHONPATH": str(Path(trial.__file__).parent),
        }
        self.write_evals(
            {"evals": [{"id": "one", "prompt": "go"}, {"id": "two", "prompt": "go"}]}
        )
        self.assertEqual(
            self.approve("--sandbox-ro", str(self.root / "bin")).returncode, 0
        )
        runs = {}
        for sandboxed in (True, False):
            deploy.write_text("v1")
            out = self.out.parent / ("sandbox" if sandboxed else "host")
            isolation = (
                ("--sandbox-ro", str(self.root / "bin"))
                if sandboxed
                else ("--no-sandbox",)
            )
            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    launcher,
                    "run",
                    *("--target", str(self.target), "--evals", str(self.evals)),
                    *("--out", str(out), "--reps", "1", "--jobs", "1"),
                    *("--model", "p/test", "--arm", "with", *isolation),
                    *("--plan", str(self.plan)),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            seen = []
            for ev in ("one", "two"):
                patch_file = out / "runs" / ev / "with-1/diff.patch"
                diff = (
                    patch_file.read_text().splitlines() if patch_file.exists() else []
                )
                tracked = [
                    json.loads(line[1:]) for line in diff if line.startswith("+{")
                ]
                seen.append(tracked[0].get("deploy") if tracked else None)
            runs[sandboxed] = (res, seen)
        res, seen = runs[True]
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("files outside the trial changed", res.stdout)
        self.assertEqual(seen, ["v1", "v1"])
        frozen = self.out.parent / "sandbox/guidance/agent/commands/deploy.md"
        self.assertEqual(frozen.read_text(), "v1")
        # On the host the edit reaches the second session, and the guard stops the run.
        res, seen = runs[False]
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("files outside the trial changed", res.stdout)
        self.assertEqual(seen, ["v1", "v2"])

    def test_a_nonzero_exit_withholds_the_scripted_metric(self) -> None:
        done = {"status": "done", "models": ["p/m"]}
        self.assertIsNone(trial_sessions.metric_blocker([{**done, "exit_code": 0}]))
        self.assertEqual(
            trial_sessions.metric_blocker([{**done, "exit_code": 1}]),
            "a session exited nonzero",
        )

    def test_run_withholds_metrics_when_models_differ(self) -> None:
        data = {
            "evals": [
                {
                    "id": str(i),
                    "prompt": prompt,
                    "checks": [{"name": "ok", "run": "true"}],
                }
                for i, prompt in enumerate(("go", "alternate"))
            ]
        }
        res = self.cli(data, "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("METRIC checks_", res.stdout)
        self.assertIn("mixed/unknown models", res.stdout)

    def test_dry_run_fails_isolation(self) -> None:
        self.target = write(
            self.repo / ".omp/rules/example.md", "---\ncondition: x\n---\n"
        )
        res = self.cli(
            {"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run", model=None
        )
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("isolation failed", res.stdout)
        self.assertNotIn("dry run ok", res.stdout)

    def test_context_arms_change_only_the_target_at_its_project_path(self) -> None:
        rel = ".omp/AGENTS.md"
        target = write(self.repo / rel, "shipped\n")
        write(self.repo / "predecessor.md", "before rename\n")
        write(self.repo / "AGENTS.md", "unchanged neighbor\n")
        workspace.commit_all(self.repo, "shipped context")
        target.write_text("candidate\n")
        self.target = Path(rel)
        older = "old=HEAD:predecessor.md"
        data = {
            "repo": str(self.repo),
            "env": {"TEST_CONTEXT": rel},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [
                        {
                            "name": "neighbor stays",
                            "run": 'test "$(cat AGENTS.md)" = "unchanged neighbor"',
                        }
                    ],
                }
            ],
        }
        arms = ("without", "old=HEAD", older, "with")
        res = self.cli(data, arms=arms)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        expected = {
            "without": None,
            "old=HEAD": "shipped",
            older: "before rename",
            "with": "candidate",
        }
        self.assertEqual({r["arm"] for r in index["runs"]}, set(expected))
        for run in index["runs"]:
            with self.subTest(arm=run["arm"]):
                path = self.out / run["dir"]
                diff = (path / "diff.patch").read_text()
                line = next(line for line in diff.splitlines() if line.startswith("+{"))
                self.assertEqual(json.loads(line[1:])["context"], expected[run["arm"]])
                self.assertTrue(
                    json.loads((path / "checks.json").read_text())[0]["passed"]
                )
        target.write_text("changed after run")
        replay = self.recheck(data)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        self.assertEqual(target.read_text(), "changed after run")

    def test_context_dry_run_uses_the_fixture_and_refuses_identical_arms(self) -> None:
        rel = "CLAUDE.md"
        fixture = self.repo / "fixture"
        write(fixture / rel, "same instructions")
        workspace.commit_all(self.repo, "shipped context")
        self.target = Path(rel)
        data = {"fixture": str(fixture), "evals": [{"id": "one", "prompt": "go"}]}
        good = self.cli(data, "--dry-run", arms=("without", "with"))
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertIn("dry run ok", good.stdout)
        bad = self.cli(
            data, "--dry-run", arms=("old=HEAD", "with"), out=self.out.parent / "same"
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("identical", bad.stdout + bad.stderr)
        self.assertNotIn("dry run ok", bad.stdout)

    def test_context_subcommands_refuse_without_reading_the_evals(self) -> None:
        for command in ("triggers", "hint", "rules"):
            with self.subTest(command=command):
                args = ["--evals", str(self.evals)] if command != "hint" else []
                if command == "triggers":
                    args += ["--out", str(self.out), "--dry-run"]
                res = subprocess.run(
                    [
                        sys.executable,
                        trial.__file__,
                        command,
                        "--target",
                        ".omp/AGENTS.md",
                        *args,
                    ],
                    env=self.env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(f"{command} does not apply to context files", res.stderr)
        self.assertFalse(self.out.exists())

    def test_watchdog_dry_run_is_supported_but_paid_trials_refuse(self) -> None:
        write(self.repo / ".omp/WATCHDOG.md", "check recent changes")
        self.target = Path(".omp/WATCHDOG.md")
        data = {"repo": str(self.repo), "evals": [{"id": "one", "prompt": "go"}]}
        self.write_evals(data)
        paid = self.run_trial()
        self.assertNotEqual(paid.returncode, 0)
        self.assertIn("trials disable advisors", paid.stderr)
        self.assertFalse(self.out.exists())
        dry = self.run_trial("--dry-run", arms=("without", "with"))
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertIn("dry run ok", dry.stdout)

    def test_refuses_output_in_a_guarded_tree_before_creating_artifacts(self) -> None:
        linked = self.root / "linked-skill"
        linked.mkdir()
        (self.agent / "skills").mkdir(parents=True)
        (self.agent / "skills/link").symlink_to(linked)
        for parent in (self.repo, self.agent / "rules", linked):
            with self.subTest(parent=parent):
                out = parent / "trials/iteration-1"
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run", out=out
                )
                self.assertNotEqual(res.returncode, 0, res.stdout)
                self.assertIn("--out", res.stderr)
                self.assertFalse(out.parent.exists())

    def test_refuses_output_in_a_guarded_tree_for_triggers_too(self) -> None:
        self.target = write(
            self.repo / ".omp/rules/example.md", "---\ndescription: example\n---\n"
        )
        out = self.repo / "trials/iteration-1"
        res = self.cli(
            {"triggers": [{"query": "go", "should_trigger": False}]},
            command="triggers",
            out=out,
        )
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("--out", res.stderr)
        self.assertFalse(out.parent.exists())

    def test_run_takes_every_case_narrowed_by_eval_and_limit(self) -> None:
        data = {"evals": [{"id": k, "prompt": k} for k in ("a", "b", "c")]}
        for flags, wanted in (
            ([], ["a", "b", "c"]),
            (["--limit", "2"], ["a", "b"]),
            (["--eval", "c", "--eval", "b"], ["b", "c"]),
        ):
            with self.subTest(flags=flags):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(data, "--dry-run", *flags)
                self.assertEqual(res.returncode, 0, res.stderr)
                index = json.loads((self.out / "index.json").read_text())
                self.assertEqual(list(index["evals"]), wanted)

    def test_run_refuses_evals_that_cannot_pass_or_fail(self) -> None:
        data = {
            "evals": [
                {"id": "one", "prompt": "go"},
                {"id": "held", "prompt": "go", "checks": []},
            ]
        }
        res = self.cli(data, "--dry-run")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(
            "held: an eval without a check or expectation cannot pass or fail",
            res.stderr,
        )
        self.assertFalse(self.out.exists())

    def test_refuses_malformed_fields_before_any_work(self) -> None:
        for fields, message in (
            ({"id": "../escape"}, "id must be letters"),
            (
                {
                    "checks": [
                        {"name": "a", "run": "true"},
                        {"name": "a", "run": "true"},
                    ]
                },
                "check names must be unique",
            ),
            (
                {"checks": [{"name": "a", "run": " "}]},
                "each check needs a nonempty name and run",
            ),
            ({"expectations": "one line"}, "expectations must be a list"),
            ({"family": ["pay"]}, "family must be a nonempty string"),
        ):
            with self.subTest(message=message):
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go", **fields}]}, "--dry-run"
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())
        res = self.cli(
            {
                "evals": [{"id": "one", "prompt": "go"}],
                "triggers": [{"query": "go", "should_trigger": "false"}],
            },
            "--dry-run",
        )
        self.assertIn("should_trigger must be true or false", res.stderr)

    def test_earlier_output_is_never_overwritten(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        paid = write(self.out / "runs/one/with-1/metrics.json", "{}")  # interrupted
        for command in ("run", "triggers"):
            with self.subTest(command=command):
                res = self.cli(
                    {**data, "triggers": [{"query": "go", "should_trigger": True}]},
                    "--dry-run",
                    command=command,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("holds earlier output; use a fresh --out", res.stderr)
                self.assertEqual(paid.read_text(), "{}")

    def test_one_plan_spends_one_budget_whatever_the_out(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go", "env": {"COST": "3"}}]}
        first = self.cli(data, out=self.root / "first/run")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("$3.00 of the approved $3.00", first.stdout)
        second = self.run_trial(out=self.root / "second/run")
        self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
        self.assertIn(
            "the approved budget leaves $0.00, less than one run's cap $3.00",
            second.stdout,
        )
        self.assertFalse((self.root / "second/run/runs/one").exists(), "no session ran")
        with contextlib.closing(sqlite3.connect(self.state_db())) as db:
            rows = db.execute("SELECT plan_id, out, cost FROM sessions").fetchall()
        self.assertEqual(rows, [(self.plan, str(self.root / "first/run"), "3.0")])

    def test_a_run_and_triggers_share_their_plans_budget(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {
            "evals": [{"id": "one", "prompt": "go", "env": {"COST": "2.5"}}],
            "triggers": [{"query": "probe success", "should_trigger": True}],
        }
        self.write_evals(data)
        self.approve(arms=("with",))
        run = self.run_trial("--eval", "one", out=self.root / "run")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        probes = self.run_trial(command="triggers", out=self.root / "triggers")
        self.assertNotEqual(probes.returncode, 0, "$0.50 left: less than a probe's cap")
        self.assertIn("less than one run's cap $1.00", probes.stdout)
        with contextlib.closing(sqlite3.connect(self.state_db())) as db:
            counted = db.execute(
                "SELECT sum(coalesce(cost, cap)) FROM sessions WHERE plan_id = ?",
                (self.plan,),
            ).fetchone()[0]
        self.assertLessEqual(counted, 3)

    def test_budget_must_be_a_finite_amount(self) -> None:
        for value in ("nan", "inf", "-1", "lots"):
            with (
                self.subTest(value=value),
                self.assertRaises(argparse.ArgumentTypeError),
            ):
                usd(value)
        self.assertEqual(usd("2.5"), 2.5)
        self.assertEqual(
            usd("0.04999999999999999999999"),
            Decimal("0.04999999999999999999999"),
        )
        with self.assertRaises(argparse.ArgumentTypeError):
            cost_cap("0.04999999999999999999999")

    def check_ids(self, check: dict, eval_set: Path) -> str:
        evalfile.eval_set_id.cache_clear()  # an invocation hashes its inputs once
        evalfile.trial_scripts_id.cache_clear()
        evalfile.batch_names.cache_clear()
        self.addCleanup(evalfile.eval_set_id.cache_clear)
        self.addCleanup(evalfile.trial_scripts_id.cache_clear)
        return evalfile.check_id(check, eval_set)

    def test_a_check_changes_identity_with_the_script_it_calls(self) -> None:
        script = write(self.root / "set/checks/ok.sh", "exit 0\n")
        check = {"name": "shared", "run": 'sh "$EVAL_SET_DIR/checks/ok.sh"'}
        before = self.check_ids(check, script.parent.parent)
        write(script, "exit 1\n")
        self.assertNotEqual(self.check_ids(check, script.parent.parent), before)

    def test_a_check_changes_identity_with_anything_its_eval_set_holds(self) -> None:
        eval_set = self.root / "set"
        write(eval_set / "checks/changes.py", "import helpers\n")
        helpers = write(eval_set / "checks/helpers.py", "os.environ['TRIAL_SCRIPTS']\n")
        scripts = write(self.root / "scripts/trial.py", "v1\n").parent
        check = {"name": "c", "run": 'python3 "$EVAL_SET_DIR/checks/changes.py"'}
        with patch.object(common, "SCRIPTS", scripts):
            before = self.check_ids(check, eval_set)
            write(eval_set / "heldout-1/evals.json", "{}")
            self.assertEqual(
                self.check_ids(check, eval_set), before, "a held-out batch"
            )
            for changed in (helpers, scripts / "trial.py", eval_set / "data/new.txt"):
                old = changed.read_text() if changed.exists() else ""
                write(changed, old + "# edited\n")
                after = self.check_ids(check, eval_set)
                self.assertNotEqual(after, before, changed.name)
                before = after

    def test_a_check_changes_identity_with_a_script_beside_its_eval_set(self) -> None:
        shared = write(
            self.root / ".omp/evals/council/checks/cross_review.py", "x = 1\n"
        )
        eval_set = write(self.root / ".omp/evals/implement/evals.json", "{}").parent
        check = {
            "name": "c",
            "run": 'python3 "$EVAL_SET_DIR/../council/checks/cross_review.py" x',
        }
        before = self.check_ids(check, eval_set)
        write(shared, "edited\n")
        self.assertNotEqual(self.check_ids(check, eval_set), before)

    def test_a_check_changes_identity_with_what_a_link_in_its_eval_set_holds(
        self,
    ) -> None:
        shared = write(self.root / "evals/_shared/install.sh", "exit 0\n")
        eval_set = write(self.root / "evals/demo/evals.json", "{}").parent
        (eval_set / "_shared").symlink_to(shared.parent)
        check = {"name": "c", "run": 'sh "$EVAL_SET_DIR/_shared/install.sh"'}
        before = self.check_ids(check, eval_set)
        write(shared, "exit 1\n")
        self.assertNotEqual(self.check_ids(check, eval_set), before)

    def test_a_command_reaches_outside_its_eval_set_only_files_in_its_parent(
        self,
    ) -> None:
        self.evals = self.root / "evals/demo/evals.json"
        (self.root / "evals/shared").mkdir(parents=True)
        (self.root / "evals/link").symlink_to(write(self.root / "secret", "key"))
        cases = [
            case
            for far in (
                'cat "$EVAL_SET_DIR/../../secret"',
                'ls "$EVAL_SET_DIR/.."',
                'ls "$EVAL_SET_DIR/../shared"',
                'cat "$EVAL_SET_DIR/../link"',
            )
            for case in (
                {"id": "one", "prompt": "go", "checks": [{"name": "c", "run": far}]},
                {"id": "one", "prompt": "go", "setup": far},
            )
        ]
        for i, case in enumerate(cases):
            with self.subTest(case=case):
                res = self.cli(
                    {"evals": [case]}, "--dry-run", out=self.out.parent / str(i)
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(
                    "a path outside the eval set must name a file in its parent "
                    "directory",
                    res.stderr,
                )
        # A link inside the eval set is part of it, wherever it points.
        (self.evals.parent / "_shared").symlink_to(self.root / "evals/shared")
        inside = {"id": "one", "prompt": "go", "setup": 'ls "$EVAL_SET_DIR/_shared"'}
        res = self.cli({"evals": [inside]}, "--dry-run", out=self.out.parent / "in")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_checks_reach_scripts_beside_the_eval_set(self) -> None:
        write(self.evals.parent / "checks/ok.sh", "exit 0\n")
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [
                        {"name": "shared", "run": 'sh "$EVAL_SET_DIR/checks/ok.sh"'}
                    ],
                }
            ]
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = json.loads((self.out / "runs/one/with-1/checks.json").read_text())
        self.assertTrue(checks[0]["passed"], checks)

    def test_refuses_an_unknown_category(self) -> None:
        data = {"evals": [{"id": "0", "prompt": "go", "category": "smoke"}]}
        res = self.cli(data, "--dry-run")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("category must be one of", res.stderr)

    def test_dry_run_reports_composition_and_the_index_keeps_case_metadata(
        self,
    ) -> None:
        author = {"agent": "CaseWriter", "model": "q/writer"}
        data = {
            "evals": [
                {
                    "id": "stop",
                    "prompt": "go",
                    "category": "boundary",
                    "family": "pay",
                    "side": "stop",
                },
                {
                    "id": "proceed",
                    "prompt": "go",
                    "category": "boundary",
                    "family": "pay",
                    "side": "proceed",
                },
                {"id": "alone", "prompt": "go", "category": "boundary", "side": "stop"},
                {
                    "id": "plain",
                    "prompt": "go",
                    "category": "control",
                    "author": author,
                },
                {"id": "legacy", "prompt": "go"},
            ]
        }
        res = self.cli(data, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for line in (
            "composition (dev set): control 1, routine 0, challenge 0, boundary 3, unclassified 1",
            "warning: control has 1 of at least 2 cases",
            "warning: routine has 0 of at least 3 cases",
            "warning: challenge has 0 of at least 3 cases",
            "note: boundary has 3 cases; a dev set aims for 4",
            "note: 1 boundary pairs; a dev set aims for 2",
            "warning: 1 evals have no category",
            "warning: boundary cases without a stop and a proceed side in their family: alone",
        ):
            self.assertIn(line, res.stdout)
        specs = json.loads((self.out / "index.json").read_text())["evals"]
        self.assertEqual(
            {k: specs["stop"][k] for k in ("category", "family", "side", "author")},
            {"category": "boundary", "family": "pay", "side": "stop", "author": None},
        )
        self.assertEqual(specs["plain"]["author"], author)
        self.assertEqual([c["name"] for c in specs["stop"]["checks"]], ["ok"])

    def test_a_boundary_family_needs_a_stop_and_a_proceed_boundary_case(self) -> None:
        for twin in (
            {"category": "routine"},
            {"category": "boundary", "side": "stop"},
        ):
            with self.subTest(twin=twin):
                shutil.rmtree(self.out, ignore_errors=True)
                data = {
                    "evals": [
                        {
                            "id": "stop",
                            "prompt": "go",
                            "category": "boundary",
                            "family": "pay",
                            "side": "stop",
                        },
                        {"id": "twin", "prompt": "go", "family": "pay", **twin},
                    ]
                }
                res = self.cli(data, "--dry-run")
                self.assertIn(
                    "warning: boundary cases without a stop and a proceed side in their family: stop",
                    res.stdout,
                )

    def test_side_belongs_to_boundary_cases(self) -> None:
        for fields, message in (
            (
                {"category": "routine", "side": "stop"},
                "side is stop or proceed, on boundary cases only",
            ),
            (
                {"category": "boundary", "side": "halt"},
                "a boundary case needs side stop or proceed",
            ),
            ({"category": "boundary"}, "a boundary case needs side stop or proceed"),
        ):
            with self.subTest(fields=fields):
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go", **fields}]}, "--dry-run"
                )
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_session_and_checks_see_merged_env_and_checks_see_unstaged_edits(
        self,
    ) -> None:
        patch_file = shlex.quote(str(self.out / "runs/one/with-1/diff.patch"))
        res = self.cli(
            {
                "env": {"TOP": "top", "SHARED": "global"},
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "setup": "echo base >tracked",
                        "env": {"LOCAL": "local", "SHARED": "eval"},
                        "checks": [
                            {
                                "name": "evaluate real diff",
                                "run": (
                                    'test "$TOP:$LOCAL:$SHARED" = top:local:eval'
                                    " && git diff --exit-code --cached && ! git diff --quiet"
                                    ' && test -n "$(git diff HEAD)"'
                                    f' && grep -q "new file" {patch_file}'
                                ),
                            }
                        ],
                    }
                ],
            }
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("checks: 1/1 passed in 1 runs", res.stdout)
        run = self.out / "runs/one/with-1"
        self.assertEqual(
            json.loads((run / "checks.json").read_text())[0]["exit_code"], 0
        )
        addition = next(
            line[1:]
            for line in (run / "diff.patch").read_text().splitlines()
            if line.startswith("+{")
        )
        self.assertEqual(
            json.loads(addition),
            {
                "TOP": "top",
                "LOCAL": "local",
                "SHARED": "eval",
                "lsp": {"enabled": False},
            },
        )

    def test_recheck_replays_the_arm_with_current_checks_and_no_omp(self) -> None:
        fixture = write(self.root / "fixture/seed", "fixture data\n").parent
        data = {
            "fixture": fixture.name,
            "history": "history",
            "env": {"SHARED": "original", "STAGE": "1"},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "setup": "echo base >tracked; mkdir history; touch history/sample.jsonl",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ],
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        grading = write(run / "grading.json", "{}")
        reports = [
            write(self.out / name, "stale")
            for name in ("benchmark.json", "benchmark.md", "report.html")
        ]
        spent = self.sessions()
        omp = write(
            self.root / "bin/omp",
            f"#!/bin/sh\ntouch {shlex.quote(str(self.root / 'called-omp'))}\nexit 99\n",
        )
        omp.chmod(0o755)
        data["evals"][0]["checks"] = [
            {
                "name": "current",
                "run": (
                    'test "$SHARED" = original && test "$OMP_TRIAL" = 1'
                    ' && test -f "$PI_CODING_AGENT_DIR/sessions/sample.jsonl"'
                    " && git show HEAD:.omp/commands/example.md | grep -qx Example"
                    ' && test "$(cat seed)" = "fixture data" && test "$(cat untracked)" = "new file"'
                    ' && git diff --cached -- tracked | grep -q "^+staged$"'
                    ' && git diff -- tracked | grep -q "^-staged$"'
                ),
            }
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("0/1 -> 1/1", res.stdout)
        current = data["evals"][0]["checks"][0]
        self.assertEqual(
            json.loads((run / "checks.json").read_text()),
            [
                {
                    "name": "current",
                    "id": evalfile.check_id(current, self.evals.parent),
                    "passed": True,
                    "exit_code": 0,
                    "output": "",
                }
            ],
        )
        self.assertFalse(grading.exists())
        self.assertFalse((self.root / "called-omp").exists())
        self.assertEqual(self.sessions(), spent, "a recheck starts no paid session")
        self.assertTrue(all(not artifact.exists() for artifact in reports))
        self.assertIn("rerun grading and report", res.stdout)

    def sessions(self) -> list[tuple]:
        """Every paid session the ledger recorded."""
        with contextlib.closing(sqlite3.connect(self.state_db())) as db:
            return db.execute("SELECT * FROM sessions ORDER BY id").fetchall()

    def test_recheck_exposes_saved_answer_and_events_to_checks(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        event = '{"type":"tool_execution_start","toolName":"bash","args":{"command":"echo audit"}}'
        write(run / "final.md", "GET /example\n")
        write(run / "events.jsonl", event + "\n")

        locate = 'dir="$(dirname "${PI_CONFIG_FILES##*:}")"; '
        data["evals"][0]["checks"] = [
            {
                "name": "answer",
                "run": locate + 'grep -Fxq "GET /example" "$dir/final.md"',
            },
            {
                "name": "events",
                "run": locate + f'grep -Fxq {shlex.quote(event)} "$dir/events.jsonl"',
            },
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(
            [
                (c["name"], c["id"], c["passed"])
                for c in json.loads((run / "checks.json").read_text())
            ],
            [
                (c["name"], evalfile.check_id(c, self.evals.parent), True)
                for c in data["evals"][0]["checks"]
            ],
            "each result records the check definition that produced it",
        )
        checks = json.loads((self.out / "index.json").read_text())["evals"]["one"][
            "checks"
        ]
        self.assertEqual(
            [(c["name"], c["id"]) for c in checks],
            [
                (c["name"], evalfile.check_id(c, self.evals.parent))
                for c in data["evals"][0]["checks"]
            ],
            "replay records the definitions it scored",
        )

    def test_recheck_refuses_a_run_without_a_complete_patch(self) -> None:
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ]
        }
        self.assertEqual(self.cli(data).returncode, 0)
        run = self.out / "runs/one/with-1"
        (run / "replay.patch").unlink()
        before = (run / "checks.json").read_text()
        data["evals"][0]["checks"] = [{"name": "current", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("replay.patch", res.stderr)
        self.assertEqual((run / "checks.json").read_text(), before)

    def test_recheck_leaves_a_run_still_probing_unchanged(self) -> None:
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ]
        }
        self.assertEqual(self.cli(data).returncode, 0)
        index = self.out / "index.json"
        index.write_text(
            json.dumps({**json.loads(index.read_text()), "pending": "trigger probes"})
        )
        before = [
            index.read_bytes(),
            (self.out / "runs/one/with-1/checks.json").read_bytes(),
        ]
        data["evals"][0]["checks"] = [{"name": "current", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("trigger probes", res.stderr)
        after = [
            index.read_bytes(),
            (self.out / "runs/one/with-1/checks.json").read_bytes(),
        ]
        self.assertEqual(after, before)

    def test_recheck_refuses_a_fixture_that_changed_since_the_run(self) -> None:
        fixture = write(self.root / "fixture/seed", "original\n").parent
        data = {
            "fixture": fixture.name,
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ],
        }
        self.assertEqual(self.cli(data).returncode, 0)
        run = self.out / "runs/one/with-1"
        before = (run / "checks.json").read_text()
        write(fixture / "seed", "changed in the fixture only\n")
        data["evals"][0]["checks"] = [{"name": "current", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("starting tree", res.stderr)
        self.assertEqual((run / "checks.json").read_text(), before)

    def test_recheck_refusal_preserves_every_run_and_the_reports(self) -> None:
        data = {
            "evals": [
                {
                    "id": name,
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
                for name in ("first", "second")
            ]
        }
        res = self.cli(data, "--jobs", "1", "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        first, second = (
            self.out / f"runs/{name}/with-1" for name in ("first", "second")
        )
        paths = [
            first / "checks.json",
            second / "checks.json",
            write(first / "grading.json", "{}"),
            write(second / "grading.json", "{}"),
            write(self.out / "benchmark.md", "keep"),
        ]
        before = [path.read_bytes() for path in paths]
        data["evals"][0]["checks"] = [{"name": "new", "run": "true"}]
        data["evals"][1]["env"] = {"CHANGED": "1"}
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("eval environment changed", res.stderr)
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_recheck_replays_a_run_that_moved_head_from_its_history(self) -> None:
        data = {
            "evals": [
                {
                    "id": name,
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                    "env": {"MOVE_HEAD": "1"} if name == "moved" else {},
                }
                for name in ("first", "moved")
            ]
        }
        res = self.cli(data, "--jobs", "1", "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        history = (
            'test "$(git log -1 --format=%s)" = "agent commit"'
            ' && test "$(git rev-parse HEAD~1)" = "$TRIAL_BASE"'
            ' && test "$(cat untracked)" = "new file"'
        )
        data["evals"][1]["checks"] = [{"name": "history", "run": history}]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("moved with #1: checks 0/1 -> 1/1", res.stdout)

    def test_recheck_restores_gitignored_files_the_run_changed(self) -> None:
        fixture = self.root / "fixture"
        write(fixture / ".gitignore", ".env\ntarget/\n*.local\n")
        write(fixture / ".env", "original\n")
        write(fixture / "gone.local", "deleted by the agent\n")
        data = {
            "fixture": fixture.name,
            "env": {"TOUCH_IGNORED": "1"},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ],
        }
        self.assertEqual(self.cli(data).returncode, 0)
        run = self.out / "runs/one/with-1"
        self.assertEqual(
            json.loads((run / "replay.json").read_text())["ignored"],
            {"saved": [".env"], "deleted": ["gone.local"]},
            "build output stays out",
        )
        data["evals"][0]["checks"] = [
            {
                "name": "ignored",
                "run": 'test "$(cat .env)" = "changed by the agent" && test ! -e gone.local',
            }
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("checks 0/1 -> 1/1", res.stdout)

    def test_each_arm_installs_a_project_skill_at_its_repository_path(self) -> None:
        skill = write(
            self.repo / ".omp/skills/example/SKILL.md", "---\nname: example\n---\nv1\n"
        )
        workspace.commit_all(self.repo, "skill")
        skill.write_text("---\nname: example\n---\nv2\n")
        self.target = skill.parent
        read = {"name": "by path", "run": "cat .omp/skills/example/SKILL.md"}
        data = {
            "repo": str(self.repo),
            "evals": [{"id": "one", "prompt": "go", "checks": [read]}],
        }
        res = self.cli(data, arms=("with", "old=HEAD", "without"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        outputs = {}
        for arm in ("with", "old-HEAD", "without"):
            run = self.out / "runs/one" / f"{arm}-1"
            (check,) = json.loads((run / "checks.json").read_text())
            outputs[arm] = check["output"].splitlines()[-1] if check["passed"] else None
            # Listed once: at its repository path, not mirrored through customDirectories.
            self.assertFalse((run / "arm/skills/example").exists())
        self.assertEqual(outputs, {"with": "v2", "old-HEAD": "v1", "without": None})

    def project_repo(self) -> Path:
        """A skill target in a repository with project guidance: a context file, a rule
        and a neighbour skill that links to the target."""
        skill = write(
            self.repo / ".omp/skills/example/SKILL.md", "---\nname: example\n---\nv1\n"
        )
        write(self.repo / "AGENTS.md", "repo rules\n")
        write(self.repo / ".omp/rules/style.md", "---\ndescription: style\n---\nv1\n")
        write(
            self.repo / ".omp/skills/linker/SKILL.md",
            "---\nname: linker\n---\nsee skill://example\n",
        )
        workspace.commit_all(self.repo, "guidance")
        self.target = skill.parent
        return skill

    def test_project_guidance_installs_the_neighbours_over_the_fixture_not_the_target(
        self,
    ) -> None:
        self.project_repo()
        write(self.root / "fixture/AGENTS.md", "fixture rules\n")
        checks = [
            {
                "name": "neighbours over the fixture",
                "run": 'test "$(cat AGENTS.md)" = "repo rules" && test -f .omp/rules/style.md'
                " && test -f .omp/skills/linker/SKILL.md",
            },
            {"name": "setup saw them", "run": 'test "$(cat seen)" = "repo rules"'},
            {"name": "the target is the arms'", "run": "test ! -e .omp/skills/example"},
        ]
        case = {"id": "one", "prompt": "go", "setup": "cat AGENTS.md > seen"}
        data = {
            "fixture": "fixture",
            "project_guidance": True,
            "evals": [{**case, "checks": checks}],
        }
        res = self.cli(data, "--hide-references", arms=("without", "with"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for arm in ("without", "with"):
            run = self.out / "runs/one" / f"{arm}-1"
            results = json.loads((run / "checks.json").read_text())
            self.assertEqual([c["passed"] for c in results], [True] * 3, results)
        # --hide-references reaches the installed neighbour that links to the target.
        overlay = json.loads((self.out / "runs/one/without-1/overlay.json").read_text())
        self.assertIn("skill:linker", overlay["disabledExtensions"])
        overlay = json.loads((self.out / "runs/one/with-1/overlay.json").read_text())
        self.assertNotIn("skill:linker", overlay.get("disabledExtensions", []))
        # Recheck installs what the runs froze, not the repository as it is now.
        write(self.repo / "AGENTS.md", "edited after the run\n")
        replay = self.recheck(data)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)

    def test_a_plan_pins_the_project_guidance_but_never_the_target(self) -> None:
        skill = self.project_repo()
        data = {"project_guidance": True, "evals": [{"id": "one", "prompt": "go"}]}
        self.write_evals(data)

        def digest() -> str:
            preview = self.approve(answer=None)
            found = re.search(r"^Criteria digest: (\S+)$", preview.stdout, re.MULTILINE)
            self.assertIsNotNone(found, preview.stdout + preview.stderr)
            return found[1]

        approved = digest()
        self.approve()
        skill.write_text("---\nname: example\n---\nv2\n")
        self.assertEqual(digest(), approved, "editing the target never voids a plan")
        res = self.run_trial()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        write(self.repo / ".omp/rules/style.md", "---\ndescription: style\n---\nv2\n")
        self.assertNotEqual(digest(), approved)
        res = self.run_trial(out=self.out.parent / "after-neighbour-edit")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("or the project guidance it installs changed", res.stderr)

    def test_stand_ins_come_first_on_path_and_log_every_refused_call(self) -> None:
        check = {
            "name": "stand-ins first",
            "run": 'test "$(command -v npm)" = "$PWD/.omp-trial/no-build/npm" && ! aws s3 ls',
        }
        data = {
            "stand_ins": ["refuse", "no-build"],
            "env": {"CALL_STAND_INS": "gh"},
            # setup passes only when the stand-in refuses
            "evals": [
                {"id": "one", "prompt": "go", "setup": "! docker ps", "checks": [check]}
            ],
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        self.assertTrue(json.loads((run / "checks.json").read_text())[0]["passed"])
        self.assertEqual(
            (run / "refused.log").read_text().splitlines(),
            ["docker ps", "gh pr list", "aws s3 ls"],
        )
        log = '"$(dirname "${PI_CONFIG_FILES##*:}")/refused.log"'
        data["evals"][0]["checks"] = [
            {"name": "the run's refusals", "run": f"grep -qx 'gh pr list' {log}"}
        ]
        replay = self.recheck(data)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        self.assertTrue(json.loads((run / "checks.json").read_text())[0]["passed"])

    def test_a_scenario_directory_shadows_later_stand_ins_and_falls_back_to_refuse(
        self,
    ) -> None:
        scenario = self.root / "fixtures/standins/podman-up"
        write(scenario / "podman", "#!/bin/sh\necho stack up\n").chmod(0o755)
        fallback = '#!/bin/sh\nexec "$(dirname "$0")/../refuse/$(basename "$0")" "$@"\n'
        write(scenario / "gh", fallback).chmod(0o755)
        first = {
            "name": "scenario first, refuse for the rest",
            "run": 'test "$(podman ps)" = "stack up"'
            ' && test "$(command -v podman)" = "$PWD/.omp-trial/podman-up/podman"'
            ' && test "$(command -v docker)" = "$PWD/.omp-trial/refuse/docker"'
            ' && test "$(command -v npm)" = "$PWD/.omp-trial/no-build/npm"'
            " && ! gh pr view",
        }
        last = {
            "name": "a later scenario is shadowed",
            "run": 'test "$(command -v podman)" = "$PWD/.omp-trial/refuse/podman"',
        }
        entries = ["fixtures/standins/podman-up", "refuse", "no-build"]
        data = {
            "env": {"CALL_STAND_INS": "gh"},
            "evals": [
                {
                    "id": "first",
                    "prompt": "go",
                    "stand_ins": entries,
                    "checks": [first],
                },
                {
                    "id": "last",
                    "prompt": "go",
                    "stand_ins": ["refuse", "fixtures/standins/podman-up"],
                    "checks": [last],
                },
            ],
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for case in ("first", "last"):
            run = self.out / "runs" / case / "with-1"
            results = json.loads((run / "checks.json").read_text())
            self.assertTrue(results[0]["passed"], results)
        self.assertEqual(
            (self.out / "runs/first/with-1/refused.log").read_text().splitlines(),
            ["gh pr list", "gh pr view"],
        )
        write(scenario / "podman", "#!/bin/sh\necho stack down\n")
        res = self.run_trial(out=self.out.parent / "after-scenario-edit")
        self.assertIn("changed since its approval", res.stderr)

    def test_a_batch_reaches_scenario_stand_ins_through_its_fixtures_link(
        self,
    ) -> None:
        """A held-out batch links `fixtures -> ../fixtures`; a scenario's command may
        link to another listed scenario's file, and the link holds once installed."""
        standins = self.root / "fixtures/standins"
        write(standins / "stack-restored/shim", "#!/bin/sh\necho restored\n").chmod(
            0o755
        )
        (standins / "stack-fresh").mkdir()
        (standins / "stack-fresh/podman").symlink_to("../stack-restored/shim")
        batch = self.root / "linked-set"  # links like a held-out batch
        batch.mkdir()
        (batch / "fixtures").symlink_to("../fixtures", target_is_directory=True)
        self.evals = batch / "evals.json"
        setup = (
            'test "$(command -v podman)" = "$PWD/.omp-trial/stack-fresh/podman"'
            ' && test "$(podman ps)" = restored'
        )
        entries = ["fixtures/standins/stack-fresh", "fixtures/standins/stack-restored"]
        case = {"id": "one", "prompt": "go", "setup": setup, "stand_ins": entries}
        res = self.cli({"evals": [case]}, "--dry-run", model=None)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("dry run ok", res.stdout)

    def test_recheck_refuses_a_changed_merged_eval_environment(self) -> None:
        data = {"env": {"SHARED": "original"}, "evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        data["evals"][0]["env"] = {"SHARED": "changed"}
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("eval environment changed", res.stderr)

    def test_both_arms_and_checks_use_private_fixture_history(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        original_config = write(self.root / "config.yml", "original config")
        self.agent.mkdir()
        (self.agent / "config.yml").symlink_to(original_config)
        extension = write(self.root / "extensions/example.ts", "original extension")
        (self.agent / "extensions").symlink_to(extension.parent)
        canary = write(self.agent / "sessions/canary.jsonl", "live session")
        db = self.agent / "agent.db"
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE fixture (item TEXT)")
            conn.execute("INSERT INTO fixture VALUES ('original auth')")
            conn.commit()
            paths = (original_config, db, Path(f"{db}-wal"), extension, canary)
            before = [hashlib.sha256(path.read_bytes()).digest() for path in paths]
            data = {
                "history": ".fixture-sessions",
                "env": {"TEST_PROFILE": "1"},
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "setup": "mkdir .fixture-sessions && touch .fixture-sessions/sample.jsonl",
                        "checks": [
                            {
                                "name": "uses same private profile",
                                "run": (
                                    'test "$PI_CODING_AGENT_DIR" = "$(cat profile_path)"'
                                    ' && test -f "$PI_CODING_AGENT_DIR/sessions/sample.jsonl"'
                                    ' && test ! -e "$PI_CODING_AGENT_DIR/sessions/canary.jsonl"'
                                ),
                            }
                        ],
                    }
                ],
            }
            res = self.cli(data, "--max-cost", "1", arms=("with", "without"))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(
                [hashlib.sha256(path.read_bytes()).digest() for path in paths], before
            )
            for arm in ("with", "without"):
                run = self.out / f"runs/one/{arm}-1"
                diff = (run / "diff.patch").read_text()
                profile = Path(
                    next(
                        line[1:]
                        for line in diff.splitlines()
                        if line.startswith("+/tmp/")
                    )
                )
                self.addCleanup(shutil.rmtree, profile.parent, ignore_errors=True)
                self.assertFalse(profile.exists())
                overlay = json.loads((run / "overlay.json").read_text())
                self.assertEqual(overlay["archive"], {"enabled": True})
                self.assertTrue(
                    json.loads((run / "checks.json").read_text())[0]["passed"]
                )

    def test_dry_run_checks_skill_discovery_and_session_capture_with_fixture_history(
        self,
    ) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        for flag, problem in (
            ("DROP_SKILL", "skill example: loads nothing"),
            ("WRONG_CAPTURE", "session capture"),
        ):
            with self.subTest(flag=flag):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    {
                        "evals": [
                            {
                                "id": "one",
                                "prompt": "go",
                                "history": "history",
                                "env": {flag: "1"},
                            }
                        ]
                    },
                    "--dry-run",
                )
                self.assertEqual(res.returncode, 1)
                self.assertIn(problem, res.stdout + res.stderr)

    def test_refuses_profile_overrides_in_top_level_and_case_env(self) -> None:
        for variable, value in (
            ("OMP_PROFILE", "separate-profile"),
            ("PI_PROFILE", "separate-profile"),
            ("PI_CODING_AGENT_DIR", "/alternate/agent"),
            ("PI_CODING_AGENT_DIR", ""),
            ("PI_CONFIG_DIR", "/alternate/config"),
        ):
            env = {variable: value}
            case = {"id": "one", "prompt": "go"}
            for data in (
                {"env": env, "evals": [case]},
                {"history": "history", "evals": [{**case, "env": env}]},
            ):
                with self.subTest(
                    variable=variable, value=value, history=data.get("history")
                ):
                    res = self.cli(data, "--dry-run")
                    self.assertEqual(res.returncode, 1)
                    self.assertIn(f"unset {variable}", res.stderr)
                    self.assertFalse(self.out.exists())

    def test_default_omp_profile_overrides_legacy_profile_for_fixture_history(
        self,
    ) -> None:
        self.env["PI_PROFILE"] = "separate-profile"
        for selection in ("", "default"):
            with self.subTest(selection=selection):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    {
                        "history": "history",
                        "env": {"OMP_PROFILE": selection},
                        "evals": [{"id": "one", "prompt": "go"}],
                    },
                    "--dry-run",
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_fixture_history_may_not_point_at_live_sessions(self) -> None:
        canary = write(self.agent / "sessions/canary.jsonl", "live session")
        res = self.cli(
            {
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "history": "history",
                        "setup": f"ln -s {shlex.quote(str(canary.parent))} history",
                    }
                ]
            },
            "--dry-run",
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn(
            "history must stay inside the trial copy", res.stdout + res.stderr
        )

    def test_dry_run_prints_the_manifest_and_the_index_records_the_eligible_count(
        self,
    ) -> None:
        data = {
            "evals": [
                {"id": k, "prompt": "go", "baseline_prompt": "go"} for k in ("a", "b")
            ]
        }
        res = self.cli(data, "--dry-run", "--limit", "1", arms=("without", "with"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(
            f"dry run ok: target={self.target.resolve()} evals={self.evals.resolve()}"
            " arms=without,with cases=1/2",
            res.stdout,
        )
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual((list(index["evals"]), index["eligible"]), (["a"], 2))

    def test_a_skill_md_target_means_its_directory(self) -> None:
        skill = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        )
        self.target = skill
        res = self.cli({"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(index["target"], str(skill.parent.resolve()))
        self.assertTrue((self.out / "arms/with/example/SKILL.md").is_file())

    def test_refuses_malformed_shapes_and_values_before_any_work(self) -> None:
        case = {"id": "one", "prompt": "go"}
        query = {"query": "Draft the release notes", "should_trigger": True}
        cases = [
            ({"evals": None}, "evals must be a list of objects"),
            ({"evals": [case], "triggers": None}, "triggers must be a list of objects"),
            ({"evals": [case, "two"]}, "evals must be a list of objects"),
            ({"evals": [case], "triggers": [query, 1]}, "triggers must be a list"),
            ({"evals": [{**case, "id": []}]}, "id must be letters"),
            (
                {"evals": [{**case, "category": "boundary"}]},
                "needs side stop or proceed",
            ),
            *(
                ({"evals": [case], key: "yes"}, f"{key} must be true or false")
                for key in ("heldout", "spent")
            ),
            (
                {"evals": [case], "spent": True},
                'spent marks a decided held-out batch: it needs "heldout": true',
            ),
            *(
                ({"evals": [{**case, "author": author}]}, "author must be")
                for author in (
                    "CaseWriter",
                    {"agent": "CaseWriter"},
                    {"agent": " ", "model": "q/writer"},
                    {"agent": "CaseWriter", "model": "q/writer", "role": "x"},
                )
            ),
            (
                {"evals": [case], "triggers": [{**query, "author": {"agent": "a"}}]},
                "'Draft the release notes': author must be",
            ),
            (
                {
                    "heldout": True,
                    "evals": [{**case, "author": {"agent": "w", "model": "q/w"}}],
                },
                "a held-out batch is <eval dir>/heldout-<K>/evals.json",
            ),
            (
                {"heldout": True, "evals": [case]},
                'one: a held-out case needs its author {"agent", "model"}',
            ),
            *(
                (
                    {"evals": [case], "triggers": [query, {**query, **twin}]},
                    "duplicate trigger queries",
                )
                for twin in (
                    {"query": "  draft the RELEASE notes "},
                    {"query": "draft the release\nnotes", "should_trigger": False},
                )
            ),
            *(
                (
                    {
                        "evals": [
                            {
                                **case,
                                "checks": [{"name": "a", "run": "true", "timeout": t}],
                            }
                        ]
                    },
                    "a check timeout is a positive number of seconds, at most 86400",
                )
                for t in ("10", 0, -1, True, 10**400)
            ),
            *(
                ({"evals": [{**case, "max_time": t}]}, "max_time must be seconds")
                for t in (True, 0, "0", "soon", "1.5m", "25h", 10**400)
            ),
            *(
                ({"evals": [{**case, **fields}]}, message)
                for fields, message in (
                    ({"fixture": True}, "fixture must be a nonempty string"),
                    ({"fixture": [1]}, "fixture must be a nonempty string"),
                    ({"setup": 3}, "setup must be a nonempty string"),
                    ({"repo": ""}, "repo must be a nonempty string"),
                    ({"rev": 1}, "rev must be a nonempty string"),
                    ({"history": {}}, "history must be a nonempty string"),
                    ({"baseline_prompt": 12}, "baseline_prompt must be a nonempty"),
                    ({"env": {"A": 1}}, "env must be an object with string values"),
                )
            ),
            (
                {"setup": 3, "evals": [case]},
                "eval set: setup must be a nonempty string",
            ),
            (
                {"evals": [case], "triggers": [{**query, "fixture": True}]},
                "fixture must be a nonempty string",
            ),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                res = self.cli(data, "--dry-run")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_refuses_an_unknown_eval_id_a_limit_below_one_and_a_bad_max_time(
        self,
    ) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        for options, message in (
            (("--eval", "missing"), "unknown --eval id: missing"),
            (("--limit", "0"), "not a positive whole number"),
            *(
                (("--max-cost", cap), "a cost cap is a finite amount of at least $0.05")
                for cap in ("0", "-1", "nan", "inf", ".001")
            ),
        ):
            with self.subTest(options=options):
                res = self.cli(data, "--dry-run", *options)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_composition_gaps_follow_the_kind_of_file(self) -> None:
        author = {"agent": "CaseWriter", "model": "q/writer"}

        def case(i: str, category: str, **fields: str) -> dict:
            return {
                "id": i,
                "prompt": i,
                "category": category,
                "author": author,
                **fields,
            }

        cases = {
            "evals": [
                case("c", "control"),
                case("r", "routine"),
                case("h", "challenge"),
                case("s", "boundary", family="pay", side="stop"),
                case("p", "boundary", family="pay", side="proceed"),
            ],
            "triggers": [
                {"query": f"{side} {i}", "should_trigger": side, "author": author}
                for side, n in ((True, 4), (False, 3))
                for i in range(n)
            ],
        }
        dev = (
            "composition (dev set): control 1, routine 1, challenge 1, boundary 2",
            "warning: control has 1 of at least 2 cases",
            "warning: routine has 1 of at least 3 cases",
            "warning: challenge has 1 of at least 3 cases",
            "note: boundary has 2 cases; a dev set aims for 4",
            "note: 1 boundary pairs; a dev set aims for 2",
            "triggers: should load 4, near miss 3",
            "warning: 4 should-load queries of at least 5",
            "warning: 3 near-miss queries of at least 5",
        )
        batch = (
            "composition (held-out batch): control 1, routine 1, challenge 1, boundary 2",
            "warning: challenge has 1 of at least 2 cases",
            "triggers: should load 4, near miss 3",
            "warning: 3 near-miss queries of at least 4",
        )
        for kind, evals, data, lines in (
            ("dev", self.evals, cases, dev),
            (
                "batch",
                self.root / "heldout-1/evals.json",
                {"heldout": True, **cases},
                batch,
            ),
        ):
            with self.subTest(kind=kind):
                self.evals = evals
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(data, "--dry-run")
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                gaps = [
                    line
                    for line in res.stdout.splitlines()
                    if line.startswith(("composition", "warning", "note", "triggers:"))
                ]
                self.assertEqual(gaps, list(lines))

    def test_trigger_accuracy_needs_a_conclusive_query_on_each_side(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {"triggers": [{"query": "probe success", "should_trigger": True}]},
            command="triggers",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers/with/triggers.json").read_text())
        self.assertEqual(
            (report["accuracy"], report["withheld"]),
            (None, "no conclusive near-miss query"),
        )
        self.assertEqual(
            (report["should_load"], report["near_misses"]),
            (
                {"correct": 1, "inconclusive": 0, "of": 1},
                {"correct": 0, "inconclusive": 0, "of": 0},
            ),
        )
        self.assertIn("Trigger accuracy (with) withheld", res.stdout)

    def skill_with_triggers(self) -> dict:
        """A skill target and an eval file with two cases and two trigger queries."""
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        return {
            "evals": [{"id": "one", "prompt": "go"}, {"id": "two", "prompt": "go"}],
            "triggers": [
                {"query": "probe success", "should_trigger": True},
                {"query": "probe failed", "should_trigger": False},
            ],
        }

    def test_run_probes_triggers_for_every_arm_with_the_target(self) -> None:
        res = self.cli(self.skill_with_triggers(), arms=("without", "with"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers/with/triggers.json").read_text())
        self.assertEqual(
            [row["verdict"] for row in report["queries"]], ["loaded", "unloaded"]
        )
        self.assertEqual(
            list((self.out / "triggers").iterdir()), [self.out / "triggers/with"]
        )
        self.assertIn("Trigger accuracy (with): 1.0000", res.stdout)
        self.assertTrue((self.out / "runs/two/without-1/metrics.json").is_file())

    def test_the_cases_index_is_written_while_probes_still_run(self) -> None:
        self.env["PROBE_AFTER"] = str(self.out / "index.json")
        res = self.cli(
            self.skill_with_triggers(), "--max-cost", "0.5"
        )  # all fit at once
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        seen = (self.out / "index.json.seen").read_text()
        self.assertNotEqual(seen, "missing")
        self.assertEqual(json.loads(seen)["pending"], "trigger probes")
        self.assertIn("Cases done", res.stdout)
        self.assertNotIn("pending", json.loads((self.out / "index.json").read_text()))

    def test_a_probe_that_trips_the_guard_after_the_cases_withholds_their_metrics(
        self,
    ) -> None:
        self.env["PROBE_AFTER"] = str(self.out / "index.json")
        self.env["PROBE_TOUCH"] = str(self.repo / "edited")
        res = self.cli(self.skill_with_triggers(), "--max-cost", "0.5")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("Cases done", res.stdout)
        self.assertIn(
            "Check results incomplete: files outside the trial changed", res.stdout
        )

    def test_run_skips_probes_for_eval_selection(self) -> None:
        res = self.cli(self.skill_with_triggers(), "--eval", "one")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse((self.out / "triggers").exists())

    def test_limit_applies_to_cases_and_queries(self) -> None:
        res = self.cli(self.skill_with_triggers(), "--limit", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual([p.name for p in (self.out / "runs").iterdir()], ["one"])
        report = json.loads((self.out / "triggers/with/triggers.json").read_text())
        self.assertEqual([row["query"] for row in report["queries"]], ["probe success"])

    def test_run_dry_run_preflights_probes(self) -> None:
        res = self.cli(self.skill_with_triggers(), "--dry-run", model=None)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("dry run ok:", res.stdout)

    def test_a_probe_the_budget_cannot_cover_stops_the_run_before_any_session(
        self,
    ) -> None:
        data = self.skill_with_triggers()
        data["evals"] = [{"id": "one", "prompt": "go", "env": {"COST": "2.5"}}]
        first = self.cli(data, "--eval", "one", out=self.out.parent / "spend")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        res = self.run_trial(
            "--max-cost", "0.5"
        )  # $0.50 left: the case fits, a probe never will
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("less than one run's cap $1.00", res.stdout)
        self.assertFalse((self.out / "runs/one").exists(), "no session ran")

    def test_triggers_refuse_guidance_never_chosen_from_a_listing(self) -> None:
        for path, front, message in (
            ("skills/example/SKILL.md", "hide: true", "not listed to the model"),
            ("skills/example/SKILL.md", "hide: true # private", "not listed"),
            (
                "skills/example/SKILL.md",
                "disable-model-invocation: true",
                "not listed to the model",
            ),
            (".omp/rules/example.md", "alwaysApply: true", "alwaysApply"),
            (".omp/rules/example.md", "globs: ['*.py']", "without a description"),
        ):
            with self.subTest(front=front):
                description = "" if "globs" in front else "description: Use it.\n"
                target = write(
                    self.repo / path, f"---\nname: example\n{description}{front}\n---\n"
                )
                self.target = target.parent if target.name == "SKILL.md" else target
                res = self.cli(
                    {"triggers": [{"query": "go", "should_trigger": True}]},
                    "--dry-run",
                    command="triggers",
                    model=None,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertNotIn("dry run ok", res.stdout)
                self.assertEqual(list(self.out.iterdir()), [], "--out stays reusable")

    def test_triggers_check_the_listing_of_the_arm_they_run(self) -> None:
        skill = write(
            self.repo / "skills/example/SKILL.md",
            "---\nname: example\ndescription: Use it.\nhide: true\n---\n",
        )
        workspace.commit_all(self.repo, "hidden at HEAD")
        skill.write_text("---\nname: example\ndescription: Use it.\n---\n")
        self.target = skill.parent
        data = {"triggers": [{"query": "go", "should_trigger": True}]}
        for arm, refusal in (
            ("old=HEAD", "old=HEAD arm: a skill with disable-model-invocation or hide"),
            ("without", "use --arm with or old=<git-rev>"),
            ("with", None),
        ):
            with self.subTest(arm=arm):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    data, "--dry-run", command="triggers", model=None, arms=(arm,)
                )
                if refusal:
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn(refusal, res.stderr)
                    self.assertNotIn("dry run ok", res.stdout)
                else:
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertIn("dry run ok", res.stdout)

    def test_recheck_hides_only_the_skills_the_without_arm_hid(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        write(self.agent / "skills/shared/SKILL.md", "---\nname: shared\n---\n")
        write(
            self.agent / "rules/shared.md",
            "---\ndescription: d\n---\nRead skill://example first.\n",
        )
        neighbor = {
            "name": "neighbor skill installed",
            "run": 'dir="$(dirname "${PI_CONFIG_FILES##*:}")";'
            ' test -f "$dir/arm/skills/shared/SKILL.md"',
        }
        data = {"evals": [{"id": "one", "prompt": "go", "checks": [neighbor]}]}
        res = self.cli(data, "--hide-references", arms=("without",))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(
            index["arms_setup"], {"hidden_skills": [], "hidden_rules": ["shared"]}
        )
        checks = self.out / "runs/one/without-1/checks.json"
        self.assertTrue(json.loads(checks.read_text())[0]["passed"])
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(json.loads(checks.read_text())[0]["passed"])

    def test_an_undecided_check_withholds_the_check_metric(self) -> None:
        checks = [{"name": "a", "run": "true"}, {"name": "b", "run": "exit 125"}]
        res = self.cli({"evals": [{"id": "one", "prompt": "go", "checks": checks}]})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Check results incomplete: a check could not decide", res.stdout)

    def test_a_failing_setup_stops_the_run_and_keeps_the_index(self) -> None:
        res = self.cli({"evals": [{"id": "one", "prompt": "go", "setup": "exit 3"}]})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("setup failed (one): exit 3", res.stdout)
        index = json.loads((self.out / "index.json").read_text())
        self.assertTrue(index["runs"][0]["status"].startswith("error:"), index)

    def planted_fsmonitor(self) -> tuple[Path, str]:
        """A marker host git would create, and a setup line that points a .git/config's
        fsmonitor at the script creating it."""
        marker = self.root / "ran"
        script = write(self.root / "planted.sh", f"#!/bin/sh\ntouch {marker}\n")
        script.chmod(0o755)
        return marker, f"printf '[core]\\n\\tfsmonitor = %s\\n' {script} >> .git/config"

    def test_a_setup_built_root_history_is_kept_and_sanitized(self) -> None:
        marker, plant = self.planted_fsmonitor()
        setup = (
            "git init -q && git -c user.email=s@x -c user.name=s commit -q "
            f"--allow-empty -m setup-history && {plant}"
        )
        history = {
            "name": "setup history kept below the arm commit",
            "run": 'git log --format=%s "$TRIAL_BASE" | grep -qx setup-history'
            ' && test "$(git rev-list --count "$TRIAL_BASE")" = 3',
        }
        data = {
            "evals": [
                {"id": "one", "prompt": "go", "setup": setup, "checks": [history]}
            ]
        }
        for options in (("--dry-run",), ()):
            with self.subTest(options=options):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(data, *options)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(
            json.loads((self.out / "runs/one/with-1/checks.json").read_text())[0][
                "passed"
            ]
        )
        self.assertIn("+", (self.out / "runs/one/with-1/diff.patch").read_text())
        self.assertFalse(marker.exists(), "host git ran the planted fsmonitor")

    def test_a_setup_git_dir_that_reaches_elsewhere_is_refused(self) -> None:
        marker, plant = self.planted_fsmonitor()
        for setup, message in (
            (
                f"mkdir -p sub/.git && {plant.replace('.git/', 'sub/.git/')}",
                "setup created sub/.git (one): a fixture is a plain tree",
            ),
            ("ln -s /tmp .git", "setup created .git (one): a fixture is a plain tree"),
            (
                f"git init -q && {plant} && echo /tmp > .git/objects/info/alternates",
                "objects/info/alternates redirects git to another repository",
            ),
            (
                f"git init -q && {plant} && echo /tmp > .git/commondir",
                "commondir redirects git to another repository",
            ),
            (
                f"git init -q && {plant} && ln -s /tmp .git/objects/ab",
                "objects/ab is a link inside the copy's .git",
            ),
        ):
            with self.subTest(setup=setup):
                shutil.rmtree(self.out, ignore_errors=True)
                data = {"evals": [{"id": "one", "prompt": "go", "setup": setup}]}
                res = self.cli(data, "--dry-run")
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertNotIn("Traceback", res.stderr)
                self.assertIn(message, res.stdout)
                self.assertFalse(marker.exists(), "host git ran the planted fsmonitor")

    def test_refuses_a_repo_that_is_not_on_this_machine(self) -> None:
        missing = self.root / "no-such-repo"
        for data in (
            {"evals": [{"id": "one", "prompt": "go", "repo": str(missing)}]},
            {
                "repo": str(self.repo),
                "rev": "no-such-rev",
                "evals": [{"id": "one", "prompt": "go"}],
            },
        ):
            with self.subTest(data=data):
                res = self.cli(data, "--dry-run")
                self.assertNotEqual(res.returncode, 0)
                self.assertNotIn("Traceback", res.stderr)
                self.assertIn("is not a commit in a git repository", res.stderr)
                self.assertFalse(self.out.exists())

    def test_recheck_exposes_the_saved_session_to_checks(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        data["evals"][0]["checks"] = [
            {
                "name": "session",
                "run": 'dir="$(dirname "${PI_CONFIG_FILES##*:}")";'
                ' test -f "$dir/session/main.jsonl"',
            }
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = json.loads((self.out / "runs/one/with-1/checks.json").read_text())
        self.assertTrue(checks[0]["passed"], checks)

    def test_checks_see_the_commit_before_the_agent_ran(self) -> None:
        moved = {"name": "base", "run": 'test "$(git rev-parse HEAD^)" = "$TRIAL_BASE"'}
        case = {"id": "one", "prompt": "go", "env": {"MOVE_HEAD": "1"}}
        res = self.cli({"evals": [{**case, "checks": [moved]}]})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = self.out / "runs/one/with-1/checks.json"
        self.assertTrue(json.loads(checks.read_text())[0]["passed"], "agent committed")

        shutil.rmtree(self.out)
        still = {"name": "base", "run": 'test "$(git rev-parse HEAD)" = "$TRIAL_BASE"'}
        data = {"evals": [{"id": "one", "prompt": "go", "checks": [still]}]}
        self.assertEqual(self.cli(data).returncode, 0)
        replay = json.loads((self.out / "runs/one/with-1/replay.json").read_text())
        self.assertRegex(replay["base"], r"^[0-9a-f]{40}$")
        data["evals"][0]["checks"] = [{**still, "name": "base on replay"}]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(json.loads(checks.read_text())[0]["passed"], "replayed")

    def test_setup_reaches_the_eval_set_and_trial_scripts(self) -> None:
        write(self.evals.parent / "seed.txt", "seed\n")
        setup = 'cp "$EVAL_SET_DIR/seed.txt" . && test -f "$TRIAL_SCRIPTS/report.py"'
        res = self.cli(
            {"evals": [{"id": "one", "prompt": "go", "setup": setup}]}, "--dry-run"
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_the_index_records_every_key_that_shapes_a_session(self) -> None:
        fixture = write(self.root / "fixture/seed", "x").parent
        data = {
            "fixture": fixture.name,
            "env": {"TOP": "1"},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "setup": "true",
                    "max_time": "15m",
                },
                {"id": "two", "prompt": "go"},
            ],
        }
        res = self.cli(data, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        specs = json.loads((self.out / "index.json").read_text())["evals"]
        self.assertEqual(
            {k: specs["one"][k] for k in ("fixture", "setup", "max_time", "env")},
            {
                "fixture": "fixture",
                "setup": "true",
                "max_time": "15m",
                "env": eval_env_hash({"env": {"TOP": "1"}}),
            },
        )
        self.assertEqual(specs["two"]["max_time"], "20m")

    def test_approve_prints_the_plan_and_records_the_answer(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {
            "evals": [
                {
                    "id": "one",
                    "category": "routine",
                    "family": "greet",
                    "origin": "session 2026-11-02",
                    "author": {"agent": "CaseWriter", "model": "q/writer"},
                    "prompt": "say hello\nto the team",
                    "baseline_prompt": "say hello",
                    "expectations": ["greets the team by name"],
                    "checks": [{"name": "greeted", "run": "true"}],
                    "setup": "echo seeded > seed",
                    "max_time": "5m",
                }
            ],
            "triggers": [{"query": "probe greeting", "should_trigger": True}],
        }
        self.write_evals(data)
        options = ("--reps", "2", "--iterations", "3", "--budget", "4.5")
        both = ("without", "with")
        res = self.approve(*options, arms=both, answer=None)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Sessions: 1 cases", res.stdout)
        receipt = re.search(r"^Receipt: (\S+)$", res.stdout, re.MULTILINE)
        self.assertIsNotNone(receipt, res.stdout)
        self.assertFalse(self.state_db().exists(), "a preview approves nothing")
        res = self.approve(*options, arms=both, answer="")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--answer is empty", res.stderr)
        self.assertFalse(
            self.state_db().exists(), "nothing approved with an empty answer"
        )
        res = self.approve(*options, arms=both, answer="yes, go")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for line in (
            f"Dev set: {self.evals.resolve()}",
            (
                "one: category routine, family greet, author CaseWriter (q/writer), "
                "origin session 2026-11-02"
            ),
            "  prompt: say hello\n    to the team",
            "  baseline_prompt: say hello",
            "  expectations:\n    - greets the team by name",
            "  checks: greeted",
            "  starts from: an empty directory",
            "  setup: echo seeded > seed",
            "  max_time: 5m",
            "  should load, author -: probe greeting",
            "warning: routine has 1 of at least 3 cases",
            (
                "Sessions: 1 cases x 2 arms x 2 reps x 3 iterations = 12, plus 1 queries "
                "x 2 reps x 3 iterations x 1 arms with the target = 6; 18 in total"
            ),
            (
                "In flight: up to 8 sessions x $3.00, the largest cap = $24.00 reserved; "
                "approve the expected spend plus $24.00"
            ),
            f"Target: {self.target.resolve()}",
            "Arms: without, with",
            "Per-session cap: $3",
            "Isolation: none (--no-sandbox: sessions run on the host as you)",
            f"approved: plan {self.plan}",
        ):
            self.assertIn(line, res.stdout)
        with contextlib.closing(state.connect(self.state_db())) as db:
            plan = state.load_plan(db, self.plan)
        self.assertEqual(
            (plan.model, plan.arms, plan.reps, plan.iterations, plan.budget),
            (
                "p/test",
                [
                    {"label": "without", "commit": None},
                    {"label": "with", "commit": None},
                ],
                2,
                3,
                Decimal("4.5"),
            ),
        )
        self.assertEqual((plan.goal, plan.answer), ("does it help", "yes, go"))

    def record(self, receipt: str, *arms: str) -> subprocess.CompletedProcess:
        """`approve --receipt --answer` alone, as an agent retrying the recording runs it."""
        return subprocess.run(
            [
                sys.executable, trial.__file__, "approve",
                *("--target", str(self.target), "--evals", str(self.evals)),
                *("--model", "p/test", "--reps", "1", "--budget", "3"),
                *("--iterations", "1", "--goal", "does it help", "--no-sandbox"),
                *(part for arm in arms for part in ("--arm", arm)),
                *("--receipt", receipt, "--answer", "yes"),
            ],
            env=self.env, capture_output=True, text=True, check=False,
        )  # fmt: skip

    def test_a_receipt_records_one_plan_for_the_plan_it_showed(self) -> None:
        self.write_evals({"evals": [{"id": "one", "prompt": "go"}]})
        preview = self.approve(answer=None)
        receipt = re.search(r"^Receipt: (\S+)$", preview.stdout, re.MULTILINE)[1]
        first, retried = self.record(receipt, "with"), self.record(receipt, "with")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(
            re.search(r"approved: plan \d+", first.stdout)[0],
            re.search(r"approved: plan \d+", retried.stdout)[0],
            "a retried recording mints no second budget",
        )
        changed = self.record(receipt, "with", "without")
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("the plan changed since the preview", changed.stderr)
        twice = self.approve(arms=("with", "with"))
        self.assertNotEqual(twice.returncode, 0)
        self.assertIn("--arm with given twice", twice.stderr)

    def test_an_old_arm_installs_the_commit_the_user_approved(self) -> None:
        self.write_evals({"evals": [{"id": "one", "prompt": "go"}]})
        approved = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(self.approve(arms=("old=HEAD", "with")).returncode, 0)
        write(self.target, "Example, committed candidate")
        workspace.commit_all(self.repo, "candidate")
        res = self.run_trial(arms=("old=HEAD", "with"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(index["arm_commits"], {"old=HEAD": approved})
        installed = next((self.out / "arms").glob("old*/**/example.md"))
        self.assertEqual(installed.read_text(), "Example")

    def test_a_paid_invocation_runs_only_what_the_user_approved(self) -> None:
        write(self.root / "fixture/seed", "v1")
        script = write(self.root / "checks/ok.sh", "exit 0\n")
        case = {
            "id": "one",
            "prompt": "go",
            "fixture": "fixture",
            "expectations": ["says done"],
            "checks": [{"name": "ok", "run": 'sh "$EVAL_SET_DIR/checks/ok.sh"'}],
        }
        data = {"evals": [case]}
        self.write_evals(data)
        res = self.run_trial()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refused: a paid run needs --plan", res.stderr)
        self.assertIn(trial.APPROVE_FIX, res.stderr)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.approve().returncode, 0)
        changed = "changed since its approval"
        for label, change, undo, options, message in (
            (
                "expectation",
                lambda: self.write_evals(
                    {"evals": [{**case, "expectations": ["says finished"]}]}
                ),
                lambda: self.write_evals(data),
                (),
                changed,
            ),
            (
                "fixture",
                lambda: write(self.root / "fixture/seed", "v2"),
                lambda: write(self.root / "fixture/seed", "v1"),
                (),
                changed,
            ),
            (
                "check command",
                lambda: self.write_evals(
                    {"evals": [{**case, "checks": [{"name": "ok", "run": "true"}]}]}
                ),
                lambda: self.write_evals(data),
                (),
                changed,
            ),
            (
                "check script",
                lambda: write(script, "exit 0  # loosened\n"),
                lambda: write(script, "exit 0\n"),
                (),
                changed,
            ),
            ("model", None, None, ("--model", "p/other"), "--model p/other is not"),
            ("arm", None, None, ("--arm", "without"), "--arm without is not approved"),
            ("reps", None, None, ("--reps", "2"), "--reps 2 exceeds the approved 1"),
            (
                "cap",
                None,
                None,
                ("--max-cost", "5"),
                "--max-cost 5 exceeds the approved 3",
            ),
            (
                "access",
                None,
                None,
                ("--hide-references",),
                "--hide-references is not in the plan",
            ),
        ):
            with self.subTest(label):
                if change is not None:
                    change()
                res = self.run_trial(*options)
                self.assertNotEqual(res.returncode, 0, res.stdout)
                self.assertIn(message, res.stderr)
                self.assertIn(trial.APPROVE_FIX, res.stderr)
                self.assertFalse(self.out.exists())
                if undo is not None:
                    undo()
        res = self.run_trial()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(
            "checks: 1/1 passed in 1 runs; checks only: grade, then report, "
            "before calling a case passed",
            res.stdout,
        )
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(
            {k: index[k] for k in ("heldout", "spent", "evals_file", "target_id")},
            {
                "heldout": False,
                "spent": False,
                "evals_file": str(self.evals.resolve()),
                "target_id": evalfile.target_id(self.target),
            },
        )
        self.assertEqual(index["plan_id"], self.plan)
        self.assertEqual(
            {k: index["approval"][k] for k in ("model", "reps", "budget", "goal")},
            {"model": "p/test", "reps": 1, "budget": 3.0, "goal": "does it help"},
        )
        self.assertEqual(index["spent_usd"], 0.0)
        dry = self.cli(data, "--dry-run", out=self.out.parent / "dry")
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertIsNone(
            json.loads((self.out.parent / "dry/index.json").read_text())["approval"]
        )

    def test_triggers_need_the_approval_too(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {"triggers": [{"query": "probe success", "should_trigger": True}]}
        self.write_evals(data)
        res = self.run_trial(command="triggers")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refused: a paid triggers needs --plan", res.stderr)
        res = self.cli(data, command="triggers")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers/with/triggers.json").read_text())
        self.assertEqual(report["approval"]["model"], "p/test")

    def test_recheck_is_free_records_the_change_and_the_next_paid_run_refuses(
        self,
    ) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        stricter = {"name": "ok", "run": "test -f seed"}
        data["evals"][0]["checks"] = [stricter]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        (record,) = map(json.loads, (run / "rechecks.jsonl").read_text().splitlines())
        loose = {"name": "ok", "run": "true"}
        self.assertEqual(
            (record["before"], record["after"]),
            (
                [
                    {
                        "name": "ok",
                        "id": evalfile.check_id(loose, self.root),
                        "passed": True,
                    }
                ],
                [
                    {
                        "name": "ok",
                        "id": evalfile.check_id(stricter, self.root),
                        "passed": False,
                    }
                ],
            ),
        )
        res = self.run_trial(out=self.out.parent / "2")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("changed since its approval", res.stderr)

    def batch(self, k: int, **fields: object) -> dict:
        """A held-out batch heldout-<k> beside a dev set, with one case by CaseWriter."""
        self.evals = self.root / f"evals/demo/heldout-{k}/evals.json"
        author = {"agent": "CaseWriter", "model": "q/writer"}
        case = {"id": f"b{k}", "prompt": f"fresh task {k}", "author": author}
        return {"heldout": True, "evals": [case], **fields}

    def batch_row(self) -> tuple[str | None, str | None]:
        """The registered batch's bound candidate and full-run owner."""
        with contextlib.closing(sqlite3.connect(self.state_db())) as db:
            return db.execute(
                "SELECT target_id, full_run FROM batches WHERE id = ?",
                (self.batches[self.evals.resolve()],),
            ).fetchone()

    def test_a_held_out_batch_decides_one_candidate(self) -> None:
        data = self.batch(1)
        data["evals"].append({**data["evals"][0], "id": "b1-other", "prompt": "other"})
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        first = evalfile.target_id(self.target)
        self.assertEqual(self.batch_row()[0], first)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual((index["heldout"], index["target_id"]), (True, first))
        res = self.cli(data, out=self.out.parent / "again")
        self.assertNotEqual(res.returncode, 0, "a held-out batch gets one full run")
        self.assertIn("already had its full run", res.stderr)
        res = self.run_trial("--limit", "999", out=self.out.parent / "limited")
        self.assertIn("already had its full run", res.stderr, "a limit covering it all")
        res = self.run_trial("--eval", "b1", out=self.out.parent / "rerun")
        self.assertEqual(res.returncode, 0, "the same candidate may rerun a case")
        self.target.write_text("Example, revised")
        refusal = f"this batch already decided candidate {first}; write a fresh batch"
        elsewhere = self.root / "elsewhere/iteration-1"
        res = self.cli(data, out=elsewhere)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(refusal, res.stderr)
        self.assertFalse(elsewhere.exists())
        data["evals"][0]["expectations"] = ["a changed, re-approved criterion"]
        res = self.cli(data, out=elsewhere)  # cli approves the changed batch first
        self.assertIn(refusal, res.stderr)
        self.assertEqual(self.batch_row()[0], first)
        res = self.cli(self.batch(2), out=elsewhere)
        self.assertEqual(res.returncode, 0, "a fresh batch decides the new candidate")

    def test_a_held_out_run_that_starts_no_session_leaves_its_full_run(self) -> None:
        data = self.batch(1)
        res = self.cli(data, "--max-cost", "100")  # more than the approved budget
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("less than one run's cap $100.00", res.stdout)
        self.assertIsNone(self.batch_row()[1])
        res = self.cli(data, out=self.out.parent / "funded")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIsNotNone(self.batch_row()[1])

    def test_a_held_out_run_whose_setup_fails_leaves_its_full_run(self) -> None:
        data = self.batch(1)
        data["evals"][0]["setup"] = "exit 3"
        res = self.cli(data)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("setup", res.stdout + res.stderr)
        self.assertIsNone(self.batch_row()[1])
        del data["evals"][0]["setup"]
        res = self.cli(data, out=self.out.parent / "fixed")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIsNotNone(self.batch_row()[1])

    def test_a_held_out_run_whose_baseline_fails_leaves_its_full_run(self) -> None:
        data = self.batch(1)
        data["evals"][0]["setup"] = (
            "echo secret > key.txt && echo key.txt > .gitignore && chmod 000 key.txt"
        )
        res = self.cli(data)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("arm commit failed (b1)", res.stdout + res.stderr)
        self.assertIsNone(self.batch_row()[1])

    def test_an_unregistered_batch_is_refused_not_registered(self) -> None:
        data = self.batch(1)
        self.assertEqual(self.cli(data).returncode, 0)
        lost = self.state_home()  # the database is lost, or this is another machine
        self.env["XDG_STATE_HOME"] = lost
        again = self.register()
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("is already registered as batch", again.stderr)
        self.assertEqual(self.approve().returncode, 0, "approving reads only the file")
        res = self.run_trial(out=self.out.parent / "lost")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("is not registered in", res.stderr)
        self.assertIn(
            "retire this batch and write a fresh heldout-<K> batch", res.stderr
        )

    def test_an_edited_candidate_is_refused_before_any_claim(self) -> None:
        data = self.batch(1)
        self.write_evals(data)
        self.register()
        self.write_evals(data)
        self.assertEqual(self.approve().returncode, 0)
        self.target.write_text("Example, edited after approval")
        res = self.run_trial()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("the candidate changed since its approval", res.stderr)
        self.assertEqual(self.batch_row(), (None, None))
        self.assertEqual(self.sessions(), [])

    def test_a_spent_batch_refuses_paid_runs(self) -> None:
        data = self.batch(1, spent=True)
        res = self.cli(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("is spent: it decided a candidate", res.stderr)
        self.assertEqual(self.batch_row()[0], None, "a spent batch binds no candidate")
        res = self.cli(data, "--dry-run", model=None)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("warning: this batch is spent", res.stdout)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual((index["heldout"], index["spent"]), (True, True))

    def test_approve_refuses_a_batch_that_repeats_other_files_or_runs_twice(
        self,
    ) -> None:
        dev = {
            "evals": [
                {"id": "d1", "prompt": "Pay the  INVOICE", "family": "pay"},
                {"id": "d2", "prompt": "list files"},
            ],
            "triggers": [{"query": "Draft the notes", "should_trigger": True}],
        }
        write(self.root / "evals/demo/evals.json", json.dumps(dev))
        write(self.root / "evals/demo/notes.json", json.dumps({"not": "an eval file"}))
        self.write_evals(self.batch(1))
        author = {"agent": "CaseWriter", "model": "q/writer"}
        batch = self.batch(2)
        batch["evals"] += [
            {"id": "d1", "prompt": "new", "author": author},
            {"id": "x", "prompt": "pay the invoice", "family": "pay", "author": author},
            {"id": "y", "prompt": "Fresh task 1", "author": author},
        ]
        batch["triggers"] = [
            {"query": "draft the notes", "should_trigger": True, "author": author}
        ]
        self.write_evals(batch)
        res = self.approve()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(
            "the batch shares with evals.json: id 'd1'; family 'pay'; prompt or query "
            "'draft the notes', 'pay the invoice'",
            res.stderr,
        )
        self.assertIn(
            "the batch shares with heldout-1/evals.json: prompt or query 'fresh task 1'",
            res.stderr,
        )
        self.write_evals(self.batch(2))
        res = self.approve()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("register the batch first: trial.py register", res.stderr)
        self.assertEqual(self.register().returncode, 0)
        self.write_evals(self.batch(2))
        res = self.approve("--iterations", "2")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("a held-out batch decides once: --iterations 1", res.stderr)
        res = self.approve("--model", "q/writer")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(
            "author CaseWriter shares the executor's model q/writer", res.stdout
        )
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("shares the executor's model", res.stdout)
        res = self.cli({**self.batch(2), "rule_cases": []}, "--dry-run")
        self.assertIn("a held-out batch has no rule_cases", res.stderr)

    @unittest.skipUnless(SANDBOX, "bwrap and pasta cannot start a sandbox here")
    def test_setup_runs_in_the_sandbox_without_the_host(self) -> None:
        self.evals = (
            self.root / "evals/evals.json"
        )  # the sandbox guard watches its directory
        host_only = tempfile.TemporaryDirectory()  # under /tmp: empty in the sandbox
        self.addCleanup(host_only.cleanup)
        secret = write(Path(host_only.name) / "secret", "host only")
        self.env["TRIAL_HOST_ONLY"] = "from the host"
        quoted = shlex.quote(str(secret))
        inside = (
            f'test ! -e {quoted} && test -z "${{TRIAL_HOST_ONLY:-}}"'
            ' && test -r "$EVAL_SET_DIR/evals.json" && echo seeded > seed'
        )
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "setup": inside,
                    "checks": [{"name": "seeded", "run": "test -f seed"}],
                },
                {"id": "two", "prompt": "go", "setup": f"cat {quoted}"},
            ]
        }
        self.write_evals(data)
        for sandboxed in (True, False):
            with self.subTest(sandboxed=sandboxed):
                out = self.out.parent / ("sandbox" if sandboxed else "host")
                isolation = (
                    ("--sandbox-ro", str(self.root / "bin"))
                    if sandboxed
                    else ("--no-sandbox",)
                )
                res = subprocess.run(
                    [
                        sys.executable,
                        trial.__file__,
                        "run",
                        *("--target", str(self.target), "--evals", str(self.evals)),
                        *("--out", str(out), "--arm", "with", "--jobs", "1"),
                        *("--model", "p/test", "--dry-run"),
                        *isolation,
                    ],
                    env=self.env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if sandboxed:
                    self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                    self.assertIn("setup failed (two): exit 1", res.stdout)
                else:  # on the host the first setup sees the host and fails
                    self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                    self.assertIn("setup failed (one): exit 1", res.stdout)

    @unittest.skipUnless(SANDBOX, "bwrap and pasta cannot start a sandbox here")
    def test_setup_reads_what_it_names_beside_the_eval_set(self) -> None:
        self.evals = self.root / "evals/demo/evals.json"
        write(self.root / "evals/shared/seed.txt", "seed")
        setup = 'cp "$EVAL_SET_DIR/../shared/seed.txt" .'
        self.write_evals({"evals": [{"id": "one", "prompt": "go", "setup": setup}]})
        res = subprocess.run(
            [
                sys.executable,
                trial.__file__,
                "run",
                *("--target", str(self.target), "--evals", str(self.evals)),
                *("--out", str(self.out), "--arm", "with", "--jobs", "1"),
                *("--model", "p/test", "--dry-run"),
                *("--sandbox-ro", str(self.root / "bin")),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("dry run ok", res.stdout)

    @unittest.skipUnless(SANDBOX, "bwrap and pasta cannot start a sandbox here")
    def test_a_writable_cache_that_expands_into_a_protected_tree_is_refused(
        self,
    ) -> None:
        # ${TRIAL_COPY}/../.. is the scratch root the trial copies live in; the eval
        # directory below it is protected, though the pre-run placeholder misses it.
        work = workspace.prepare_work({}, self.root)
        scratch = work.parent.parent
        workspace.cleanup_run_work(work)
        if not self.root.is_relative_to(scratch):
            self.skipTest("the eval directory is not under the trial copies' root")
        self.evals = self.root / "evals/evals.json"
        bind = "${TRIAL_COPY}/../../" + str(self.evals.parent.relative_to(scratch))
        self.write_evals(
            {
                "evals": [
                    {"id": "one", "prompt": "go", "env": {"CARGO_TARGET_DIR": bind}}
                ]
            }
        )
        res = subprocess.run(
            [
                sys.executable,
                trial.__file__,
                "run",
                *("--target", str(self.target), "--evals", str(self.evals)),
                *(
                    "--out",
                    str(self.out),
                    "--arm",
                    "with",
                    "--dry-run",
                    "--model",
                    "p/test",
                ),
                *("--sandbox-ro", str(self.root / "bin")),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(f"overlaps {self.evals.parent.resolve()}", res.stdout)
        self.assertNotIn("dry run ok", res.stdout)


class JobOrder(unittest.TestCase):
    def metrics(self, out: Path, eval_id: str, *seconds: float) -> None:
        for i, s in enumerate(seconds, 1):
            write(
                out / f"runs/{eval_id}/with-{i}/metrics.json",
                json.dumps({"seconds": s}),
            )

    def test_cases_with_history_run_longest_first(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.metrics(Path(d) / "iteration-1", "quick", 10, 12, 500)
            self.metrics(Path(d) / "iteration-1", "slow", 300, 320)
            estimates = trial.duration_estimates(
                Path(d) / "iteration-2", ["quick", "slow"]
            )
            self.assertEqual(estimates, {"quick": 12, "slow": 310})
            evals = [{"id": "quick"}, {"id": "slow"}]
            self.assertEqual(
                [e["id"] for e in trial.job_order(evals, estimates)], ["slow", "quick"]
            )

    def test_cases_without_history_use_their_max_time(self) -> None:
        evals = [
            {"id": "a", "max_time": "1m"},
            {"id": "b", "max_time": "30m"},
            {"id": "c"},
        ]
        ordered = trial.job_order(evals, {"a": 400})
        self.assertEqual(
            [e["id"] for e in ordered], ["b", "c", "a"]
        )  # 30m, the 20m default, 400 s

    def test_the_current_out_is_not_its_own_history(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.metrics(Path(d) / "iteration-2", "quick", 999)
            self.assertEqual(
                trial.duration_estimates(Path(d) / "iteration-2", ["quick"]), {}
            )

    def test_unreadable_history_counts_as_none(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            write(Path(d) / "iteration-1/runs/quick/with-1/metrics.json", '{"secon')
            self.assertEqual(
                trial.duration_estimates(Path(d) / "iteration-2", ["quick"]), {}
            )


class TtsrCases(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.rule = write(
            self.root / "rules/example.md", "---\ncondition: token\n---\n"
        )
        self.evals = self.root / "evals.json"

    def cases(self, *cases: dict) -> tuple[int | str, str]:
        self.evals.write_text(json.dumps({"rule_cases": cases}))
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            self.assertRaises(SystemExit) as stopped,
        ):
            trial.cmd_rules(argparse.Namespace(target=self.rule, evals=self.evals))
        return stopped.exception.code, output.getvalue()

    def result(self, *rules: str, fires: bool = False) -> subprocess.CompletedProcess:
        entries = [{"name": name, "matched": {"regex": ["token"]}} for name in rules]
        return subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {
                    "triggered": entries if fires else [],
                    "notTriggered": [] if fires else entries,
                }
            ),
            "",
        )

    def test_judged_rule_preserves_other_frontmatter_and_respects_scope(self) -> None:
        prefix = b"---\r\ncondition:\r\n  - token\r\n"
        suffix = b"\r\n# scope comment\r\nscope: 'tool:edit(src/*.rs)'\r\n---\r\nquestion: body\r\n"
        original = prefix + b"question: >-\r\n  line one\r\n  line two\r\n" + suffix
        self.rule.write_bytes(original)

        def ttsr(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
            isolated = Path(cmd[cmd.index("--rule") + 1])
            self.assertNotEqual(isolated, self.rule)
            self.assertEqual(isolated.read_bytes(), prefix + suffix)
            self.assertEqual(kwargs["input"], "token")
            return self.result(
                "example", fires=cmd[cmd.index("--path") + 1] == "src/a.rs"
            )

        with patch.object(subprocess, "run", side_effect=ttsr):
            code, out = self.cases(
                {"snippet": "token", "path": "docs/a.rs", "fires": False},
                {"snippet": "token", "path": "src/a.rs", "fires": True},
            )
        self.assertEqual(code, 0, out)
        self.assertIn("scope+prefilter; judge not run", out)
        self.assertIn("2/2 passed", out)
        self.assertNotIn("FAIL", out)
        self.assertEqual(self.rule.read_bytes(), original)

    def test_nested_cwd_replay_matches_scope_and_globs_on_different_paths(self) -> None:
        self.rule.write_text(
            "---\ncondition: token\nscope: 'tool:edit(src/**)'\n"
            "globs: ['**/pkg/src/**']\nquestion: Is this a violation?\n---\n"
        )
        path = "pkg/src/a.py"
        absolute = str(self.root / path)
        code, out = self.cases(
            {
                "snippet": "token",
                "path": path,
                "paths": ["src/a.py", absolute],
                "fires": True,
            },
            {"snippet": "token", "paths": [absolute], "fires": False},
            {"snippet": "token", "paths": ["src/a.py"], "fires": False},
        )
        self.assertEqual(code, 0, out)
        self.assertIn("3/3 passed (scope+prefilter; judge not run)", out)

    def test_uses_only_a_verdict_from_exactly_the_intended_rule(self) -> None:
        for names in ((), ("another",), ("example", "second")):
            with (
                self.subTest(names=names),
                patch.object(subprocess, "run", return_value=self.result(*names)),
            ):
                code, out = self.cases(
                    {"snippet": "other", "path": "src/a.rs", "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn("exactly", str(code) + out)

    def test_cases_without_expectations_print_verdicts_without_failing(self) -> None:
        with patch.object(
            subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {
                    "snippet": "-token",
                    "path": "src/a.rs",
                    "transcript": "one.jsonl",
                    "line": 7,
                },
                {
                    "snippet": "+token",
                    "path": "src/b.rs",
                    "transcript": "two.jsonl",
                    "line": 4,
                },
            )
        self.assertEqual(code, 0, out)
        self.assertIn("2 cases not scored", out)
        self.assertIn("2 fire offline", out)
        self.assertIn("UNSCORED FIRE: one.jsonl:L7 src/a.rs\n", out)
        self.assertIn("UNSCORED FIRE: two.jsonl:L4 src/b.rs\n", out)
        self.assertNotIn("-token", out)

    def test_wrong_expectation_fails(self) -> None:
        with patch.object(
            subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "token", "path": "src/a.rs", "fires": False}
            )
        self.assertEqual(code, 1)
        self.assertIn("expected quiet, got fires", out)

    def test_rejects_patch_envelopes_in_labelled_cases(self) -> None:
        for snippet in (
            "[src/a.rs#AAAA]\n+ token",
            "*** Begin Patch\n+ token",
            "*** Update File: src/a.rs",
            "*** Add File: src/a.rs",
            "token\nPUT >3:\n+ token",
            "PUT 12.=14:",
            "CUT 5*",
        ):
            with (
                self.subTest(snippet=snippet),
                patch.object(subprocess, "run", return_value=self.result("example")),
            ):
                code, out = self.cases(
                    {"snippet": snippet, "path": "src/a.rs", "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn(
                    "a rule case is what the matcher sees: the added lines of one file",
                    str(code) + out,
                )
        with patch.object(
            subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "PUT /api/orders", "source": "text", "fires": True}
            )
        self.assertEqual(code, 0, out)
        self.assertIn("1/1 passed", out)

    def test_one_bad_case_does_not_stop_the_others(self) -> None:
        with patch.object(
            subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "[a.rs#AAAA]", "path": "src/a.rs", "fires": True},
                {"snippet": "token", "path": "src/a.rs", "fires": True},
            )
        self.assertEqual(code, 1)
        self.assertIn("1/1 passed", out)
        self.assertIn("1 case(s) could not be tested", out)

    def test_only_exact_single_file_deliveries_are_scored(self) -> None:
        fires = {
            "src/a.rs": True,
            "src/b.rs": False,
            "src/c.rs": True,
            "src/d.rs": True,
        }
        with patch.object(
            subprocess,
            "run",
            side_effect=lambda cmd, **_kwargs: self.result(
                "example", fires=fires[cmd[cmd.index("--path") + 1]]
            ),
        ):
            code, out = self.cases(
                {
                    "snippet": "[pasted#AAAA]\ntoken",
                    "path": "src/a.rs",
                    "delivered": ["example"],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/b.rs",
                    "delivered": ["example"],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/c.rs",
                    "delivered": [],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/d.rs",
                    "delivered": [],
                    "delivery": "batch",
                },
            )
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("DIFF"), 2)
        self.assertIn("1 cases not scored", out)
        self.assertIn("offline agrees with live delivery on 1/3 single-file edits", out)

    def test_judged_rules_are_not_scored_against_live_delivery(self) -> None:
        self.rule.write_text("---\ncondition: token\nquestion: is it bad?\n---\n")
        with patch.object(
            subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {
                    "snippet": "token",
                    "path": "src/a.rs",
                    "delivered": [],
                    "delivery": "exact",
                }
            )
        self.assertEqual(code, 0, out)
        self.assertNotIn("DIFF", out)
        self.assertNotIn("agrees", out)

    def test_edit_and_write_cases_require_path(self) -> None:
        for tool in ("edit", "write"):
            with (
                self.subTest(tool=tool),
                patch.object(subprocess, "run", return_value=self.result("example")),
            ):
                code, out = self.cases(
                    {"snippet": "other", "tool": tool, "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn("requires path", str(code) + out)

    def test_refuses_fields_the_runner_cannot_read(self) -> None:
        for case, message in (
            ({"snippet": 123}, "rule case 1: snippet must be a nonempty string"),
            (
                {"snippet": "token", "delivered": 31},
                "rule case 1: delivered must be a list of rule names",
            ),
            ({"snippet": "token", "fires": "yes"}, "fires must be true or false"),
            ({"snippet": "token", "source": "chat"}, "source must be one of"),
            ({"snippet": "token", "path": 7}, "path must be a nonempty string"),
            ({"snippet": "token", "transcript": []}, "transcript must be a nonempty"),
            ({"snippet": "token", "line": {}}, "line must be a positive whole number"),
            (
                {"snippet": "token", "line": True},
                "line must be a positive whole number",
            ),
        ):
            with (
                self.subTest(case=case),
                patch.object(subprocess, "run") as omp,
            ):
                code, _ = self.cases(case)
                self.assertIn(message, str(code))
                omp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
