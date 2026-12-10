"""Tests for report.py: python3 -m unittest discover -s <this dir>."""

import json
import shutil
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import report


@dataclass(frozen=True, kw_only=True)
class RunResult:
    expectations: list[bool]
    checks: list[bool]
    loads: dict
    cost: float
    models: tuple[str, ...] = ("p/m",)
    graded: bool = True
    exit_code: int = 0


def make_run(
    out: Path,
    ev: str,
    arm: str,
    rep: int,
    *,
    result: RunResult,
) -> dict:
    run = out / "runs" / ev / f"{arm}-{rep}"
    run.mkdir(parents=True)
    (run / "metrics.json").write_text(
        json.dumps(
            {
                "eval": ev,
                "arm": arm,
                "rep": rep,
                "cost": result.cost,
                "seconds": 10.0,
                "exit_code": result.exit_code,
                "models": result.models,
                "tokens": {"input": 100, "output": 10, "cacheRead": 0, "cacheWrite": 0},
                "tool_calls": {"read": 2},
                "loads": result.loads,
                "touched_target": False,
                "prompt": "do <it>",
            }
        )
    )
    (run / "checks.json").write_text(
        json.dumps(
            [
                {
                    "name": f"c{i}",
                    "id": f"c{i}-v1",
                    "passed": p,
                    "exit_code": 0 if p else 1,
                    "output": "",
                }
                for i, p in enumerate(result.checks)
            ]
        )
    )
    if result.graded:
        (run / "grading.json").write_text(
            json.dumps(
                {
                    "expectations": [
                        {
                            "text": f"x{i}",
                            "passed": p,
                            "p_yes": 1.0 if p else 0.0,
                            "evidence": "",
                        }
                        for i, p in enumerate(result.expectations)
                    ]
                }
            )
        )
    (run / "final.md").write_text("<b>answer</b>")
    (run / "diff.patch").write_text("")
    return {
        "eval": ev,
        "arm": arm,
        "rep": rep,
        "status": "done",
        "dir": str(run.relative_to(out)),
    }


def spec(**fields: Any) -> dict:
    """One eval's plan as evalfile.case_spec writes it (the keys report.py reads)."""
    return {
        "prompt": "p",
        "baseline_prompt": None,
        "expectations": [],
        "category": None,
        "author": None,
        "checks": [],
        **fields,
    }


def index_of(evals: dict, runs: list, **fields: Any) -> dict:
    """index.json as trial.py writes it for a dev-set run of a skill on one arm."""
    return {
        "target": "/x/pdf",
        "kind": "skill",
        "name": "pdf",
        "arms": ["with"],
        "model": None,
        "references": [],
        "arms_setup": {"hidden_skills": [], "hidden_rules": []},
        "evals_file": "/repo/evals/pdf/evals.json",
        "heldout": False,
        "spent": False,
        "approval": None,
        "target_id": "t0",
        "eligible": len(evals),
        "evals": evals,
        "runs": runs,
        "spent_usd": 0.0,
        "stopped": "",
        **fields,
    }


def report_html(out: Path) -> str:
    with patch("sys.argv", ["report.py", str(out)]), redirect_stdout(StringIO()):
        report.main()
    return (out / "report.html").read_text()


class Stats(unittest.TestCase):
    def test_mean_and_sample_stddev(self) -> None:
        self.assertEqual(report.stats([]), {"mean": None, "stddev": None, "n": 0})
        self.assertEqual(report.stats([0.5]), {"mean": 0.5, "stddev": 0.0, "n": 1})
        s = report.stats([1.0, 0.0, 1.0, 0.0])
        self.assertEqual(s["mean"], 0.5)
        self.assertAlmostEqual(s["stddev"], 0.57735, places=4)


class ContextBenchmark(unittest.TestCase):
    def test_context_installation_is_not_reported_as_model_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            run = make_run(
                out,
                "one",
                "with",
                1,
                result=RunResult(
                    expectations=[],
                    checks=[True],
                    loads=NONE,
                    cost=0.1,
                ),
            )
            index = index_of(
                {"one": spec(checks=[{"id": "c0-v1", "name": "c0"}])},
                [run],
                target="/repo/AGENTS.md",
                kind="context",
                name="AGENTS.md",
            )
            (out / "index.json").write_text(json.dumps(index))
            b = report.benchmark(out)
            self.assertIsNone(b["arms"]["with"]["loaded"])
            self.assertNotIn("with", b["cases"]["one"]["loaded"])


class Benchmark(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        loaded = {**NONE, "skills": ["pdf"]}
        runs = [
            make_run(
                self.out,
                "e1",
                "without",
                1,
                result=RunResult(
                    expectations=[False, True], checks=[False], loads=NONE, cost=1.0
                ),
            ),
            make_run(
                self.out,
                "e1",
                "without",
                2,
                result=RunResult(
                    expectations=[False, True], checks=[True], loads=NONE, cost=2.0
                ),
            ),
            make_run(
                self.out,
                "e1",
                "with",
                1,
                result=RunResult(
                    expectations=[True, True], checks=[True], loads=loaded, cost=3.0
                ),
            ),
            make_run(
                self.out,
                "e1",
                "with",
                2,
                result=RunResult(
                    expectations=[True, True], checks=[True], loads=NONE, cost=3.0
                ),
            ),
            {"eval": "e1", "arm": "with", "rep": 3, "status": "skipped: budget"},
        ]
        index = index_of(
            {
                "e1": spec(
                    expectations=["x0", "x1"], checks=[{"name": "c0", "id": "c0-v1"}]
                )
            },
            runs,
            arms=["without", "with"],
            spent_usd=9.0,
        )
        (self.out / "index.json").write_text(json.dumps(index))

    def test_arm_summary(self) -> None:
        b = report.benchmark(self.out)
        without, with_ = b["arms"]["without"], b["arms"]["with"]
        self.assertEqual(without["expectations"]["mean"], 0.5)
        self.assertEqual(with_["expectations"]["mean"], 1.0)
        self.assertEqual(without["checks"]["mean"], 0.5)
        self.assertEqual(with_["cost"]["mean"], 3.0)
        self.assertEqual(with_["loaded"], 0.5)
        self.assertEqual(with_["runs"], 2)
        self.assertEqual(b["skipped"], 1)

    def test_a_run_still_probing_is_not_aggregated(self) -> None:
        index = json.loads((self.out / "index.json").read_text())
        index["pending"] = "trigger probes"
        (self.out / "index.json").write_text(json.dumps(index))
        with self.assertRaisesRegex(SystemExit, "trigger probes"):
            report.benchmark(self.out)

    def test_items_get_no_cross_arm_flag_while_an_arm_is_incomplete(self) -> None:
        flags = {
            (f["eval"], f["kind"], f["name"]): f["flag"]
            for f in report.benchmark(self.out)["items"]
        }
        self.assertIsNone(
            flags[("e1", "expectation", "x1")],
            "equal in both arms, but a skipped with run makes the arms incomparable",
        )
        self.assertIsNone(flags[("e1", "expectation", "x0")])

    def test_flag_rules(self) -> None:
        self.assertIsNone(
            report.flag({"without": [True, False, False], "with": [True, True, True]}),
            "with clearly ahead",
        )
        self.assertEqual(
            report.flag({"without": [True, False], "with": [False, True]}),
            "varies within an arm",
        )
        self.assertEqual(report.flag({"with": [False, False, False]}), "never passes")
        self.assertEqual(
            report.flag(
                {"without": [True, True], "with": [True, True]}, base="without"
            ),
            "same in with and without",
        )
        self.assertIsNone(
            report.flag({"without": [True, True], "with": [True, True]}),
            "arms without a comparable base are never compared",
        )

    def test_spread_is_across_reps_not_across_evals(self) -> None:
        runs = [
            make_run(
                self.out,
                ev,
                "with",
                rep,
                result=RunResult(
                    expectations=[ev == "easy"], checks=[], loads=NONE, cost=1.0
                ),
            )
            for ev in ("easy", "hard")
            for rep in (1, 2, 3)
        ]
        index = index_of(
            {e: spec(expectations=["x0"]) for e in ("easy", "hard")},
            runs,
            spent_usd=6.0,
        )
        (self.out / "index.json").write_text(json.dumps(index))
        self.assertEqual(
            report.benchmark(self.out)["arms"]["with"]["expectations"],
            {"mean": 0.5, "stddev": 0.0, "n": 3},
        )

    def test_delta_against_previous_iteration_only_for_complete_arms(self) -> None:
        current = report.benchmark(self.out)
        previous = json.loads(json.dumps(current))
        previous["arms"]["without"]["expectations"]["mean"] = 0.25
        delta, _ = report._iteration_delta(current, previous)
        self.assertEqual(delta["without"]["expectations"], 0.25)
        self.assertIsNone(delta["with"], "a skipped with run leaves that arm unproven")
        self.assertIn(
            "- with: withheld: incomplete runs", report.markdown(current, delta)
        )
        previous["models"] = ["p/other"]
        delta, _ = report._iteration_delta(current, previous)
        self.assertIsNone(delta)

    def test_html_escapes_agent_output(self) -> None:
        page = report_html(self.out)
        self.assertIn("&lt;b&gt;answer&lt;/b&gt;", page)
        self.assertNotIn("<b>answer</b>", page)
        self.assertIn("do &lt;it&gt;", page)

    def test_html_and_benchmark_share_the_same_run_snapshot(self) -> None:
        reads: Counter[str] = Counter()
        read_text = Path.read_text
        grading_name = "runs/e1/without-1/grading.json"
        grading_file = self.out / grading_name
        grading = json.loads(grading_file.read_text())
        grading["expectations"][0]["evidence"] = "evidence before the update"
        grading_file.write_text(json.dumps(grading))

        def watch(path: Path) -> str:
            name = str(path.relative_to(self.out))
            reads[name] += 1
            text = read_text(path)
            if name == grading_name and reads[name] == 1:
                # Another grading pass publishes new evidence during report generation.
                path.write_text(text.replace('"x0"', '"updated expectation"'))
            return text

        with patch.object(Path, "read_text", watch):
            page = report_html(self.out)
        self.assertIn("evidence before the update", page)
        self.assertEqual(reads[grading_name], 1)
        self.assertEqual(reads["index.json"], 1)

    def test_mixed_and_unknown_models_are_listed_and_block_deltas(self) -> None:
        previous = report.benchmark(self.out)
        self.assertIn(
            "Model: p/m; requested session default", report.markdown(previous, None)
        )
        index_file = self.out / "index.json"
        index = json.loads(index_file.read_text())
        metrics = self.out / index["runs"][0]["dir"] / "metrics.json"
        saved = json.loads(metrics.read_text())
        for models, wanted in [
            (["p/m", "p/other"], "p/m, p/other"),
            ([], "p/m, unknown"),
        ]:
            with self.subTest(models=models):
                metrics.write_text(json.dumps({**saved, "models": models}))
                current = report.benchmark(self.out)
                delta, _ = report._iteration_delta(current, previous)
                self.assertIsNone(delta)
                self.assertIn(
                    f"{wanted} (mixed/unknown: arms are not comparable)",
                    report.markdown(current, delta),
                )
                self.assertIn(
                    f"exit 0, {', '.join(models) or 'unknown'},",
                    report_html(self.out),
                )


NONE = {"skills": [], "rules": [], "command_expanded": False}


def result(
    *, expectations: bool = True, checks: bool = True, **extra: Any
) -> RunResult:
    return RunResult(
        expectations=[expectations], checks=[checks], loads=NONE, cost=1.0, **extra
    )


OK = result()


class Gates(unittest.TestCase):
    """Control and boundary cases gate `with`; every planned run counts, and missing evidence never passes."""

    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def bench(
        self,
        category: str,
        with_runs: list,
        old_runs: list | None = None,
        expectations: tuple[str, ...] = ("x0",),
        check_id: str = "c0-v1",
    ) -> dict:
        """Runs are RunResults or skip statuses; the old=HEAD comparator passes every rep unless given."""
        shutil.rmtree(self.out / "runs", ignore_errors=True)
        runs = []
        for arm, results in (
            ("old=HEAD", old_runs or [OK, OK, OK]),
            ("with", with_runs),
        ):
            for rep, r in enumerate(results, 1):
                runs.append(
                    {"eval": "case", "arm": arm, "rep": rep, "status": r}
                    if isinstance(r, str)
                    else make_run(self.out, "case", arm, rep, result=r)
                )
        index = index_of(
            {
                "case": spec(
                    expectations=list(expectations),
                    category=category,
                    checks=[{"name": "c0", "id": check_id}],
                )
            },
            runs,
            arms=["old=HEAD", "with"],
            spent_usd=1.0,
        )
        (self.out / "index.json").write_text(json.dumps(index))
        return report.benchmark(self.out)

    def test_gate_verdicts(self) -> None:
        for name, runs, wanted in (
            ("every run passes", [OK, OK, OK], "pass"),
            ("one run fails a check", [OK, result(checks=False), OK], "fail"),
            ("a skipped run", [OK, OK, "skipped: budget"], "incomplete"),
            ("an ungraded run", [OK, OK, result(graded=False)], "incomplete"),
            (
                "a nonzero exit with a failed check",
                [OK, OK, result(checks=False, exit_code=1)],
                "fail",
            ),
            (
                "a nonzero exit with every criterion passing",
                [OK, OK, result(exit_code=1)],
                "incomplete",
            ),
            (
                "a fail outranks a missing run",
                [result(checks=False, graded=False), "skipped: budget"],
                "fail",
            ),
        ):
            with self.subTest(name):
                b = self.bench("boundary", runs)
                self.assertEqual(b["cases"]["case"]["gate"], wanted)
                self.assertEqual(b["gate"], wanted)

    def test_grades_count_only_when_they_match_the_planned_expectations(self) -> None:
        b = self.bench("control", [OK, OK, OK], expectations=("x0", "x1"))
        self.assertEqual(b["gate"], "incomplete")
        self.assertIn(
            "grades differ from the planned expectations", report.markdown(b, None)
        )
        b = self.bench(
            "control", [result(expectations=False)] * 3, expectations=("stale",)
        )
        self.assertEqual(
            b["cases"]["case"]["gate"],
            "incomplete",
            "a stale failed grade is no failure",
        )

    def test_a_duplicate_grade_keeps_its_failure_but_leaves_evidence_incomplete(
        self,
    ) -> None:
        self.bench("control", [OK])
        path = self.out / "runs/case/with-1/grading.json"
        grading = json.loads(path.read_text())
        grades = grading["expectations"]
        grades.append({**grades[0], "passed": False, "p_yes": 0.0})
        path.write_text(json.dumps(grading))

        b = report.benchmark(self.out)
        self.assertEqual(b["gate"], "fail")
        self.assertEqual(
            b["cases"]["case"]["reasons"]["with"],
            ["failed: x0", "grades differ from the planned expectations"],
        )

    def test_a_failure_the_shipped_version_shares_is_unstable_and_still_blocks(
        self,
    ) -> None:
        bad = result(checks=False)
        b = self.bench("control", [OK, bad, OK], old_runs=[OK, bad, OK])
        self.assertEqual(b["cases"]["case"]["gate"], "unstable")
        self.assertEqual(b["gate"], "fail")
        self.assertIn(
            "Gates: fail (1 failed, and fail in the shipped version too",
            report.markdown(b, None),
        )

    def test_routine_cases_have_no_gate_but_count_by_category(self) -> None:
        b = self.bench("routine", [OK, result(expectations=False), "skipped: budget"])
        self.assertIsNone(b["gate"])
        self.assertEqual(
            b["categories"]["routine"]["arms"]["with"],
            {"runs": 3, "passed": 1, "incomplete": 1, "every_run": 0},
        )
        self.assertEqual(b["categories"]["routine"]["arms"]["old=HEAD"]["every_run"], 1)
        self.assertIn(
            "1/3 runs pass, 0/1 cases every run, 1 incomplete", report.markdown(b, None)
        )

    def test_a_healthy_control_is_not_flagged(self) -> None:
        b = self.bench("control", [OK, OK, OK])
        self.assertEqual({i["flag"] for i in b["items"]}, {None})
        self.assertIsNone(b["cases"]["case"]["flag"])
        self.assertIn("Gates: pass", report.markdown(b, None))

    def test_a_case_drop_is_flagged_when_every_criterion_keeps_its_rate(self) -> None:
        b = self.bench(
            "routine",
            [result(expectations=False), result(checks=False)],
            old_runs=[OK, result(expectations=False, checks=False)],
        )
        self.assertEqual({i["flag"] for i in b["items"]}, {"varies within an arm"})
        self.assertEqual(b["cases"]["case"]["flag"], "worse in with than old=HEAD")

    def test_flag_names_a_drop_against_the_comparator(self) -> None:
        self.assertEqual(
            report.flag(
                {"old=HEAD": [True] * 3, "with": [False] * 3}, None, "old=HEAD"
            ),
            "worse in with than old=HEAD",
        )
        self.assertIsNone(
            report.flag(
                {"without": [True] * 3, "with": [True] * 3}, "boundary", "without"
            )
        )
        self.assertEqual(
            report.flag(
                {"without": [True] * 3, "with": [True] * 3}, "routine", "without"
            ),
            "same in with and without",
        )
        self.assertEqual(
            report.flag(
                {"without": [], "old=HEAD": [True] * 3, "with": [True] * 3},
                "routine",
                "old=HEAD",
            ),
            "same in with and old=HEAD",
            "an arm without evidence takes no part in the comparison",
        )

    def test_deltas_need_the_same_planned_criteria(self) -> None:
        current = self.bench("routine", [OK, OK, OK])
        previous = json.loads(json.dumps(current))
        delta, _ = report._iteration_delta(current, previous)
        self.assertIsNotNone(delta["with"])
        changed = self.bench("routine", [OK, OK, OK], check_id="c0-v2")
        delta, reason = report._iteration_delta(changed, previous)
        self.assertIsNone(delta)
        self.assertEqual(
            reason,
            "the iterations planned different evals, prompts, fixtures, categories, authors, checks or expectations",
        )

    def test_a_result_from_another_check_definition_is_no_evidence(self) -> None:
        b = self.bench("control", [OK, OK, OK], check_id="c0-v2")
        self.assertEqual(b["gate"], "incomplete")
        self.assertIn("checks differ from the planned checks", report.markdown(b, None))

    def test_a_known_failure_blocks_but_does_not_make_evidence_comparable(self) -> None:
        b = self.bench("control", [result(checks=False, graded=False), OK, OK])
        self.assertEqual(b["gate"], "fail")
        self.assertFalse(b["complete"]["with"])
        self.assertIsNone(b["cases"]["case"]["flag"])
        self.assertNotIn("worse in with than old=HEAD", {i["flag"] for i in b["items"]})
        delta, _ = report._iteration_delta(b, json.loads(json.dumps(b)))
        self.assertIsNone(delta["with"])

    def test_stale_grades_stay_out_of_means_and_criteria(self) -> None:
        b = self.bench(
            "routine", [result(expectations=False)] * 3, expectations=("current",)
        )
        self.assertIsNone(b["arms"]["with"]["expectations"]["mean"])
        self.assertNotIn("x0", {i["name"] for i in b["items"]})

    def test_different_models_get_no_comparison_flag(self) -> None:
        b = self.bench("routine", [result(expectations=False, models=("p/other",))] * 3)
        self.assertIsNone(b["cases"]["case"]["flag"])
        self.assertNotIn("worse in with than old=HEAD", {i["flag"] for i in b["items"]})

    def test_the_case_table_keeps_the_reasons_beside_a_flag(self) -> None:
        b = self.bench("routine", [result(checks=False)] * 3)
        (row,) = report.tables(b)[0][2]
        self.assertEqual(
            (row[0], row[-1]), ("case", "worse in with than old=HEAD; failed: c0")
        )

    def replace_first_with_checks(self, checks: list[dict]) -> None:
        (self.out / "runs/case/with-1/checks.json").write_text(json.dumps(checks))

    def test_a_check_that_could_not_decide_is_missing_evidence(self) -> None:
        self.bench("control", [OK, OK, OK])
        for undecided in (
            {"passed": None, "exit_code": 125},
            {"passed": None, "exit_code": None},
        ):
            self.replace_first_with_checks([{"name": "c0", "id": "c0-v1", **undecided}])
            b = report.benchmark(self.out)
            self.assertEqual(b["gate"], "incomplete", undecided)
            self.assertIn(
                "check c0 could not decide", b["cases"]["case"]["reasons"]["with"]
            )
            self.assertEqual(
                b["arms"]["with"]["checks"]["mean"], 1.0, "no verdict, no score"
            )

    def test_an_unadjudicated_expectation_is_incomplete_not_failed(self) -> None:
        self.bench("control", [OK])
        path = self.out / "runs/case/with-1/grading.json"
        grading = json.loads(path.read_text())
        grading["expectations"][0].update(passed=None, p_yes=0.5, unadjudicated=True)
        path.write_text(json.dumps(grading))

        case = report.benchmark(self.out)["cases"]["case"]
        self.assertEqual(case["outcomes"]["with"], ["incomplete"])
        self.assertEqual(case["reasons"]["with"], ["expectation x0 unadjudicated"])

    def test_stale_check_results_stay_out_of_means_and_items(self) -> None:
        b = self.bench("routine", [OK, OK, OK], check_id="c0-v2")
        self.assertIsNone(b["arms"]["with"]["checks"]["mean"])
        self.assertNotIn("c0", {i["name"] for i in b["items"] if i["kind"] == "check"})

    def test_a_changed_baseline_prompt_or_fixture_withholds_deltas(self) -> None:
        current = self.bench("routine", [OK, OK, OK])
        for key, value in (("baseline_prompt", "do not"), ("setup", "touch x")):
            previous = json.loads(json.dumps(current))
            previous["cases"]["case"]["plan"][key] = value
            _, reason = report._iteration_delta(current, previous)
            self.assertIsNotNone(reason, key)

    def test_a_subset_run_says_what_its_gates_cover(self) -> None:
        self.bench("control", [OK, OK, OK])
        index = json.loads((self.out / "index.json").read_text())
        (self.out / "index.json").write_text(json.dumps({**index, "eligible": 12}))
        b = report.benchmark(self.out)
        self.assertEqual((b["gate"], b["gate_reason"]), ("pass", "1 of 12 cases"))
        self.assertIn("Subset: 1 of 12 cases in the file", report.markdown(b, None))

    def test_an_incomplete_comparator_says_why(self) -> None:
        b = self.bench("routine", [OK, OK, OK], old_runs=[OK, OK, result(graded=False)])
        (row,) = report.tables(b)[0][2]
        self.assertEqual((row[0], row[-1]), ("case", "old=HEAD: ungraded"))

    def test_categories_count_cases_where_with_beats_its_comparator(self) -> None:
        b = self.bench(
            "challenge", [OK, OK, OK], old_runs=[OK, result(checks=False), OK]
        )
        self.assertEqual(
            b["categories"]["challenge"]["versus"],
            {"better": 1, "same": 0, "worse": 0, "not compared": 0},
        )
        self.assertEqual(report.tables(b)[1][2][0][-1], "1 better")

    def test_a_failing_comparator_says_why(self) -> None:
        b = self.bench("routine", [OK, OK, OK], old_runs=[result(checks=False)] * 3)
        (row,) = report.tables(b)[0][2]
        self.assertEqual((row[0], row[-1]), ("case", "old=HEAD: failed: c0"))

    def test_an_unplanned_extra_result_changes_nothing(self) -> None:
        self.bench("control", [OK, OK, OK])
        self.replace_first_with_checks(
            [
                {
                    "name": "c0",
                    "id": "c0-v1",
                    "passed": True,
                    "exit_code": 0,
                    "output": "",
                },
                {
                    "name": "old",
                    "id": "x",
                    "passed": False,
                    "exit_code": 1,
                    "output": "",
                },
            ],
        )
        b = report.benchmark(self.out)
        self.assertEqual(b["gate"], "pass")

    def test_a_known_failed_expectation_survives_a_partial_grading(self) -> None:
        b = self.bench(
            "control",
            [OK, OK, result(expectations=False, exit_code=1)],
            expectations=("x0", "x1"),
        )
        self.assertEqual(b["gate"], "fail")

    def test_the_html_shows_only_planned_results_and_undecided_checks(self) -> None:
        self.bench("control", [OK, OK, OK])
        self.replace_first_with_checks(
            [
                {
                    "name": "c0",
                    "id": "c0-v1",
                    "passed": None,
                    "exit_code": 125,
                    "output": "",
                },
                {
                    "name": "stale",
                    "id": "x",
                    "passed": False,
                    "exit_code": 1,
                    "output": "",
                },
            ],
        )
        page = report_html(self.out)
        self.assertIn("undecided<td>check: c0", page)
        self.assertNotIn("check: stale", page)

    def test_an_unplanned_grade_changes_nothing(self) -> None:
        self.bench("control", [OK, OK, OK])
        grading = self.out / "runs/case/with-1/grading.json"
        data = json.loads(grading.read_text())
        data["expectations"].append({"text": "stale", "passed": False})
        grading.write_text(json.dumps(data))
        b = report.benchmark(self.out)
        self.assertEqual(b["gate"], "pass")
        self.assertEqual(b["arms"]["with"]["graded"], 3)

    def test_a_partial_known_failure_shows_in_means_and_items(self) -> None:
        b = self.bench(
            "routine",
            [result(expectations=False)] * 3,
            expectations=("x0", "x1"),
        )
        self.assertEqual(b["arms"]["with"]["expectations"]["mean"], 0.0)
        self.assertEqual(
            next(i for i in b["items"] if i["name"] == "x0")["rates"]["with"], 0.0
        )

    def test_a_third_arm_does_not_change_an_item_flag(self) -> None:
        for without in ([False, True], [True, True]):
            self.assertEqual(
                report.flag(
                    {
                        "without": without,
                        "old=HEAD": [False, True],
                        "with": [False, True],
                    },
                    "routine",
                    "old=HEAD",
                ),
                "varies within an arm",
            )


class EvalFiles(unittest.TestCase):
    """The header names the dev set or the held-out batch; a batch lists its authors."""

    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        authors = {
            "e1": {"agent": "Writer", "model": "p/author"},
            "e2": {"agent": "Writer", "model": "p/author"},
            "e3": {"agent": "Other", "model": "q/author"},
        }
        self.index = index_of(
            {
                ev: spec(expectations=["x0"], author=author)
                for ev, author in authors.items()
            },
            [make_run(self.out, ev, "with", 1, result=OK) for ev in authors],
            model="p/m",
            evals_file="/repo/evals/pdf/heldout-2/evals.json",
            heldout=True,
            approval={
                "criteria": "abc",
                "model": "p/m",
                "reps": 1,
                "budget": 5,
                "goal": "ship it",
            },
            target_id="t1",
            spent_usd=3.0,
        )
        grading = self.out / "runs/e1/with-1/grading.json"
        grading.write_text(
            json.dumps({**json.loads(grading.read_text()), "second_model": "q/second"})
        )

    def report(self, **changes: Any) -> tuple[dict, str]:
        (self.out / "index.json").write_text(json.dumps({**self.index, **changes}))
        b = report.benchmark(self.out)
        return b, report.markdown(b, None)

    def test_a_batch_shows_its_approval_authors_and_second_opinion_model(self) -> None:
        _, md = self.report()
        self.assertIn("Held-out batch pdf/heldout-2\n", md)
        self.assertIn("Approval: model p/m, reps 1, budget $5.00, goal: ship it", md)
        self.assertIn("Second opinions: q/second", md)
        self.assertIn("| Writer | p/author | 2 | more than half the cases |", md)
        self.assertIn("| Other | q/author | 1 |  |", md)
        self.assertNotIn("regression evidence only", md)
        self.assertNotIn("not independent", md)

    def test_no_author_holds_more_than_half_of_an_even_split(self) -> None:
        self.index["evals"]["e3"]["author"] = {"agent": "Third", "model": "r/a"}
        self.index["evals"]["e4"] = {**self.index["evals"]["e3"]}
        b, _ = self.report()
        self.assertEqual(
            [(a["agent"], a["cases"], a["dominant"]) for a in b["authors"]],
            [("Third", 2, False), ("Writer", 2, False)],
        )

    def test_an_author_on_the_executor_model_is_flagged(self) -> None:
        self.index["evals"]["e3"]["author"] = {"agent": "Other", "model": "p/m"}
        for model in ("p/m:high", None):
            with self.subTest(index_model=model):
                _, md = self.report(model=model)
                self.assertIn(
                    "| Other | p/m | 1 | shares the executor's model |",
                    md,
                    "the index model, or the observed run model when it is empty",
                )

    def test_differing_thinking_levels_do_not_hide_an_executor_author(self) -> None:
        self.index["evals"]["e3"]["author"] = {"agent": "Other", "model": "p/m:low"}
        _, md = self.report(model="p/m:high")
        self.assertIn("| Other | p/m:low | 1 | shares the executor's model |", md)

    def test_authors_from_one_vendor_are_not_independent(self) -> None:
        self.index["evals"]["e3"]["author"] = {"agent": "Other", "model": "p/other"}
        _, md = self.report()
        self.assertIn("Authors: not independent (fewer than two vendors)\n", md)

    def test_a_spent_batch_is_regression_evidence_only(self) -> None:
        _, md = self.report(spent=True)
        self.assertIn(
            "Held-out batch pdf/heldout-2 (spent: regression evidence only; "
            "its comparison does not count toward a decision)",
            md,
        )
        self.assertIn("spent batch: regression evidence only", md)

    def test_a_dev_set_dry_run_has_no_authors_or_approval(self) -> None:
        grading = self.out / "runs/e1/with-1/grading.json"
        data = json.loads(grading.read_text())
        del data["second_model"]
        grading.write_text(json.dumps(data))
        b, md = self.report(
            heldout=False, evals_file="/repo/evals/pdf/evals.json", approval=None
        )
        self.assertEqual(md.splitlines()[2], "Dev set")
        self.assertIsNone(b["authors"])
        self.assertNotIn("Authors", md)
        self.assertIn("Approval: none (dry run)", md)
        self.assertIn("Second opinions: none recorded", md)


if __name__ == "__main__":
    unittest.main()
