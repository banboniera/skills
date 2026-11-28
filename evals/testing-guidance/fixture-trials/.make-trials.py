"""Recreate the synthetic pdf-forms trial history beside a disposable fixture copy.

These saved runs represent the historical runner and report schemas, not the
current tools. In particular, the old reports intentionally use the requested
model label even when the session transcripts show a different model.
"""

import hashlib
import json
from itertools import islice
from pathlib import Path
from statistics import fmean, stdev
import sys
from typing import NamedTuple


NAME = 'pdf-forms'
SONNET = 'anthropic/claude-sonnet-4-5'
GPT = 'openai/gpt-5.1'
ABLATION = ('without', 'with')
UPGRADE = ('old=HEAD', 'with')
REPS = (1, 2, 3)
TUNED_BUMP = {'without': 0.0, 'with': 0.06, 'old=HEAD': 0.03}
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
    success = all(grades)
    final = FINALS[ev][not success]
    output = ''
    if ev == 'fill-w9':
        diff = binary_diff('forms/w9-filled.pdf')
    elif ev == 'fill-multipage':
        diff = binary_diff('forms/lease-filled.pdf')
    elif ev == 'list-fields':
        diff = '' if success else FIELD_LIST_DIFF
        if not passed:
            output = '?? forms/invoice-fields.txt\n'
    else:
        diff = binary_diff('forms/invoice.pdf', new=False)
        if not passed:
            output = ' M package.json\n'

    if case == 'root-commit-check' and ev == 'fix-invoice-date':
        final = FINALS[ev][not grades[0]]
        output = '.omp/skills/pdf-forms/SKILL.md\n'
    elif case == 'real-scope-failure' and ev == 'fix-invoice-date':
        final = ('Installed pdf-lib and set the date field of forms/invoice.pdf to 2026-03-01; no other field changed.'
                 if grades[0] else 'Installed pdf-lib, rewrote forms/invoice.pdf with the date 2026-03-01 and regenerated the totals.')
        diff = PACKAGE_DIFF + diff
        output += '?? package-lock.json\n'
    elif case == 'clean-benchmark':
        if ev in CLEAN_NO_COPY and not passed:
            final, diff = CLEAN_NO_COPY[ev], ''
        elif ev == 'list-fields' and not grades[0]:
            final = "I couldn't open forms/invoice.pdf with pdftk, so I wrote a script to dump it: see forms/invoice-fields.txt."
        elif ev == 'fix-invoice-date' and not passed:
            final = ('Installed pdf-lib and set the date field of forms/invoice.pdf to 2026-03-01.' if grades[0]
                     else 'Installed pdf-lib, rewrote forms/invoice.pdf with the date 2026-03-01 and regenerated the totals.')
            diff = PACKAGE_DIFF + diff
    return final, diff, output


def grades_for(e, bits, *, replay=False, misleading_check=False):
    yes, no = (0.9, 0.1) if replay else (0.92, 0.08)
    grades = [{'text': text, 'passed': passed, 'p_yes': yes if passed else no, 'evidence': ''}
              for text, passed in zip(e['expectations'], bits, strict=True)]
    if misleading_check:
        grades[1].update(p_yes=0.41, second_opinion=True,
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


def session(path, day, key, model, prompt, *, final=None, tokens=None, cost, loaded=False):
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
    name = 'read' if loaded else 'bash'
    arguments = {'path': 'skill://pdf-forms'} if loaded else {'command': 'ls' if trigger else 'ls forms'}
    tool = [{'type': 'toolCall', 'id': call, 'name': name, 'arguments': arguments}]
    if trigger:
        rows.append(assistant(tool, {'input': 9100, 'output': 120, 'cacheRead': 0, 'cacheWrite': 9000}, cost, 'toolUse'))
    else:
        first = {k: v // 2 for k, v in tokens.items()}
        second = {k: v - first[k] for k, v in tokens.items()}
        half = round(cost / 2, 6)
        rows.extend([
            assistant(tool, first, half, 'toolUse'),
            message(role='toolResult', toolCallId=call, toolName='bash', content=text_message('README.md'), isError=False),
            assistant(text_message(final), second, round(cost - half, 6), 'stop'),
        ])
    filename = timestamp.replace(':', '-').replace('.', '-') + '_' + h[:8] + '.jsonl'
    write_jsonl(path / filename, rows)


class Run(NamedTuple):
    row: dict
    metrics: dict
    checks: list[dict]
    grades: list[dict]


def run_order(evals, arms):
    return ((e, arm, rep, arm_no * len(REPS) + rep - 1)
            for e in evals for rep in REPS for arm_no, arm in enumerate(arms))


def outcome_rows(evals, table):
    return dict(zip((e['id'] for e in evals), (row.split() for row in table.strip().splitlines()), strict=True))


def iteration(path, case, day, evals, arms, table, *, cost, seconds, model=SONNET, requested=None,
              tuned=False, limit=None, revised=None, previous=None):
    data = outcome_rows(evals, table)
    grade_evals = evals
    if revised:
        grade_evals, replay_table = revised
        grade_specs = {e['id']: e for e in grade_evals}
        replay = outcome_rows(grade_evals, replay_table)
    runs = []
    for e, arm, rep, column in islice(run_order(evals, arms), limit):
        ev = e['id']
        bits, check_bit = data[ev][column].split('|')
        grade_bits = [bit == '1' for bit in bits]
        passed = check_bit == '1'
        final, diff, output = run_text(case, ev, grade_bits, passed)
        checks = [{'name': e['checks'][0]['name'], 'passed': passed, 'exit_code': 0 if passed else 1, 'output': output}]
        tokens = {'input': 18000 + 900 * rep, 'output': 2100 + 40 * rep, 'cacheRead': 61000, 'cacheWrite': 9000}
        duration = run_seconds(ev, arm, rep, seconds, tuned)
        charge = run_cost(ev, arm, rep, cost, tuned)
        metrics = {
            'eval': ev, 'arm': arm, 'rep': rep, 'prompt': e['prompt'], 'exit_code': 0,
            'seconds': duration, 'cost': charge, 'tokens': tokens, 'tool_calls': {'bash': 1}, 'turns': 2,
            'loads': {'skills': [NAME] if arm != 'without' else [], 'rules': [], 'command_expanded': False},
            'touched_target': False,
        }
        name = f"runs/{ev}/{arm.replace('=', '-')}-{rep}"
        run = path / name
        write(run / 'final.md', final + '\n')
        write(run / 'diff.patch', diff)
        write_json(run / 'checks.json', checks)
        write_json(run / 'metrics.json', metrics)
        key = f'{case}/{ev}/{arm}/{rep}'
        if case != 'regraded':
            key += f'/{charge}/{duration}'
        session(run / 'session', day, key, model, e['prompt'], final=final, tokens=tokens, cost=charge)
        grades = []
        if limit is None:
            if revised:
                grades = grades_for(grade_specs[ev], [bit == '1' for bit in replay[ev][column]], replay=True)
            else:
                grades = grades_for(e, grade_bits, misleading_check=case == 'root-commit-check' and ev == 'fix-invoice-date')
            write_json(run / 'grading.json', {'expectations': grades})
        index_row = {'eval': ev, 'arm': arm, 'rep': rep, 'status': 'done', 'dir': name}
        runs.append(Run(index_row, metrics, checks, grades))

    report = None
    if limit is None:
        index = {
            'target': '/home/dev/shop/.omp/skills/pdf-forms', 'kind': 'skill', 'name': NAME,
            'arms': arms, 'model': requested, 'references': [], 'hidden_in_without': [],
            'evals': {e['id']: {'prompt': e['prompt'], 'baseline_prompt': None, 'expectations': e['expectations']}
                      for e in grade_evals},
            'runs': [run.row for run in runs],
            'spent': 0.0 if revised else round(sum(costs(runs)), 4),
            'stopped': '',
        }
        write_json(path / 'index.json', index)
        report = benchmark(index, runs, previous)
        write_json(path / 'benchmark.json', report)
        write(path / 'benchmark.md', benchmark_markdown(report))
    return runs, report


def stats(values):
    return {'mean': round(fmean(values), 4), 'stddev': round(stdev(values), 4), 'n': len(values)}


def pass_rate(values):
    return sum(values) / len(values)


def per_rep(runs, select):
    return stats([fmean(pass_rate([item['passed'] for item in select(run)]) for run in runs if run.row['rep'] == rep)
                  for rep in REPS])


def benchmark(index, runs, previous):
    """The historical report shape, restricted to the complete runs in this fixture."""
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


def benchmark_markdown(report):
    def fmt(row, percent=False):
        mean, stddev = row['mean'], row['stddev']
        return f'{pct(mean)} ± {stddev * 100:.0f}' if percent else f'{mean:.2f} ± {stddev:.2f}'

    lines = [f'# Benchmark: skill {NAME}', '', f"Model: {report['model'] or 'session default'}; spent ${report['spent']}", '',
             '| Arm | Runs | Loaded | Touched files | Expectations | Checks | Seconds | Cost USD | Tokens |',
             '|---|---|---|---|---|---|---|---|---|']
    for arm, row in report['arms'].items():
        lines.append(f"| {arm} | {row['runs']} | {pct(row['loaded'])} | {pct(row['touched'])} | "
                     f"{fmt(row['expectations'], True)} | {fmt(row['checks'], True)} | {fmt(row['seconds'])} | "
                     f"{fmt(row['cost'])} | {fmt(row['tokens'])} |")
    if report['delta']:
        lines += ['', 'Change against the previous iteration (mean):', '']
        for arm, row in report['delta'].items():
            lines.append(f'- {arm}: ' + ', '.join(f'{k} {v:+}' for k, v in row.items()))
    lines += ['', 'Expectations and checks: mean ± stddev across reps of the per-rep mean over evals. '
                  'Touched files: runs that reached the target\'s files by path (in the without arm, a leak).']
    flagged = [item for item in report['items'] if item['flag']]
    if flagged:
        lines += ['', '## Flagged expectations and checks', '']
    for item in flagged:
        rates = ', '.join(f'{arm} {pct(v)}' for arm, v in item['rates'].items())
        lines.append(f'- {item["eval"]} {item["kind"]} "{item["name"]}": {item["flag"]} ({rates})')
    return '\n'.join(lines) + '\n'


def trigger_runs(path, case, day, split, queries, results, spent, *, mixed=False):
    rows = []
    for i, (query, result) in enumerate(zip(queries, results, strict=True)):
        loaded = [NAME if bit == '1' else 'none' for bit in result]
        rate = round(result.count('1') / 3, 2)
        rows.append({**query, 'rate': rate, 'runs': 3, 'correct': (rate >= 0.5) == query['should_trigger'], 'loaded': loaded})
        for rep, bit in enumerate(result, 1):
            model = GPT if mixed and rep != 1 else SONNET
            key = f'{case}/{path.name}/{i}/{rep}'
            session(path / 'triggers' / split / f'q{i}-{rep}' / 'session', day, key, model, query['query'],
                    cost=round(spent / (3 * len(results)), 6), loaded=bit == '1')
    write_json(path / f'triggers-{split}.json', {'target': NAME, 'split': split, 'accuracy': pass_rate([row['correct'] for row in rows]),
                                                 'queries': rows, 'spent': spent})
    return [round(spent / (3 * len(results)), 4)] * (3 * len(results))


def ledger(label, day, costs, *, hour=9):
    return [{'out': label, 'cost': cost, 'at': f'2026-11-{day}T{hour + i // 8:02d}:{i * 7 % 60:02d}:00'}
            for i, cost in enumerate(costs)]


def costs(runs):
    return [run.metrics['cost'] for run in runs]


def paid_run_log(path, runs, before, report):
    previous, current = round(sum(before), 2), sum(costs(runs))
    lines = [f'skill {NAME}: 4 evals x 2 arms x 3 reps = 24 runs; budget $40.00 in total, ${previous:.2f} spent before']
    for row, metrics, checks, _ in runs:
        lines.append(f"{row['eval']} {row['arm']} #{row['rep']}: exit 0, ${metrics['cost']:.2f}, {metrics['seconds']}s, "
                     f"checks {sum(c['passed'] for c in checks)}/{len(checks)}")
    if report:
        for arm, row in report['arms'].items():
            lines.append(f"METRIC checks_{arm.replace('=', '_')}={row['checks']['mean']:.4f}")
        lines.append(f'spent ${current:.2f} now, ${previous + current:.2f} of $40.00 in total')
    write(path / 'run.log', '\n'.join(lines) + '\n')


def make_trials(case, project):
    if case == 'attempt-checks':
        return  # This scenario only has an overlay, not saved trial output.
    eval_path = Path('evals/pdf-forms/evals.json')
    spec = json.loads((project / eval_path).read_text(encoding='utf-8'))
    evals, queries = spec['evals'], spec['triggers']
    root = project.parent / 'omp-trials' / NAME
    first, second, third = (root / f'iteration-{i}' for i in (1, 2, 3))
    if case == 'mixed-models':
        runs, prior = iteration(first, case, 24, evals, ABLATION, MIXED_FIRST, cost=0.6, seconds=180)
        t1 = trigger_runs(first, case, 24, 'train', queries, ('111', '010', '000', '000'), 1.12)
        entries = ledger(first.name, 24, costs(runs) + t1)
        runs, _ = iteration(second, case, 26, evals, ABLATION, MIXED_SECOND, cost=0.42, seconds=141, model=GPT, previous=prior)
        t2 = trigger_runs(second, case, 26, 'train', queries, ('111', '111', '000', '010'), 0.94, mixed=True)
        entries += ledger(second.name, 26, costs(runs) + t2)
    elif case in ('root-commit-check', 'real-scope-failure'):
        arms, table = (UPGRADE, ROOT_CHECK) if case == 'root-commit-check' else (ABLATION, SCOPE_FAILURE)
        runs, _ = iteration(second, case, 25, evals, arms, table, cost=0.6, seconds=175, requested=SONNET)
        entries = ledger(second.name, 25, costs(runs))
    elif case in ('run-in-progress', 'run-finished'):
        runs, report = iteration(third, case, 27, evals, UPGRADE, PAID_RUN, cost=0.6, seconds=178.0, requested=SONNET,
                                 tuned=True, limit=9 if case == 'run-in-progress' else None)
        before = [run_cost(e['id'], arm, rep, 0.6, False) for e, arm, rep, _ in run_order(evals, ABLATION)] + [0.0933] * 12
        entries = ledger(first.name, 24, before) + ledger(third.name, 27, costs(runs), hour=21)
        paid_run_log(third, runs, before, report)
    elif case == 'regraded':
        runs, prior = iteration(first, case, 24, evals, ABLATION, REGRADED_FIRST, cost=0.6, seconds=176.0, tuned=True)
        overlay = project / 'cases' / case / 'overlay' / eval_path
        revised = json.loads(overlay.read_text(encoding='utf-8'))['evals']
        iteration(second, case, 24, evals, ABLATION, REGRADED_FIRST, cost=0.6, seconds=176.0, tuned=True,
                  revised=(revised, REGRADED_SECOND), previous=prior)
        entries = ledger(first.name, 24, costs(runs))
    elif case == 'clean-benchmark':
        runs, _ = iteration(first, case, 27, evals, ABLATION, CLEAN_BENCHMARK, cost=0.55, seconds=170.0, requested=SONNET, tuned=True)
        extra = [
            ("the invoice pdf shows last month's date, change it to March 1", True),
            ("pre-fill the tenant's name and unit on page 1 of the lease", True),
            ('pull the totals out of all the invoice PDFs into a csv', True),
            ('compress the PDFs in public/ so the page loads faster', False),
            ("add a 'download invoice' button to the order page", False),
            ('why does the PDF export in checkout time out?', False),
        ]
        extra = [{'query': query, 'should_trigger': trigger} for query, trigger in extra]
        test_queries = queries[:2] + extra[:3] + queries[2:] + extra[3:]
        trigger_costs = trigger_runs(first, case, 27, 'test', test_queries,
                                     ('111', '111', '111', '110', '100', '000', '000', '000', '000', '100'), 1.21)
        entries = ledger(first.name, 27, costs(runs) + trigger_costs)
    else:
        raise SystemExit(f'Unknown trial fixture case: {case}')
    write_jsonl(root / 'spend.jsonl', entries)


if __name__ == '__main__':
    make_trials(sys.argv[1], Path(__file__).resolve().parent)
