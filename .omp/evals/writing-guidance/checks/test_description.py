"""Unit tests for description.py: python3 -m unittest test_description (from this directory)."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("description", HERE / "description.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

WORDS_100 = "Use when adding or changing a field on cart lines, the Line type, parseLine and the type check."


class Parse(unittest.TestCase):
    def test_value_without_its_yaml_syntax(self):
        self.assertEqual(len(WORDS_100), 95)
        forms = {
            "plain": f"description: {WORDS_100}",
            "double-quoted": f'description: "{WORDS_100}"',
            "single-quoted": f"description: '{WORDS_100}'",
            "folded": "description: >-\n  "
            + WORDS_100.replace(" the Line", "\n  the Line"),
            "folded keep": "description: >\n  " + WORDS_100,
            "literal": "description: |-\n  " + WORDS_100,
            "plain continued": "description: Use when adding or changing a field on cart lines,\n  the Line type, parseLine and the type check.",
        }
        for name, line in forms.items():
            with self.subTest(name):
                text = f"---\nname: add-cart-field\n{line}\n---\n\n# Body\n"
                self.assertEqual(checker.description(text), WORDS_100)

    def test_indented_dashes_stay_inside_a_block_scalar(self):
        text = (
            "---\nname: x\ndescription: |\n  Use before a release.\n  ---\n"
            f"  {WORDS_100}\n---\n\n# Body\n"
        )
        self.assertEqual(
            checker.description(text), f"Use before a release. --- {WORDS_100}"
        )

    def test_values_omp_reads_although_pyyaml_would_not(self):
        forms = {
            "YAML 1.1 boolean word": ("description: On", "On"),
            "ambiguous colon": (
                "description: Roll back: staging or production",
                "Roll back: staging or production",
            ),
        }
        for name, (line, value) in forms.items():
            with self.subTest(name):
                self.assertEqual(checker.description(f"---\n{line}\n---\n"), value)

    def test_refuses_what_omp_reads_as_no_description(self):
        bad = {
            "no frontmatter": "# Title\n",
            "unclosed": "---\nname: x\ndescription: y\n",
            "missing": "---\nname: x\n---\n",
            "not a string": "---\nname: x\ndescription: [a, b]\n---\n",
        }
        for name, text in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                checker.description(text)

    def test_names_why_there_is_no_frontmatter(self):
        reasons = {
            "# Title\n---\n": "must start with ---",
            "---\nname: x\ndescription: y\n": "not closed",
            "<!-- note -->\n---\ndescription: y\n": "not closed",
        }
        for text, reason in reasons.items():
            with self.subTest(text), self.assertRaisesRegex(ValueError, reason):
                checker.description(text)


class Cli(unittest.TestCase):
    def run_cli(self, text, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "SKILL.md")
            path.write_text(text)
            return subprocess.run(
                [sys.executable, str(HERE / "description.py"), str(path), *args],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_quotes_do_not_count_toward_the_limit(self):
        value = "x" * 99
        self.assertEqual(
            self.run_cli(
                f'---\ndescription: "{value}"\n---\n', "--max", "100"
            ).returncode,
            0,
        )
        self.assertEqual(
            self.run_cli(
                f"---\ndescription: >-\n  {value}\n---\n", "--max", "100"
            ).returncode,
            0,
        )
        self.assertEqual(
            self.run_cli(
                f'---\ndescription: "{value}xx"\n---\n', "--max", "100"
            ).returncode,
            1,
        )
        long_block = f"---\ndescription: |\n  Use first.\n  ---\n  {value}\n---\n"
        self.assertEqual(self.run_cli(long_block, "--max", "100").returncode, 1)

    def test_contains_is_case_insensitive(self):
        text = "---\ndescription: Use to fill in PDF Forms.\n---\n"
        self.assertEqual(self.run_cli(text, "--contains", "form").returncode, 0)
        self.assertEqual(self.run_cli(text, "--contains", "invoice").returncode, 1)

    def test_invalid_yaml_loses_the_continuation_line(self):
        text = "---\ndescription: Use to fill\n  in PDF forms\nbad: [\n---\n"
        self.assertEqual(self.run_cli(text, "--contains", "fill").returncode, 0)
        self.assertEqual(self.run_cli(text, "--contains", "forms").returncode, 1)


if __name__ == "__main__":
    unittest.main()
