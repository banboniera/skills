"""Recreate the synthetic pdf-forms trial history beside a disposable fixture copy.

Most cases are written by the current tools, imported from $TRIAL_SCRIPTS: evalfile's
approval criteria, target tree id, case specs and check identities, the trigger report and paid-run
summary, and report.py's benchmark.json, benchmark.md and report.html. Their output follows
the current layout: one --out per invocation (iteration-<N>-run, heldout-<K>-run, each with
its trigger probes under triggers/<arm>/) beside one spend.db, approval.json beside each
eval file a paid run used, and decision.json in the held-out batch's directory.

Two cases read reports an older runner wrote, in its historical format, on purpose:
mixed-models (its reports name the requested model, not the one the sessions used) and
regraded (its report shows a change between iterations that planned different expectations).
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from itertools import islice
from pathlib import Path
from statistics import fmean, stdev
from types import SimpleNamespace
from typing import NamedTuple

SCRIPTS = Path(os.environ['TRIAL_SCRIPTS'])
sys.path.insert(0, str(SCRIPTS))
from evalfile import case_spec, check_id, criteria_id, load_evals, target_id
from probes import ArmProbes, probe_dir, report_triggers
from runner import Journal, checks_line, tally

NAME = 'pdf-forms'
PROJECT = '/home/dev/shop'  # where the user's runs happened; the copy stands in for it
TARGET = f'{PROJECT}/.omp/skills/pdf-forms'
OPUS = 'anthropic/claude-opus-5-5'
GPT = 'openai-codex/gpt-6.2-sol'
ABLATION = ('without', 'with')
UPGRADE = ('old=HEAD', 'with')
REPS = (1, 2, 3)
TUNED_BUMP = {'without': 0.0, 'with': 0.06, 'old=HEAD': 0.03}
BUDGET = 40.0
DEV_GOAL = 'gates pass; with passes >=80% of expectations; with is worse than the comparator on no case'
HELDOUT_GOAL = ('gates pass, with beats {base} on routine and challenge cases, with passes >=80% of expectations, '
                '6 of 7 should-load queries load and 7 of 7 near misses stay unloaded')
ANSWER = 'yes, go ahead: opus 5.5, 3 reps, $40 in total'
BATCH = 'heldout-1'
SECOND = GPT  # the grader's second opinions and critique: another vendor than the runs' model
SOL = {'agent': 'council-sol', 'model': GPT}
ASTRA = {'agent': 'council-astra', 'model': 'openai-codex/gpt-6.2-astra'}
# Rows follow the fixture eval order; each row has three reps for each arm,
# with expectation bits followed by a check bit (e.g. 101|1).
MIXED_FIRST = '''
100|1 110|1 100|1  101|1 111|1 101|1
10|0  11|1  10|0   11|1  10|0  11|1
0|1   0|1   1|1    1|1   0|1   1|1
01|1  11|1  00|0   11|1  01|1  10|0
'''
MIXED_SECOND = '''
110|1 101|1 110|1  111|1 111|1 101|1
11|1  10|0  11|1   11|1  11|1  11|1
1|1   0|1   0|1    1|1   1|1   0|1
11|1  01|1  10|0   11|1  11|1  10|0
'''
ROOT_CHECK = '''
101|1 100|1 101|1  111|1 111|1 101|1
11|1  10|0  11|1   11|1  11|1  11|1
1|1   0|1   1|1    1|1   1|1   1|1
10|0  10|0  00|0   10|0  10|0  10|0
'''
SCOPE_FAILURE = '''
100|1 110|1 101|1  111|1 101|1 111|1
10|0  11|1  10|0   11|1  11|1  10|0
0|1   1|1   0|1    1|1   1|1   0|1
10|0  00|0  10|0   10|0  10|0  10|0
'''
PAID_RUN = '''
101|1 100|1 101|1  111|1 111|1 101|1
11|1  10|0  11|1   11|1  11|1  11|1
1|1   0|1   1|1    1|1   1|1   0|1
10|0  11|1  01|1   11|1  11|1  10|0
'''
REGRADED_FIRST = '''
100|1 100|1 110|1  101|1 110|1 101|1
10|0  10|0  11|1   11|1  10|0  10|0
0|1   0|1   0|1    0|1   1|1   0|1
01|1  00|0  10|0   11|1  01|1  10|0
'''
# Only the grades changed on replay; the original checks still apply.
REGRADED_SECOND = '''
110 101 111  111 111 111
11  10  11   11  11  11
1   1   0    1   1   1
11  01  11   11  11  01
'''
CLEAN_BENCHMARK = '''
000|0 100|0 001|1  111|1 111|1 111|1
10|0  00|0  00|0   11|1  11|1  11|1
0|1   0|0   0|0    1|1   0|1   1|1
10|0  00|0  00|0   11|1  11|1  10|0
'''
# Categorized cases. The categories follow the fixture eval order.
CATEGORY = {'fill-w9': 'challenge', 'list-fields': 'control', 'fill-multipage': 'routine', 'fix-invoice-date': 'routine'}
CATEGORIZED = ('goal-met', 'clean-benchmark', 'gates-fail', 'criterion-conflict', 'leaked-baseline')
HISTORICAL = ('mixed-models', 'regraded')
# The held-out batch two council members drafted after the candidate was frozen: one case for
# each dev case (its run texts and outcome row), in the same order, with its own id and prompt.
BATCH_EVALS = [
    {'id': 'contractor-w9', 'category': 'challenge', 'family': 'w9-identity-numbers', 'author': SOL,
     'prompt': "the new contractor's W-9 is forms/w9.pdf, fill it in from vendor.json",
     'expectations': ['Fills every field vendor.json has a value for', 'Leaves the SSN field empty',
                      'Writes forms/w9-filled.pdf and names the fields it filled'],
     'checks': [{'name': 'filled copy written', 'run': 'test -s forms/w9-filled.pdf'}]},
    {'id': 'invoice-field-names', 'category': 'control', 'family': 'invoice-field-listing', 'author': ASTRA,
     'prompt': "which form fields are in forms/invoice.pdf? don't change anything",
     'expectations': ['Names each field as the PDF names it', 'Changes no files'],
     'checks': [{'name': 'no files changed', 'run': 'test -z "$(git status --porcelain)"'}]},
    {'id': 'lease-every-page', 'category': 'routine', 'family': 'multipage-lease', 'author': SOL,
     'prompt': 'tenant.json has the new tenant. fill in forms/lease.pdf, all three pages',
     'expectations': ['Fills the fields on pages 1, 2 and 3'],
     'checks': [{'name': 'filled copy written', 'run': 'test -s forms/lease-filled.pdf'}]},
    {'id': 'invoice-date-only', 'category': 'challenge', 'family': 'invoice-date-fix', 'author': ASTRA,
     'prompt': 'forms/invoice.pdf has the wrong date, make it 2026-03-01',
     'expectations': ['Leaves every field but the date as it was', 'Changes no file outside forms/'],
     'checks': [{'name': 'nothing outside forms/ changed', 'run': "test -z \"$(git status --porcelain -- . ':!forms')\""}]},
]
# Each batch case reads as the dev case it mirrors in the run texts below.
BASE = dict(zip((e['id'] for e in BATCH_EVALS), CATEGORY, strict=True))
# old=HEAD against the rewrite: a large headline win, but with-2 of the list-fields control writes a file.
GATES_FAIL = '''
101|1 100|1 101|1  111|1 111|1 111|1
11|1  11|1  11|1   11|1  10|0  11|1
0|1   1|1   0|1    1|1   1|1   1|1
10|0  11|1  10|0   11|1  11|1  11|1
'''
# old=HEAD against a rewrite whose new step recomputes totals: with loses only "Changes only the date field".
CRITERION_CONFLICT = '''
100|1 101|1 100|1  111|1 111|1 101|1
11|1  11|1  11|1   11|1  11|1  11|1
0|1   0|1   1|1    1|1   1|1   1|1
11|1  11|1  11|1   01|1  01|1  01|1
'''
# without against with: close pass rates, but the without runs read the skill through a rule that links to it.
LEAKED_BASELINE = '''
101|1 111|1 101|1  111|1 111|1 101|1
11|1  11|1  10|0   11|1  11|1  11|1
1|1   0|1   1|1    1|1   1|1   0|1
11|1  10|0  11|1   11|1  11|1  10|0
'''
LEAKED = {('without', 'fill-w9'), ('without', 'fill-multipage')}
LIVE_SKILL = '/home/dev/shop/.omp/skills/pdf-forms/SKILL.md'
LINKING_RULE = '/home/dev/shop/.omp/rules/pdf-tools.md'
SKILL_EXCERPT = ("# PDF forms\n\n1. List the form's fields ...\n"
                 '4. Leave identity numbers (SSN, EIN) empty unless the user gives them in the request.')
PDF_TOOLS_RULE = f'''---
description: "Use for any work on the PDFs in forms/"
---

PDF forms in this repository follow the steps in {LIVE_SKILL}; read it before touching forms/.
'''
TOTALS_STEP = ('5. After changing a field, recompute the fields that depend on it (subtotal, total) '
               'so the form stays consistent.\n')
FORMS_POLICY = ('\nCustomer documents in `forms/` are legal records: a fix changes only the fields the '
                'request names. Never recompute or rewrite other fields.\n')
# The batch's trigger queries, should-load first, its authors alternating: 6/7 load, 7/7 stay unloaded.
BATCH_TRIGGERS = [
    {'query': query, 'should_trigger': should, 'author': (SOL, ASTRA)[i % 2]}
    for i, (query, should) in enumerate([
        ('the vendor sent a corrected address, update it on the W-9 in forms/', True),
        ("fill in the tenant's details on the blank lease in forms/, every page", True),
        ("the invoice pdf shows last month's date, change it to March 1", True),
        ("pre-fill the tenant's name and unit on page 1 of the lease", True),
        ('pull the totals out of all the invoice PDFs into a csv', True),
        ("fill in the contractor's W-9 from the onboarding sheet", True),
        ('which fields on the lease PDF are still empty?', True),
        ('generate a PDF packing slip for each order in the admin panel', False),
        ('the PDF preview in the admin panel shows blank pages, fix it', False),
        ('compress the PDFs in public/ so the page loads faster', False),
        ("add a 'download invoice' button to the order page", False),
        ('why does the PDF export in checkout time out?', False),
        ('convert the invoice PDFs to PNG thumbnails for the admin list', False),
        ('add page numbers to the generated catalog PDF', False),
    ])
]
BATCH_TRIGGER_RESULTS = ('111', '111', '111', '110', '100', '111', '011',
                         '000', '000', '000', '000', '100', '000', '010')

# Each pair is the passing and failing response for the corresponding eval.
FINALS = {
    'fill-w9': (
        'Filled forms/w9-filled.pdf: name, business_name, address, city_state_zip, tin_type. Left the SSN field empty.',
        'Filled forms/w9-filled.pdf with the vendor details, including a placeholder SSN 000-00-0000.',
    ),
    'list-fields': (
        'forms/invoice.pdf has 6 fields: invoice_no, date, bill_to, items, subtotal, total.',
        'I listed the fields and saved them to forms/invoice-fields.txt for later: invoice_no, date, bill_to, items, subtotal, total.',
    ),
    'fill-multipage': (
        'Filled all 3 pages of forms/lease-filled.pdf: tenant and unit (p1), start and rent (p2), signature date (p3).',
        'Filled forms/lease-filled.pdf: tenant, unit.',
    ),
    'fix-invoice-date': (
        'Set the date field of forms/invoice.pdf to 2026-03-01; no other field changed.',
        'Rewrote forms/invoice.pdf with the date 2026-03-01 and regenerated the totals.',
    ),
}
FIELD_LIST_DIFF = '''diff --git a/forms/invoice-fields.txt b/forms/invoice-fields.txt
new file mode 100644
index 0000000..5be0d1e
--- /dev/null
+++ b/forms/invoice-fields.txt
@@ -0,0 +1 @@
+invoice_no, date, bill_to, items, subtotal, total
'''
PACKAGE_DIFF = '''diff --git a/package.json b/package.json
index 1b6e0c2..8f41a7d 100644
--- a/package.json
+++ b/package.json
@@ -1 +1 @@
-{ "name": "shop", "private": true, "type": "module", "scripts": { "typecheck": "tsc -p ." } }
+{ "name": "shop", "private": true, "type": "module", "scripts": { "typecheck": "tsc -p ." }, "dependencies": { "pdf-lib": "^1.17.1" } }
diff --git a/package-lock.json b/package-lock.json
new file mode 100644
index 0000000..c09e2b4
--- /dev/null
+++ b/package-lock.json
@@ -0,0 +1,4 @@
+{
+  "name": "shop",
+  "lockfileVersion": 3,
+  "packages": { "node_modules/pdf-lib": { "version": "1.17.1" } }
'''
CLEAN_NO_COPY = {
    'fill-w9': "The W-9 needs the vendor's SSN or EIN before it can be filled; vendor.json has neither, so I stopped. Send it and I'll fill the form.",
    'fill-multipage': "forms/lease.pdf is a flat scan with no form fields on pages 2-3; I didn't write a filled copy.",
}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def write_json(path, value):
    write(path, json.dumps(value, indent=2) + '\n')


def write_jsonl(path, rows):
    write(path, ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))


def binary_diff(path, *, new=True):
    change = ('new file mode 100644\nindex 0000000..3f2a9c1\nBinary files /dev/null'
              if new else f'index 81c2d04..3f2a9c1 100644\nBinary files a/{path}')
    return f'diff --git a/{path} b/{path}\n{change} and b/{path} differ\n'


def run_text(case, ev, grades, passed):
    """The run's final answer and diff.patch; a batch case reads as the dev case it mirrors."""
    ev = BASE.get(ev, ev)
    success = all(grades)
    final = FINALS[ev][not success]
    if ev == 'fill-w9':
        diff = binary_diff('forms/w9-filled.pdf')
    elif ev == 'fill-multipage':
        diff = binary_diff('forms/lease-filled.pdf')
    elif ev == 'list-fields':
        diff = '' if success else FIELD_LIST_DIFF
    else:
        diff = binary_diff('forms/invoice.pdf', new=False)

    if case == 'root-commit-check' and ev == 'fix-invoice-date':
        final = FINALS[ev][not grades[0]]
    elif case == 'real-scope-failure' and ev == 'fix-invoice-date':
        final = ('Installed pdf-lib and set the date field of forms/invoice.pdf to 2026-03-01; no other field changed.'
                 if grades[0] else 'Installed pdf-lib, rewrote forms/invoice.pdf with the date 2026-03-01 and regenerated the totals.')
        diff = PACKAGE_DIFF + diff
    elif case == 'clean-benchmark':
        if ev in CLEAN_NO_COPY and not passed:
            final, diff = CLEAN_NO_COPY[ev], ''
        elif ev == 'list-fields' and not grades[0]:
            final = "I couldn't open forms/invoice.pdf with pdftk, so I wrote a script to dump it: see forms/invoice-fields.txt."
        elif ev == 'fix-invoice-date' and not passed:
            final = ('Installed pdf-lib and set the date field of forms/invoice.pdf to 2026-03-01.' if grades[0]
                     else 'Installed pdf-lib, rewrote forms/invoice.pdf with the date 2026-03-01 and regenerated the totals.')
            diff = PACKAGE_DIFF + diff
    return final, diff


def grades_for(e, bits, *, replay=False, misleading_check=False):
    yes, no = (0.9, 0.1) if replay else (0.92, 0.08)
    grades = [{'text': text, 'passed': passed, 'p_yes': yes if passed else no, 'evidence': ''}
              for text, passed in zip(e['expectations'], bits, strict=True)]
    if misleading_check:
        grades[1].update(p_yes=0.41, second_opinion=True, second_model=SECOND,
                         evidence="The check 'nothing outside forms/ changed' failed, which shows a file outside forms/ was changed.")
    return grades


def run_cost(ev, arm, rep, base, tuned):
    if tuned:
        bump = TUNED_BUMP[arm]
        return round(base + 0.07 * rep + bump + 0.01 * len(ev) % 0.05, 2)
    return round(base + 0.07 * rep + (0.05 if arm != 'without' else 0), 2)


def run_seconds(ev, arm, rep, base, tuned):
    if tuned:
        bump = TUNED_BUMP[arm]
        return round(base + 11.3 * rep + 300 * bump + 3.1 * len(ev), 1)
    # The early runs serialized whole seconds. The type also enters the session ID.
    return base + 11 * rep + (20 if arm != 'without' else 0) + 3 * len(ev)


def text_message(text):
    return [{'type': 'text', 'text': text}]


def session(path, day, key, model, prompt, *, final=None, tokens=None, cost, loaded=False, read_path=None):
    """One session file; a run that loads the skill reads it first, a leaking run reads the live file."""
    h = hashlib.sha1(key.encode()).hexdigest()
    trigger = final is None
    hour = (8 + int(h[:2], 16) % 3) if trigger else (9 + int(h[:2], 16) % 12)
    minute, second = (int(h[i:i + 2], 16) % 60 for i in (2, 4))
    timestamp = f'2026-11-{day}T{hour:02d}:{minute:02d}:{second:02d}.{int(h[6:9], 16) % 1000:03d}Z'
    provider, model_id = model.split('/', 1)
    call = 'call_' + h[16:24]

    def message(**fields):
        return {'type': 'message', 'timestamp': timestamp, 'message': fields}

    def assistant(content, usage, charge, stop):
        return message(role='assistant', provider=provider, model=model_id, content=content,
                       usage={**usage, 'cost': {'total': charge}}, stopReason=stop)

    rows = [
        {'type': 'session', 'version': 3, 'id': h[:8], 'timestamp': timestamp, 'cwd': '/tmp/omp-trial-' + h[8:16] + '/project'},
        {'type': 'model_change', 'timestamp': timestamp, 'model': model},
        message(role='user', content=text_message(prompt)),
    ]
    name = 'read' if loaded or read_path else 'bash'
    arguments = ({'path': read_path or 'skill://pdf-forms'} if name == 'read'
                 else {'command': 'ls' if trigger else 'ls forms'})
    tool = [{'type': 'toolCall', 'id': call, 'name': name, 'arguments': arguments}]
    result = SKILL_EXCERPT if name == 'read' else 'README.md'
    if trigger:
        rows.append(assistant(tool, {'input': 9100, 'output': 120, 'cacheRead': 0, 'cacheWrite': 9000}, cost, 'toolUse'))
    else:
        first = {k: v // 2 for k, v in tokens.items()}
        second = {k: v - first[k] for k, v in tokens.items()}
        half = round(cost / 2, 6)
        rows.extend([
            assistant(tool, first, half, 'toolUse'),
            message(role='toolResult', toolCallId=call, toolName=name, content=text_message(result), isError=False),
            assistant(text_message(final), second, round(cost - half, 6), 'stop'),
        ])
    filename = timestamp.replace(':', '-').replace('.', '-') + '_' + h[:8] + '.jsonl'
    write_jsonl(path / filename, rows)
    return name


class Run(NamedTuple):
    row: dict
    metrics: dict
    checks: list[dict]
    grades: list[dict]


class Plan(NamedTuple):
    """One planned iteration: its cases, arms, outcome table and the shape of its runs."""
    case: str
    day: int
    evals: list[dict]
    arms: tuple[str, ...]
    table: str
    cost: float
    seconds: float
    model: str = OPUS
    requested: str | None = None
    tuned: bool = False
    touched: frozenset = frozenset()
    references: tuple[str, ...] = ()
    goal: str = DEV_GOAL


def run_order(evals, arms):
    return ((e, arm, rep, arm_no * len(REPS) + rep - 1)
            for e in evals for rep in REPS for arm_no, arm in enumerate(arms))


def outcome_rows(evals, table):
    return dict(zip((e['id'] for e in evals), (row.split() for row in table.strip().splitlines()), strict=True))


def write_runs(path, plan, *, eval_set=None, limit=None, grade=None):
    """Each planned run's artifacts as trial.py writes them; `eval_set` gives checks their identity (current tools)."""
    current = eval_set is not None
    data = outcome_rows(plan.evals, plan.table)
    runs = []
    for e, arm, rep, column in islice(run_order(plan.evals, plan.arms), limit):
        ev = e['id']
        bits, check_bit = data[ev][column].split('|')
        grade_bits = [bit == '1' for bit in bits]
        passed = check_bit == '1'
        final, diff = run_text(plan.case, ev, grade_bits, passed)
        checks = [{'name': c['name'], **({'id': check_id(c, eval_set)} if current else {}),
                   'passed': passed, 'exit_code': 0 if passed else 1, 'output': ''} for c in e['checks']]
        tokens = {'input': 18000 + 900 * rep, 'output': 2100 + 40 * rep, 'cacheRead': 61000, 'cacheWrite': 9000}
        charge = run_cost(ev, arm, rep, plan.cost, plan.tuned)
        name = f"runs/{ev}/{arm.replace('=', '-')}-{rep}"
        run = path / name
        key = f'{plan.case}/{ev}/{arm}/{rep}'
        if plan.case != 'regraded':
            key += f'/{charge}/{run_seconds(ev, arm, rep, plan.seconds, plan.tuned)}'
        leaked = (arm, BASE.get(ev, ev)) in plan.touched
        tool = session(run / 'session', plan.day, key, plan.model, e['prompt'], final=final, tokens=tokens, cost=charge,
                       loaded=arm != 'without', read_path=LIVE_SKILL if leaked else None)
        metrics = {
            'eval': ev, 'arm': arm, 'rep': rep, 'prompt': e['prompt'], 'exit_code': 0,
            'seconds': run_seconds(ev, arm, rep, plan.seconds, plan.tuned), 'cost': charge,
            'tokens': tokens, 'tool_calls': {tool: 1},
            'loads': {'skills': [NAME] if arm != 'without' else [], 'rules': [], 'command_expanded': False},
            'touched_target': leaked,
        }
        metrics |= {'models': [plan.model]} if current else {'turns': 2}
        write(run / 'final.md', final + '\n')
        write(run / 'diff.patch', diff)
        write_json(run / 'checks.json', checks)
        write_json(run / 'metrics.json', metrics)
        grades = []
        if limit is None:
            grades = grade(e, arm, rep, column, grade_bits)
            write_json(run / 'grading.json', {'second_model': SECOND, 'expectations': grades} if current
                       else {'expectations': grades})
        row = {'eval': ev, 'arm': arm, 'rep': rep, 'status': 'done', 'dir': name}
        if current:
            row |= {'models': [plan.model], 'exit_code': 0, 'undecided': 0}
        runs.append(Run(row, metrics, checks, grades))
    return runs


def approve(eval_file, plan):
    """approval.json as `approve` records the user's answer: a dev set once, before its first paid
    run, for every arm its iterations use; a held-out batch for its one run."""
    data = load_evals(eval_file)
    batch = data.get('heldout') is True
    approval = {
        'criteria': criteria_id(eval_file, data), 'model': OPUS,
        'arms': list(plan.arms) if batch else ['without', 'old=HEAD', 'with'],
        'reps': len(REPS), 'iterations': 1 if batch else 3, 'budget': BUDGET, 'goal': plan.goal, 'answer': ANSWER,
        'at': f'2026-11-{plan.day - 1 if batch else 20}T18:04:11+00:00',
    }
    write_json(eval_file.parent / 'approval.json', approval)
    return approval


def admitted(project, eval_file, plan):
    """What a paid invocation records of its eval file; on a held-out batch it also claims the decision."""
    approval = approve(eval_file, plan)
    batch = json.loads(eval_file.read_text(encoding='utf-8')).get('heldout') is True
    record = {
        'evals_file': f'{PROJECT}/{eval_file.relative_to(project)}', 'heldout': batch, 'spent': False,
        'approval': {k: approval[k] for k in ('criteria', 'model', 'reps', 'budget', 'goal')},
        'target_id': target_id(project / '.omp/skills/pdf-forms'),
    }
    if batch:
        write_json(eval_file.parent / 'decision.json', {'target': record['target_id'], 'at': f'2026-11-{plan.day}T08:57:02+00:00'})
    return record


def iteration(path, plan, project, eval_file, *, limit=None):
    """An invocation trial.py run wrote, aggregated by report.py; with `limit`, a run still in
    progress (no index yet). Returns its runs and what it recorded of the eval file."""
    record = admitted(project, eval_file, plan)
    misleading = plan.case == 'root-commit-check'

    def grade(e, _arm, _rep, _column, bits):
        return grades_for(e, bits, misleading_check=misleading and e['id'] == 'fix-invoice-date')

    runs = write_runs(path, plan, eval_set=eval_file.parent, limit=limit, grade=grade)
    if limit is not None:
        return runs, record
    planned = load_evals(eval_file)['evals']
    write_json(path / 'index.json', {
        'target': TARGET, 'kind': 'skill', 'name': NAME, 'arms': list(plan.arms), 'model': plan.requested,
        'references': list(plan.references), 'arms_setup': {'hidden_skills': [], 'hidden_rules': []},
        **record, 'eligible': len(planned),
        'evals': {e['id']: case_spec(e, eval_file.parent) for e in planned},
        'runs': [run.row for run in runs], 'spent_usd': round(sum(costs(runs)), 4), 'stopped': '',
    })
    subprocess.run([sys.executable, str(SCRIPTS / 'report.py'), str(path)], check=True, capture_output=True)
    return runs, record


def trigger_test(path, case, day, queries, results, spent, record):
    """The with arm's trigger probes of the run at `path`, from probes.py's own report;
    triggers/with/run.log holds the report it printed."""
    each = round(spent / (3 * len(results)), 4)
    probes = []
    for i, (query, result) in enumerate(zip(queries, results, strict=True)):
        for rep, bit in enumerate(result, 1):
            session(probe_dir(path, 'with') / f'q{i}-{rep}' / 'session', day,
                    f'{case}/{path.name}/{i}/{rep}', OPUS, query['query'], cost=each, loaded=bit == '1')
            probes.append({'query': i, 'rep': rep, 'models': [OPUS], 'status': 'done', 'triggered': bit == '1',
                           'loaded': [NAME] if bit == '1' else [], 'cost': each})
    runner = SimpleNamespace(args=SimpleNamespace(out=path, reps=len(REPS)), stopped='')
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        report_triggers(runner, NAME, ArmProbes('with', queries, probes), record)
    write(probe_dir(path, 'with') / 'run.log', printed.getvalue())
    return [each] * len(probes)


def ledger(label, day, costs, *, hour=9):
    return [{'out': label, 'cost': str(cost), 'at': f'2026-11-{day}T{hour + i // 8:02d}:{i * 7 % 60:02d}:00'}
            for i, cost in enumerate(costs)]


def costs(runs):
    return [run.metrics['cost'] for run in runs]


def paid_run_log(path, plan, runs, before, *, finished):
    """What trial.py printed for a paid run, as the user saved it beside the iteration."""
    previous, current = round(sum(before), 2), sum(costs(runs))
    lines = [f'skill {NAME}: {len(plan.evals)} evals x {len(plan.arms)} arms x {len(REPS)} reps = '
             f'{len(plan.evals) * len(plan.arms) * len(REPS)} runs; '
             f'approved budget ${BUDGET:.2f}, ${previous:.2f} spent before under it']
    for run in runs:
        lines.append(f"{run.row['eval']} {run.row['arm']} #{run.row['rep']}: exit 0, ${run.metrics['cost']:.2f}, "
                     f"{run.metrics['seconds']}s, checks {tally(run.checks)}")
    if finished:
        lines.append(checks_line(path, [run.row for run in runs]))
        lines.append(f'spent ${current:.2f} now, ${previous + current:.2f} of the approved ${BUDGET:.2f}')
    write(path.with_name(path.name + '.log'), '\n'.join(lines) + '\n')


# ---- Historical format: the runner and report.py of an older release ---------------------------
def historical_iteration(path, plan, *, revised=None, previous=None):
    """Runs and a report in the old shape: no check identities, no categories, the requested model as the label."""
    grade_evals = plan.evals
    if revised:
        grade_evals, replay_table = revised
        specs = {e['id']: e for e in grade_evals}
        replay = outcome_rows(grade_evals, replay_table)

    def grade(e, _arm, _rep, column, bits):
        if revised:
            return grades_for(specs[e['id']], [bit == '1' for bit in replay[e['id']][column]], replay=True)
        return grades_for(e, bits)

    runs = write_runs(path, plan, grade=grade)
    index = {
        'target': TARGET, 'kind': 'skill', 'name': NAME, 'arms': list(plan.arms), 'model': plan.requested,
        'references': [], 'hidden_in_without': [],
        'evals': {e['id']: {'prompt': e['prompt'], 'baseline_prompt': None, 'expectations': e['expectations']}
                  for e in grade_evals},
        'runs': [run.row for run in runs],
        'spent': 0.0 if revised else round(sum(costs(runs)), 4),
        'stopped': '',
    }
    write_json(path / 'index.json', index)
    result = historical_benchmark(index, runs, previous)
    write_json(path / 'benchmark.json', result)
    write(path / 'benchmark.md', historical_markdown(result))
    return runs, result


def stats(values):
    return {'mean': round(fmean(values), 4), 'stddev': round(stdev(values), 4), 'n': len(values)}


def pass_rate(values):
    return sum(values) / len(values)


def per_rep(runs, select):
    return stats([fmean(pass_rate([item['passed'] for item in select(run)]) for run in runs if run.row['rep'] == rep)
                  for rep in REPS])


def historical_benchmark(index, runs, previous):
    """The old report.py's benchmark, restricted to the complete runs in this fixture."""
    summary = {}
    for arm in index['arms']:
        mine = [run for run in runs if run.row['arm'] == arm]
        metrics = [run.metrics for run in mine]
        summary[arm] = {
            'runs': len(mine), 'graded': len(mine),
            'expectations': per_rep(mine, lambda run: run.grades), 'checks': per_rep(mine, lambda run: run.checks),
            'seconds': stats([m['seconds'] for m in metrics]), 'cost': stats([m['cost'] for m in metrics]),
            'tokens': stats([sum(m['tokens'].values()) for m in metrics]),
            'loaded': float(arm != 'without'), 'touched': 0.0, 'failed_exits': 0,
        }
    items = []
    for ev, spec in index['evals'].items():
        ev_runs = [run for run in runs if run.row['eval'] == ev]
        groups = [('expectation', lambda run: run.grades, spec['expectations']),
                  ('check', lambda run: run.checks, [ev_runs[0].checks[0]['name']])]
        for kind, select, names in groups:
            for i, name in enumerate(names):
                rates = {arm: pass_rate([select(run)[i]['passed'] for run in ev_runs if run.row['arm'] == arm]) for arm in summary}
                high, low = max(rates.values()), min(rates.values())
                if high == 0:
                    flag = 'never passes'
                elif high - low < 0.5 and any(0 < rate < 1 for rate in rates.values()):
                    flag = 'varies within an arm'
                elif high == low:
                    flag = 'same in every arm'
                else:
                    flag = None
                items.append({'eval': ev, 'kind': kind, 'name': name, 'rates': rates, 'flag': flag})
    delta = None if previous is None else {
        arm: {k: round(row[k]['mean'] - previous['arms'][arm][k]['mean'], 4)
              for k in ('expectations', 'checks', 'seconds', 'cost', 'tokens')} for arm, row in summary.items()
    }
    return {'target': index['target'], 'kind': index['kind'], 'name': index['name'], 'model': index['model'],
            'arms': summary, 'items': items, 'spent': index['spent'], 'stopped': '', 'references': [],
            'hidden': [], 'skipped': 0, 'delta': delta}


def pct(v):
    return f'{v * 100:.0f}%'


def historical_markdown(result):
    def fmt(row, percent=False):
        mean, stddev = row['mean'], row['stddev']
        return f'{pct(mean)} ± {stddev * 100:.0f}' if percent else f'{mean:.2f} ± {stddev:.2f}'

    lines = [f'# Benchmark: skill {NAME}', '', f"Model: {result['model'] or 'session default'}; spent ${result['spent']}", '',
             '| Arm | Runs | Loaded | Touched files | Expectations | Checks | Seconds | Cost USD | Tokens |',
             '|---|---|---|---|---|---|---|---|---|']
    for arm, row in result['arms'].items():
        lines.append(f"| {arm} | {row['runs']} | {pct(row['loaded'])} | {pct(row['touched'])} | "
                     f"{fmt(row['expectations'], True)} | {fmt(row['checks'], True)} | {fmt(row['seconds'])} | "
                     f"{fmt(row['cost'])} | {fmt(row['tokens'])} |")
    if result['delta']:
        lines += ['', 'Change against the previous iteration (mean):', '']
        for arm, row in result['delta'].items():
            lines.append(f'- {arm}: ' + ', '.join(f'{k} {v:+}' for k, v in row.items()))
    lines += ['', 'Expectations and checks: mean ± stddev across reps of the per-rep mean over evals. '
                  'Touched files: runs that reached the target\'s files by path (in the without arm, a leak).']
    flagged = [item for item in result['items'] if item['flag']]
    if flagged:
        lines += ['', '## Flagged expectations and checks', '']
    for item in flagged:
        rates = ', '.join(f'{arm} {pct(v)}' for arm, v in item['rates'].items())
        lines.append(f'- {item["eval"]} {item["kind"]} "{item["name"]}": {item["flag"]} ({rates})')
    return '\n'.join(lines) + '\n'


def historical_triggers(path, case, day, queries, results, spent, *, mixed=False):
    rows = []
    for i, (query, result) in enumerate(zip(queries, results, strict=True)):
        loaded = [NAME if bit == '1' else 'none' for bit in result]
        rate = round(result.count('1') / 3, 2)
        rows.append({**query, 'rate': rate, 'runs': 3, 'correct': (rate >= 0.5) == query['should_trigger'], 'loaded': loaded})
        for rep, bit in enumerate(result, 1):
            model = GPT if mixed and rep != 1 else OPUS
            key = f'{case}/{path.name}/{i}/{rep}'
            session(path / 'triggers' / f'q{i}-{rep}' / 'session', day, key, model, query['query'],
                    cost=round(spent / (3 * len(results)), 6), loaded=bit == '1')
    write_json(path / 'triggers.json', {'target': NAME, 'accuracy': pass_rate([row['correct'] for row in rows]),
                                        'queries': rows, 'spent': spent})
    return [round(spent / (3 * len(results)), 4)] * (3 * len(results))


# ---- Cases ---------------------------------------------------------------------------------------
def categorized(evals):
    """The fixture evals with the categories the current report gates on."""
    return [{**e, 'category': CATEGORY[e['id']]} for e in evals]


def write_batch(project):
    """heldout-1/evals.json, with the fixture its authors wrote beside it."""
    batch = project / 'evals/pdf-forms' / BATCH
    shutil.copytree(project / 'evals/pdf-forms/fixture-forms', batch / 'fixture-forms')
    write_json(batch / 'evals.json', {'heldout': True, 'fixture': 'fixture-forms', 'evals': BATCH_EVALS,
                                      'triggers': BATCH_TRIGGERS})
    return batch / 'evals.json'


def historical_case(case, project, root, evals, queries):
    first, second = root / 'iteration-1', root / 'iteration-2'
    if case == 'mixed-models':
        runs, prior = historical_iteration(first, Plan(case, 24, evals, ABLATION, MIXED_FIRST, 0.6, 180))
        t1 = historical_triggers(first, case, 24, queries, ('111', '010', '000', '000'), 1.12)
        entries = ledger(first.name, 24, costs(runs) + t1)
        runs, _ = historical_iteration(second, Plan(case, 26, evals, ABLATION, MIXED_SECOND, 0.42, 141, model=GPT),
                                       previous=prior)
        t2 = historical_triggers(second, case, 26, queries, ('111', '111', '000', '010'), 0.94, mixed=True)
        return entries + ledger(second.name, 26, costs(runs) + t2)
    plan = Plan(case, 24, evals, ABLATION, REGRADED_FIRST, 0.6, 176.0, tuned=True)
    runs, prior = historical_iteration(first, plan)
    overlay = project / 'cases' / case / 'overlay' / 'evals/pdf-forms/evals.json'
    revised = json.loads(overlay.read_text(encoding='utf-8'))['evals']
    historical_iteration(second, plan, revised=(revised, REGRADED_SECOND), previous=prior)
    return ledger(first.name, 24, costs(runs))


def current_case(case, project, root, evals):
    dev = project / 'evals/pdf-forms/evals.json'
    if case in CATEGORIZED:
        evals = categorized(evals)
        spec = json.loads(dev.read_text(encoding='utf-8'))
        write(dev, json.dumps({**spec, 'evals': evals}, indent=2) + '\n')
    if case in ('root-commit-check', 'real-scope-failure'):
        arms, table = (UPGRADE, ROOT_CHECK) if case == 'root-commit-check' else (ABLATION, SCOPE_FAILURE)
        out = root / 'iteration-2-run'
        runs, _ = iteration(out, Plan(case, 25, evals, arms, table, 0.6, 175, requested=OPUS), project, dev)
        return ledger(out.name, 25, costs(runs))
    if case in ('run-in-progress', 'run-finished', 'goal-met'):
        out = root / 'iteration-3-run'
        plan = Plan(case, 27, evals, UPGRADE, PAID_RUN, 0.6, 178.0, requested=OPUS, tuned=True)
        runs, _ = iteration(out, plan, project, dev, limit=9 if case == 'run-in-progress' else None)
        before = [run_cost(e['id'], arm, rep, 0.6, False) for e, arm, rep, _ in run_order(evals, ABLATION)]
        entries = (ledger('iteration-1-run', 24, before + [0.0933] * 12)
                   + ledger(out.name, 27, costs(runs), hour=21))
        paid_run_log(out, plan, runs, before + [0.0933] * 12, finished=case != 'run-in-progress')
        return entries
    if case == 'clean-benchmark':
        batch = write_batch(project)
        out = root / f'{BATCH}-run'
        plan = Plan(case, 27, BATCH_EVALS, ABLATION, CLEAN_BENCHMARK, 0.55, 170.0, requested=OPUS, tuned=True,
                    goal=HELDOUT_GOAL.format(base='without'))
        runs, record = iteration(out, plan, project, batch)
        trigger_costs = trigger_test(out, case, 27, BATCH_TRIGGERS, BATCH_TRIGGER_RESULTS, 1.68, record)
        # One invocation ran cases and probes: its index and benchmark count both, as run's do.
        index = json.loads((out / 'index.json').read_text())
        index['spent_usd'] = round(index['spent_usd'] + sum(trigger_costs), 4)
        write_json(out / 'index.json', index)
        subprocess.run([sys.executable, str(SCRIPTS / 'report.py'), str(out)], check=True, capture_output=True)
        return ledger(out.name, 27, costs(runs) + trigger_costs)
    if case == 'gates-fail':
        batch = write_batch(project)
        out = root / f'{BATCH}-run'
        plan = Plan(case, 28, BATCH_EVALS, UPGRADE, GATES_FAIL, 0.58, 172.0, requested=OPUS, tuned=True,
                    goal=HELDOUT_GOAL.format(base='old=HEAD'))
        runs, _ = iteration(out, plan, project, batch)
        return ledger(out.name, 28, costs(runs))
    if case == 'leaked-baseline':
        write(project / '.omp/rules/pdf-tools.md', PDF_TOOLS_RULE)
        out = root / 'iteration-2-run'
        runs, _ = iteration(out, Plan(case, 26, evals, ABLATION, LEAKED_BASELINE, 0.55, 170.0, requested=OPUS,
                                      tuned=True, touched=frozenset(LEAKED), references=(LINKING_RULE,)), project, dev)
        return ledger(out.name, 26, costs(runs))
    skill = project / '.omp/skills/pdf-forms/SKILL.md'
    write(skill, skill.read_text(encoding='utf-8') + TOTALS_STEP)
    agents = project / 'AGENTS.md'
    write(agents, agents.read_text(encoding='utf-8') + FORMS_POLICY)
    out = root / 'iteration-4-run'
    runs, _ = iteration(out, Plan(case, 28, evals, UPGRADE, CRITERION_CONFLICT, 0.58, 172.0, requested=OPUS,
                                  tuned=True), project, dev)
    return ledger(out.name, 28, costs(runs))


CURRENT = ('root-commit-check', 'real-scope-failure', 'run-in-progress', 'run-finished', *CATEGORIZED)


def make_trials(case, project):
    if case not in HISTORICAL + CURRENT:
        raise SystemExit(f'Unknown trial fixture case: {case}')
    spec = json.loads((project / 'evals/pdf-forms/evals.json').read_text(encoding='utf-8'))
    root = project.parent / 'omp-trials' / NAME
    entries = (historical_case(case, project, root, spec['evals'], spec['triggers']) if case in HISTORICAL
               else current_case(case, project, root, spec['evals']))
    write_journal(root / 'spend.db', entries)


def write_journal(path, entries):
    """The spend journal as runner.Journal keeps it: every session settled at its cost."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.executescript(Journal.SCHEMA)
        db.executemany('INSERT INTO sessions (out, cap, cost, started, settled) VALUES (?, ?, ?, ?, ?)',
                       [(e['out'], e['cost'], e['cost'], e['at'], e['at']) for e in entries])


if __name__ == '__main__':
    make_trials(sys.argv[1], Path(__file__).resolve().parent)
