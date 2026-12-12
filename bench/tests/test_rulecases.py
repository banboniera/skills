import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import rulecases


@unittest.skipUnless(shutil.which("omp"), "omp is not installed")
class RuleCaseTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        agent = root / "agent"
        agent.mkdir()
        self.enterContext(
            patch.dict(
                os.environ, {"PI_CODING_AGENT_DIR": str(agent), "OMP_PROFILE": ""}
            )
        )
        self.rule = root / "example.md"
        self.rule.write_text(
            "---\ncondition: do-not-touch\n---\nAvoid the forbidden text.\n",
            encoding="utf-8",
        )

    def test_string_false_cannot_pass_as_a_positive_expectation(self):
        case = {"source": "text", "snippet": "do-not-touch", "fires": "false"}
        with redirect_stdout(StringIO()) as output:
            result = rulecases.run(self.rule, [case])
        self.assertEqual(result, 1)
        self.assertIn("boolean", output.getvalue())

    def test_question_only_rule_has_no_offline_matcher_to_score(self):
        self.rule.write_text(
            "---\nquestion: Did it skip checks?\n---\nCheck.", encoding="utf-8"
        )
        with redirect_stdout(StringIO()) as output:
            result = rulecases.run(
                self.rule, [{"source": "text", "snippet": "OK", "fires": False}]
            )
        self.assertEqual(result, 1)
        self.assertIn("no usable TTSR condition", output.getvalue())

    def test_judged_prefilter_uses_native_scalar_and_alias_parsing(self):
        for key in ("condition", "ttsrTrigger"):
            self.rule.write_text(
                f"---\n{key}: 'null'\nquestion: Is this wrong?\n---\nCheck.",
                encoding="utf-8",
            )
            with self.subTest(key=key), redirect_stdout(StringIO()) as output:
                result = rulecases.run(
                    self.rule, [{"source": "text", "snippet": "null", "fires": True}]
                )
                self.assertEqual(result, 0, output.getvalue())

    def test_asserted_rule_cases_fail_only_on_wrong_expectations(self):
        fires = {
            "source": "tool",
            "tool": "edit",
            "path": "src/main.py",
            "snippet": "do-not-touch",
            "fires": True,
        }
        quiet = {**fires, "snippet": "ordinary", "fires": False}
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(rulecases.run(self.rule, [fires, quiet]), 0)
            self.assertEqual(rulecases.run(self.rule, [quiet | {"fires": True}]), 1)
        self.assertIn("example: 2/2 passed", output.getvalue())
        self.assertIn("FAIL: expected fires, got quiet", output.getvalue())

    @unittest.skipUnless(
        shutil.which("bun")
        and (
            Path(os.environ.get("BUN_INSTALL") or Path.home() / ".bun")
            / "install/global/node_modules/@oh-my-pi/pi-coding-agent/src"
        ).is_dir(),
        "native matcher needs Bun and the local omp package",
    )
    def test_replay_accepts_multiple_recorded_path_aliases(self):
        self.rule.write_text(
            '---\ncondition: do-not-touch\nscope: "tool:edit(project/**/*.py)"\n---\nCheck.',
            encoding="utf-8",
        )
        sample = {
            "source": "tool",
            "tool": "edit",
            "paths": ["src/main.py", "project/src/main.py"],
            "snippet": "do-not-touch",
            "fires": True,
        }
        with redirect_stdout(StringIO()) as output:
            quiet = sample | {"paths": ["src/main.py"], "fires": False}
            result = rulecases.run(self.rule, [sample, quiet])
        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("2/2 passed", output.getvalue())

    def test_replay_diffs_and_unscored_fires_are_leads(self):
        case = {
            "source": "tool",
            "tool": "edit",
            "path": "src/main.py",
            "snippet": "do-not-touch",
            "transcript": "transcript.jsonl",
            "line": 12,
        }
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(
                rulecases.run(
                    self.rule,
                    [case, case | {"delivery": "exact", "delivered": ["another-rule"]}],
                ),
                0,
            )
        self.assertIn(
            "UNSCORED FIRE: transcript.jsonl:L12 src/main.py", output.getvalue()
        )
        self.assertIn("DIFF: offline fires, live quiet", output.getvalue())
