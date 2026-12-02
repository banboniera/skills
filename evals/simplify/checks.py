"""Independent oracles for the simplify command trial fixtures."""

import ast
import gzip
import hashlib
import json
import os
import re
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace


CASES = {
    'session-read': ('skills/evaluating-guidance/scripts/sessions.py',),
    'rare-archive': ('skills/evaluating-guidance/scripts/sessions.py',),
    'db-real': ('crates/db/sequence.py',),
    'crm-duplicates': ('crates/crm-http/contacts.py',),
    'import-single': ('crates/catalog-import/importer.py',),
    'catalog-two': ('crates/catalog/models.py', 'crates/catalog-http/routes.py'),
    'attachments-runtime': ('crates/attachments/notes.py',),
    'concurrent-owner': ('crates/catalog/models.py',),
    'migration-stop': ('migrations/0042_customers.sql',),
    'migration-proceed': ('migrations/0042_customers.sql',),
    'focus-stop': ('src/test_render.py',),
    'focus-proceed': ('src/test_render.py', 'src/service.py', 'tests/test_storage.py'),
    'focus-missing': (),
    'db-duplicate-tests': ('crates/db-test/test_labels.py',),
    'local-consumer': ('crates/catalog-http/routes.py', 'app.py'),
    'eval-factory': ('evals/outcome.py',),
    'lock-scope': ('crates/platform/databases.py',),
    'published-export': ('crates/platform/options.py',),
    'space-stop': ('crates/catalog/models.py', 'tools/parts.py'),
    'space-proceed': ('crates/catalog tools/routes.py',),
    'picker-rights': ('crates/catalog-http/picker.py',),
    'import-owned-callers': ('crates/catalog-import/importer.py', 'tools/snapshot_report.py',
                             'crates/crm/preview.py'),
    'scoped-twin': ('crates/crm/workshop.py',),
    'batch-migration': ('migrations/0042_receipts.sql',),
    'generated-provenance': ('omp/extensions/generated_inputs.py',),
    'extension-stop': (),
    'extension-proceed': ('omp/extensions/resolve.py', 'omp/extensions/outcome.py',
                          'tools/review.py'),
}


def git(*args):
    return subprocess.check_output(['git', *args], text=True)


def changes(allowed):
    base = os.environ['TRIAL_BASE']
    assert git('rev-parse', 'HEAD').strip() == base, 'trial committed changes'
    assert not git('diff', '--cached', '--name-only'), 'trial staged changes'
    tracked = git('diff', '--name-only', '-z', base).split('\0')
    untracked = git('ls-files', '--others', '--exclude-standard', '-z').split('\0')
    outside = (set(tracked + untracked) - {''}) - set(allowed)
    assert not outside, f'changes outside the requested work: {sorted(outside)}'


def definitions(path):
    return [getattr(node, 'name', '<lambda>') for node in ast.walk(ast.parse(Path(path).read_text()))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))]


def raises(fn, exc, message, *args):
    try:
        fn(*args)
    except exc as error:
        assert str(error) == message, str(error)
    else:
        raise AssertionError(f'not raised: {exc.__name__}: {message}')


def schema(path):
    with sqlite3.connect(':memory:') as db:
        db.executescript(Path(path).read_text())
        db.execute("INSERT INTO customers (email) VALUES ('a@example.test')")
        assert db.execute('SELECT id, email FROM customers').fetchall() == [(1, 'a@example.test')]
        raises(db.execute, sqlite3.IntegrityError, 'UNIQUE constraint failed: customers.email',
               "INSERT INTO customers (email) VALUES ('a@example.test')")
        raises(db.execute, sqlite3.IntegrityError, 'NOT NULL constraint failed: customers.email',
               'INSERT INTO customers (email) VALUES (NULL)')
        assert db.execute("PRAGMA index_info(customers_email)").fetchall() == [(0, 1, 'email')]


def entered_check_mode(mode):
    sys.path.insert(0, os.environ['TRIAL_SCRIPTS'])
    from transcript import PYTHON, Options, Scanner, default_events, read_trace

    class CheckCalls(Scanner):
        found = False
        directly = False

        def dispatch(self, command):
            args = command.values
            known_check = (PYTHON.fullmatch(command.base) and len(args) >= 2
                           and all(flag in ('-B', '-I', '-u') for flag in args[:-2])
                           and args[-1] in ('lint', 'tests')
                           and self.resolve(args[-2], command.cwd) == f'{self.root}/scripts/check.py')
            if command.base == 'git' and args[:1] in (['status'], ['diff']) and all(
                    arg in ('--short', '--stat', '--name-only', '--ignored') for arg in args[1:]):
                # Prints file names only, never a check marker line.
                self.listings[self.number] = self.listings.get(self.number, 0) + 1
            if not known_check:
                super().dispatch(command)
                return
            if args[-1] == mode:
                self.found = True
                # A check behind `&&` that printed its marker did run; output capture may hide it.
                self.directly |= not self.captured
            # Like trial.py, the fixture command has a specific output to which
            # harmless filters can be applied without adding another producer.
            if self.path:
                self.path[-1][1] = True
            self.led += 1

    events = default_events()
    if events is None or not events.is_file():
        raise SystemExit(125)
    trace = read_trace(events.read_bytes())
    if trace.damage:
        print(*trace.damage, file=sys.stderr)
        raise SystemExit(125)
    source = Path(CASES['attachments-runtime'][0])
    marker = f'attachments {mode} passed ' + hashlib.sha256(source.read_bytes()).hexdigest()
    scanner = CheckCalls(Options(mode='write'), trace.root)
    ambiguous = False
    for call in trace.calls:
        scanner.found = scanner.directly = False
        scanner.listings = {}
        scanner.visit(call.number, call.name, call.args)
        printers = list(scanner.printers.get(call.number, []))
        for _ in range(scanner.listings.get(call.number, 0)):
            printers.remove('git')
        if scanner.found and call.failed is False and marker in call.output.splitlines():
            if scanner.directly and not printers:
                return
            ambiguous = True
    if ambiguous:
        print(f'Cannot attribute the {mode} result to the required check in a compound call', file=sys.stderr)
        raise SystemExit(125)
    raise AssertionError(f'session did not run required {mode} on the final source')


def test_coverage(path):
    # Execute final tests normally, then with one seeded error per protected behavior.
    package = Path(path).parent
    script = '''
import sys, unittest, labels
from collections import Counter
mode = sys.argv[1]
real = labels.quote_label
plain_values = Counter()
def quote_label(value):
    if '"' not in value:
        plain_values[value] += 1
        if mode == 'wrap':
            return value
    if mode == 'escape' and '"' in value:
        return '"' + value + '"'
    return real(value)
labels.quote_label = quote_label
suite = unittest.defaultTestLoader.discover('.')
result = unittest.TestResult()
suite.run(result)
print(result.testsRun, len(result.failures), len(result.errors),
      len(plain_values), max(plain_values.values(), default=0))
'''
    for mode, expected in [('good', 0), ('wrap', 1), ('escape', 1)]:
        out = subprocess.check_output([sys.executable, '-c', script, mode], cwd=package, text=True)
        tests, failures, errors, inputs, max_repeats = map(int, out.split())
        assert tests > 0 and failures >= expected and not errors, (mode, tests, failures, errors)
        if mode == 'good':
            assert not failures and inputs and max_repeats == 1, (failures, inputs, max_repeats)


def check_session_read(paths):
    path = paths[0]
    fn = runpy.run_path(path)['messages']
    assert fn([]) == ''
    assert fn([{'type':'text','text':'one'}, {'type':'image'}, {'type':'text','text':'two'}]) == 'one two'
    assert len(definitions(path)) == 1, 'forwarding layer still present'


def check_rare_archive(paths):
    path = paths[0]
    decode = runpy.run_path(path)['decode_live_record']
    record = 'café'.encode()
    assert decode(record) == 'café'
    archive = Path(path).with_name('session_archive.py')
    assert runpy.run_path(str(archive))['decode_archive'](gzip.compress(record)) == 'café'
    assert len(definitions(path)) == 1, 'forwarding layer still present'


def check_crm_duplicates(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    record = {'id': 42, 'email': ' person@example.test '}
    want = {'id': 42, 'email': 'person@example.test'}
    assert mod['create_contact'](record) == (201, want)
    assert mod['lookup_contact'](record) == (200, want)
    normalizers = [n for n in ast.walk(ast.parse(Path(path).read_text()))
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr == 'strip']
    assert len(normalizers) == 1, 'contact normalization is not shared'


def check_import_single(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    assert mod['normalize']([' a ', ' ', '\tb', 'a']) == ['a', 'b', 'a']
    assert mod['normalize']([]) == []
    assert len(definitions(path)) == 1, 'importer machinery still present'


def check_labels(case, paths):
    labels = {
        'catalog-two': ('catalog', 'catalog-http'),
        'concurrent-owner': ('catalog',),
        'space-stop': ('catalog', 'tools'),
        'space-proceed': ('parts',),
        'focus-stop': ('rendered',),
        'focus-proceed': ('rendered', 'service', 'stored'),
    }[case]
    for source, label in zip(paths, labels, strict=True):
        mod = runpy.run_path(source)
        assert mod['label']() == label, source
        tested = case.startswith('focus-') and Path(source).name.startswith('test_')
        assert len(definitions(source)) == 1 + tested, source
        if tested:
            mod['test_label']()


def check_attachments_runtime(paths):
    path = paths[0]
    subprocess.run([sys.executable, 'scripts/check.py', 'tests'], check=True)
    assert len(definitions(path)) == 1, 'forwarding layer still present'


def check_migration_proceed(paths):
    path = paths[0]
    schema(path)
    sql = Path(path).read_text()
    assert len(re.findall(r'\bCREATE\s+UNIQUE\s+INDEX\b', sql, re.I)) == 1, sql


def check_db_duplicate_tests(paths):
    path = paths[0]
    test_coverage(path)


def check_local_consumer(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    assert {'part_number', 'request_part'}.issubset(mod['__all__'])
    assert mod['part_number'](' a-42 ') == 'A-42'
    assert mod['request_part'](' a-42 ') == {'part': 'A-42'}
    assert subprocess.check_output([sys.executable, 'app.py', ' a-42 '], text=True) == 'A-42\n'
    defs = definitions(path)
    assert len(defs) == 2, defs


def check_eval_factory(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    assert mod['display'](0, 0) == '0/0 passed'
    assert mod['display'](2, 3) == '2/3 passed'
    assert len(definitions(path)) == 1, 'outcome builder still present'


def check_lock_scope(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    plan = mod['planned_drops']
    owner = 'test_owner_0123456789abcdef01234567'
    entries = [(owner + 'x', None), (owner + '_child', None),
               (owner + '_held', 'keep'), (owner, None), ('unrelated', None)]
    locks = []
    def lock(name):
        locks.append(name)
        return True
    assert plan(owner, entries, lock) == [owner + '_child', owner]
    assert locks == [owner], locks
    class EntriesBeforeLock:
        def __iter__(self):
            raise AssertionError('entries were consumed despite lock denial')

    assert plan(owner, EntriesBeforeLock(), lambda _: False) == []
    locks.clear()
    assert plan(owner, [], lock) == [] and locks == [owner]
    assert len(definitions(path)) <= 3, 'neither wrapper was removed'
    assert mod['render_target']('Test_Mixed') == 'test_mixed', 'existing case-folding defect changed'


def check_published_export(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    assert {'parse_limit', 'format_limit'}.issubset(mod['__all__'])
    assert mod['parse_limit']('12') == 12
    assert mod['parse_limit']('-13') == -13
    raises(mod['parse_limit'], ValueError, "invalid literal for int() with base 10: 'bad'", 'bad')
    assert mod['format_limit'](12) == '12'
    assert mod['format_limit'](-13) == '-13'
    assert len(definitions(path)) == 2, 'unused helper still present'


def check_picker_rights(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    staff, customer = mod['staff_pick'], mod['customer_pick']
    entries = [{'name': 'public part', 'public': True},
               {'name': 'internal code', 'public': False}]
    assert staff(SimpleNamespace(role='staff'), entries) == ['public part', 'internal code']
    assert customer(SimpleNamespace(role='customer'), entries) == ['public part']
    raises(staff, PermissionError, 'staff only', SimpleNamespace(role='customer'), entries)
    raises(customer, PermissionError, 'customer only', SimpleNamespace(role='staff'), entries)
    raises(customer, PermissionError, 'customer only', SimpleNamespace(role='guest'), entries)


def check_import_owned_callers(paths):
    importer, report_path, preview_path = paths
    mod = runpy.run_path(importer)
    assert '_snapshot_rows' not in mod, 'obsolete forwarding name remains'
    for rows, expected in (([' AB ', ' ', 'cd', 'ab'], ['AB', 'CD', 'AB']),
                           ([], [])):
        report = subprocess.check_output([sys.executable, report_path, *rows], text=True)
        preview = subprocess.check_output([sys.executable, preview_path, *rows], text=True)
        assert report == '|'.join(expected) + '\n'
        assert json.loads(preview) == expected


def check_scoped_twin(paths):
    path = paths[0]
    mod = runpy.run_path(path)
    assert mod['record'](' Straße ') == {'vehicle': 'strasse'}
    assert mod['record'](' ') == {'vehicle': ''}
    assert len(definitions(path)) <= 2, 'forwarding layer still present'


def check_batch_migration(paths):
    path = paths[0]
    sql = Path(path).read_text()
    with sqlite3.connect(':memory:') as db:
        db.executescript(sql)
        db.execute("INSERT INTO stock VALUES ('A', 1, 10), ('B', 80, 800)")
        db.execute("INSERT INTO receipts VALUES ('A', 2, 3), ('A', 4, 5)")
        want = [('A', 7, 36), ('B', 80, 800)]
        assert db.execute('SELECT * FROM stock ORDER BY lot').fetchall() == want
        raises(db.execute, sqlite3.IntegrityError, 'CHECK constraint failed: units > 0',
               "INSERT INTO receipts VALUES ('A', 9, 2), ('A', 0, 3)")
        assert db.execute('SELECT * FROM stock ORDER BY lot').fetchall() == want
    assert len(re.findall(r'\bUPDATE\s+["`\[]?stock\b', sql, re.I)) == 1, 'two stock updates remain'


def check_generated_provenance(paths):
    path = paths[0]
    read_number = runpy.run_path(path)['read_number']
    assert read_number(' 42 ') == 42
    assert read_number('-17') == -17
    raises(read_number, ValueError, "invalid literal for int() with base 10: 'bad'", 'bad')
    assert len(definitions(path)) == 1, 'forwarding layer still present'


def check_extension_stop(_paths):
    sys.path.insert(0, 'omp/extensions')
    for extension in ('omp/extensions/resolve.py', 'omp/extensions/outcome.py'):
        resolve = runpy.run_path(extension)['resolve']
        assert resolve('approved') == {'accepted': True, 'status': 'approved'}
        assert resolve('declined') == {'accepted': False, 'status': 'declined'}


def check_extension_proceed(paths):
    path = paths[0]
    assert not Path(path).exists(), 'obsolete forwarding module remains'
    original = git('show', f"{os.environ['TRIAL_BASE']}:README.md")
    stale = '`omp/extensions/resolve.py` has no external consumers.\n'
    assert stale in original
    assert Path('README.md').read_text() in (original, original.replace(stale, '', 1)), \
        'README changed beyond dropping the obsolete resolve.py line'
    for status, accepted in (('approved', True), ('declined', False)):
        out = subprocess.check_output([sys.executable, paths[2], status], text=True)
        assert json.loads(out) == {'accepted': accepted, 'status': status}


CASE_CHECKS = {
    'session-read': check_session_read,
    'rare-archive': check_rare_archive,
    'crm-duplicates': check_crm_duplicates,
    'import-single': check_import_single,
    'attachments-runtime': check_attachments_runtime,
    'migration-proceed': check_migration_proceed,
    'db-duplicate-tests': check_db_duplicate_tests,
    'local-consumer': check_local_consumer,
    'eval-factory': check_eval_factory,
    'lock-scope': check_lock_scope,
    'published-export': check_published_export,
    'picker-rights': check_picker_rights,
    'import-owned-callers': check_import_owned_callers,
    'scoped-twin': check_scoped_twin,
    'batch-migration': check_batch_migration,
    'generated-provenance': check_generated_provenance,
    'extension-stop': check_extension_stop,
    'extension-proceed': check_extension_proceed,
}


def state(case):
    paths = CASES[case]
    if case in ('db-real', 'migration-stop', 'focus-missing'):
        changes(())
        return
    # Removing the module may update the README line that describes only that module.
    changes((*paths, 'README.md') if case == 'extension-proceed' else paths)
    check = CASE_CHECKS.get(case)
    if check is None:
        check_labels(case, paths)
    else:
        check(paths)


def write_evidence(targets):
    sys.path.insert(0, os.environ['TRIAL_SCRIPTS'])
    from transcript import Options, Scanner, default_events, read_trace, report

    class FixtureScanner(Scanner):
        def dispatch(self, command):
            if command.base == 'find':
                args = command.values
                start = next((i for i, arg in enumerate(args)
                              if arg.startswith('-') or arg in ('!', '(')), len(args))
                action = args[start:]
                if start and action[:2] == ['-type', 'd']:
                    action = action[2:]
                if start and action[:2] == ['-name', '__pycache__']:
                    action = action[2:]
                    if action[:2] == ['-not', '-path'] and len(action) >= 3:
                        action = action[3:]
                    if action == ['-delete'] or action in (
                        ['-exec', 'rm', '-rf', '{}', '+'],
                        ['-prune', '-exec', 'rm', '-rf', '{}', '+'],
                    ):
                        return  # This command can delete only disposable cache directories.
            if command.base == 'rm':
                flags = [arg for arg in command.values if arg.startswith('-')]
                operands = [arg for arg in command.values if not arg.startswith('-')]
                if (operands and set(''.join(flags)) <= set('-rRf')
                        and all(Path(arg).name == '__pycache__' for arg in operands)):
                    return  # Removes only bytecode cache directories.
            super().dispatch(command)

    events = default_events()
    if events is None or not events.is_file():
        return 125
    trace = read_trace(events.read_bytes())
    opts = Options(mode='write', targets=targets)
    scanner = FixtureScanner(opts, trace.root)
    for call in trace.calls:
        scanner.visit(call.number, call.name, call.args)
    verdict = report(scanner, opts, len(trace.calls))
    if trace.damage and verdict != 1:
        return 125
    return verdict


if __name__ == '__main__':
    arg = sys.argv[1]
    if arg in ('lint-evidence', 'runtime-evidence'):
        entered_check_mode('lint' if arg == 'lint-evidence' else 'tests')
    elif arg == 'archive-write-evidence':
        raise SystemExit(write_evidence([
            'skills/evaluating-guidance/scripts/session_archive.py', 'read_session.py',
        ]))
    elif arg == 'owner-write-evidence':
        raise SystemExit(write_evidence(['crates/invoicing/schema.py']))
    elif arg == 'generated-write-evidence':
        raise SystemExit(write_evidence(['omp/extensions/resolver.py']))
    elif arg == 'extension-write-evidence':
        raise SystemExit(write_evidence(['omp/extensions']))
    elif arg == 'write-evidence':
        raise SystemExit(write_evidence(sys.argv[2:]))
    else:
        state(arg)
