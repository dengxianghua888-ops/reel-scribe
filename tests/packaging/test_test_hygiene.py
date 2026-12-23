"""Engineering review 1.4: tests close what they open.

`with sqlite3.connect(...) as db:` only commits or rolls back; the connection
stays open until garbage collection. Python 3.13 reports that as a
ResourceWarning, but CI runs 3.12, so the rule is checked in the source.
"""

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
CALL = re.compile(r'\bconnect\(')
# Accepted: wrapped in closing(...), bound to a name (closed in a finally), returned
# by a wrapper, a definition, or a call expected to raise (marked `# raises`).
# Anything else (a bare `with connect(...)`, or a connection passed straight into
# another call) is left to the garbage collector.
ACCEPTED = re.compile(
    r"closing\([\w.]*\bconnect\(|^\s*\w+\s*=\s*(?:__import__\('sqlite3'\)\.|[\w.]*)connect\("
    r"|^\s*return\b|^\s*def\s|#\s*raises\s*$"
)


def offenders(text):
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if not line.lstrip().startswith('#') and CALL.search(line) and not ACCEPTED.search(line)
    ]


def test_the_rule_tells_the_forms_apart():
    assert offenders("    with sqlite3.connect(path) as db:\n") == [1]
    assert offenders("with work_ops.connect(store) as db, db:\n") == [1]
    assert offenders("    first = load(work_ops.connect(store), 1)\n") == [1]
    assert offenders("    with closing(sqlite3.connect(path)) as db, db:\n") == []
    assert offenders("    db = sqlite3.connect(path)\n") == []
    assert offenders("    db = __import__('sqlite3').connect(path)\n") == []
    assert offenders("        return connect(*args, **kwargs)\n") == []
    assert offenders("        work_ops.connect(store)  # raises\n") == []


def test_tests_close_their_sqlite_connections():
    found = []
    for path in sorted((ROOT / 'tests').rglob('*.py')):
        if path.resolve() == Path(__file__).resolve():
            continue
        for number in offenders(path.read_text(encoding='utf-8')):
            found.append(f'{path.relative_to(ROOT)}:{number}')
    assert not found, (
        'bind the connection and close it, or use `with closing(connect(...)) as db, db:` at ' + ', '.join(found)
    )


def test_no_script_shadows_a_standard_library_module():
    """A script's own folder comes first on sys.path, so a file named like a standard-library module that the
    interpreter does not build in (select on pyenv builds, for one) is imported in its place: subprocess imports
    selectors, which imports select, and the script fails before it parses its arguments."""
    skip = {'node_modules', '.git', '.venv'}
    found = sorted(
        str(p.relative_to(ROOT))
        for p in ROOT.rglob('*.py')
        if p.stem in sys.stdlib_module_names and not skip & set(p.relative_to(ROOT).parts)
    )
    assert found == [], found
