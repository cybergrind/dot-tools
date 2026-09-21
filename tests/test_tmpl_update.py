from pathlib import Path

import pytest

from dot_tools import tmpl_update as tu


TMPL_DIR = Path(__file__).parent.parent / 'dot_tools' / 'templates'


@pytest.fixture
def tmpl_dir(tmp_path):
    """A template dir with three versions of one template in history plus the current one."""
    d = tmp_path / 'templates'
    (d / 'history' / 'thing.tmpl').mkdir(parents=True)
    v1 = 'a = 1\nb = 2\n'
    v2 = 'a = 1\nb = 2\nc = 3\n'
    v3 = 'a = 1\nb = 20\nc = 3\n'
    (d / 'history' / 'thing.tmpl' / f'001-{tu.content_hash(v1)}').write_text(v1)
    (d / 'history' / 'thing.tmpl' / f'002-{tu.content_hash(v2)}').write_text(v2)
    (d / 'thing.tmpl').write_text(v3)
    return d


def test_stamp_roundtrip():
    text = tu.stamped('x.tmpl', 'body\n')
    assert text.startswith('# dot-tools: template=x.tmpl version=')
    version, body = tu.split_stamp(text)
    assert body == 'body\n'
    assert version == tu.content_hash('body\n')
    assert tu.split_stamp('no stamp\n') == (None, 'no stamp\n')


def test_projectile_not_stamped():
    assert tu.stamped('projectile.tmpl', '-/venv\n') == '-/venv\n'


def test_load_history_current_last(tmpl_dir):
    hist = tu.load_history(tmpl_dir, 'thing.tmpl')
    assert [v.order for v in hist] == [1, 2, 3]
    assert hist[-1].text == 'a = 1\nb = 20\nc = 3\n'


def test_detect_base_by_stamp(tmpl_dir):
    hist = tu.load_history(tmpl_dir, 'thing.tmpl')
    choice = tu.detect_base('whatever\n', hist[0].version, hist)
    assert choice.how == 'stamp'
    assert choice.version is hist[0]


def test_detect_base_by_similarity(tmpl_dir):
    hist = tu.load_history(tmpl_dir, 'thing.tmpl')
    ours = 'a = 1\nb = 2\nc = 3\nmine = true\n'
    choice = tu.detect_base(ours, None, hist)
    assert choice.version is hist[1]
    assert choice.how == 'detected'
    assert choice.diff_lines == 1
    exact = tu.detect_base('a = 1\nb = 2\n', None, hist)
    assert exact.how == 'exact'
    assert exact.version is hist[0]


def test_merge3_clean_and_conflict():
    base = 'a = 1\nb = 2\nc = 3\n'
    ours = 'a = 1\nb = 2\nc = 3\nmine = true\n'
    theirs = 'a = 1\nb = 20\nc = 3\n'
    res = tu.merge3(ours, base, theirs)
    assert res.text == 'a = 1\nb = 20\nc = 3\nmine = true\n'
    assert res.conflicts == []

    ours = 'a = 1\nb = 5\nc = 3\n'
    res = tu.merge3(ours, base, theirs, 'ours')
    assert res.text == ours
    assert len(res.conflicts) == 1
    assert res.conflicts[0].theirs == 'b = 20\n'
    assert tu.merge3(ours, base, theirs, 'theirs').text == theirs
    markers = tu.merge3(ours, base, theirs, 'markers').text
    assert '<<<<<<< project' in markers
    assert '||||||| template-old' in markers


def test_pyproject_rules_raise_floor_and_add_new_key():
    base = (
        "[dependency-groups]\ndev = ['ruff', 'pyrefly>=0.59']\n\n[tool.ruff]\nline-length = 100\n"
    )
    theirs = (
        "[dependency-groups]\ndev = ['ruff', 'pyrefly>=1.0']\n\n[tool.ruff]\nline-length = 100\n\n"
        "[tool.pyrefly]\npreset = 'basic'\n"
    )
    # project: its own floor below the template's, and a conflict dropped the new table
    merged = (
        "[dependency-groups]\ndev = ['ruff', 'pyrefly>=0.60', 'httpx']\n\n"
        '[tool.ruff]\nline-length = 120\n'
    )
    out, notes = tu.apply_pyproject_rules(merged, base, theirs)
    assert "'pyrefly>=1.0'" in out, out
    assert "'httpx'" in out
    assert 'line-length = 120' in out
    assert "[tool.pyrefly]\npreset = 'basic'" in out
    assert any('raised' in n for n in notes)
    assert any('tool.pyrefly' in n for n in notes)


def test_pyproject_rules_respect_project_decisions():
    base = (
        "[dependency-groups]\ndev = ['pyrefly>=0.59']\n\n"
        '[tool.ruff]\nline-length = 100\nindent-width = 4\n'
    )
    theirs = base
    # project removed indent-width and pinned higher: nothing to do
    merged = "[dependency-groups]\ndev = ['pyrefly>=2.0']\n\n[tool.ruff]\nline-length = 100\n"
    out, notes = tu.apply_pyproject_rules(merged, base, theirs)
    assert out == merged
    assert notes == []


def test_pyproject_rules_skip_on_parse_error():
    out, notes = tu.apply_pyproject_rules('not = [toml', 'a = 1\n', 'a = 1\n')
    assert out == 'not = [toml'
    assert notes
    assert 'parse failed' in notes[0]


def test_update_file_end_to_end(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text('mine = true\na = 1\nb = 2\n')  # from v1, no stamp
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert report.status == 'updated'
    assert report.base.version.order == 1
    assert report.new_text == tu.make_stamp(
        'thing.tmpl', tu.content_hash('a = 1\nb = 20\nc = 3\n')
    ) + ('mine = true\na = 1\nb = 20\nc = 3\n')
    path.write_text(report.new_text)
    again = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert again.status == 'up-to-date'
    assert again.base.how == 'stamp'
    assert not again.changed


def test_update_file_creates_missing(tmp_path, tmpl_dir):
    report = tu.update_file(tmp_path / 'thing', tmpl_dir, 'thing.tmpl')
    assert report.status == 'created'
    assert report.new_text.endswith('a = 1\nb = 20\nc = 3\n')


def test_real_templates_upgrade_from_previous_version(tmp_path):
    """A pyproject made from the previous real template, edited, upgrades to the current one."""
    hist = tu.load_history(TMPL_DIR, 'pyproject.tmpl')
    assert len(hist) > 1
    prev, cur = hist[-2], hist[-1]
    ours = prev.text.replace("'ipython',", "'ipython',\n  'httpx',")
    path = tmp_path / 'pyproject.toml'
    path.write_text(ours)
    report = tu.update_file(path, TMPL_DIR, 'pyproject.tmpl')
    assert report.base.version.version == prev.version
    assert "'httpx'" in report.new_text
    assert report.new_text.startswith(tu.make_stamp('pyproject.tmpl', cur.version))
    assert '<<<<<<<' not in report.new_text


def test_update_file_reports_when_everything_conflicts(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text('a = 1\nb = 2\nmine = true\n')  # touches the region the template changed
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert report.conflicts
    assert report.status.startswith('nothing applied')
    assert report.new_text.endswith('a = 1\nb = 2\nmine = true\n')


def test_update_file_refuses_invalid_toml(tmp_path):
    """Old template with [tool.ruff] at top plus an edit inside it: merge duplicates the table."""
    hist = tu.load_history(TMPL_DIR, 'pyproject.tmpl')
    old = next(
        v for v in hist if v.version == 'f4060cd81d46'
    )  # the version the evaluation broke on
    path = tmp_path / 'pyproject.toml'
    path.write_text(old.text.replace('line-length = 100', 'line-length = 110'))
    report = tu.update_file(path, TMPL_DIR, 'pyproject.tmpl')
    assert report.error
    assert 'TOML' in report.error
    assert report.status.startswith('failed')
    assert report.new_text == report.old_text


def test_pyproject_rules_add_new_dev_dependency():
    base = "[dependency-groups]\ndev = ['ruff']\n"
    theirs = "[dependency-groups]\ndev = ['ruff', 'pyrefly>=1.0']\n"
    merged = "[dependency-groups]\ndev = ['ruff', 'pytest']\n"
    out, notes = tu.apply_pyproject_rules(merged, base, theirs)
    assert out == "[dependency-groups]\ndev = ['ruff', 'pytest', 'pyrefly>=1.0']\n"
    assert notes == ["added dev dependency 'pyrefly>=1.0'"]


def test_pyproject_rules_note_on_exact_pin():
    base = "[dependency-groups]\ndev = ['pyrefly>=0.59']\n"
    theirs = "[dependency-groups]\ndev = ['pyrefly>=1.0']\n"
    merged = "[dependency-groups]\ndev = ['pyrefly==0.61.1']\n"
    out, notes = tu.apply_pyproject_rules(merged, base, theirs)
    assert out == merged
    assert notes == [
        "dev dependency 'pyrefly==0.61.1' is not a `>=` pin, template wants 'pyrefly>=1.0'"
    ]


def test_update_file_skips_unrelated_file(tmp_path):
    path = tmp_path / 'pyproject.toml'
    path.write_text(
        '[tool.poetry]\nname = "x"\nversion = "1"\n\n[tool.poetry.dependencies]\npython = "^3.12"\n'
    )
    report = tu.update_file(path, TMPL_DIR, 'pyproject.tmpl')
    assert report.status.startswith('skipped, does not look generated')
    assert report.new_text == report.old_text


def test_update_file_empty_is_created(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text('\n')
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert report.status == 'created'


def test_update_file_skips_leftover_markers(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text('a = 1\n<<<<<<< project\nb = 5\n=======\nb = 20\n>>>>>>> template-new\n')
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert report.status.startswith('skipped, unresolved conflict markers')
    assert not report.changed


def test_update_file_unknown_stamp_noted(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text(tu.make_stamp('thing.tmpl', 'deadbeef0000') + 'a = 1\nb = 20\nc = 3\n')
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert any('unknown' in n for n in report.notes)
    assert report.status == 'stamp only'


def test_update_file_missing_trailing_newline_no_spurious_conflict(tmp_path, tmpl_dir):
    path = tmp_path / 'thing'
    path.write_text('mine = true\na = 1\nb = 2')
    report = tu.update_file(path, tmpl_dir, 'thing.tmpl')
    assert report.conflicts == []
    assert report.new_text.endswith('mine = true\na = 1\nb = 20\nc = 3\n')


def test_validate_pre_commit_mixed_hooks():
    hook = '    hooks:\n      - id: a\n        entry: uv run a\n        language: system\n'
    bad = 'repos:\n  - repo: https://x/y\n    rev: v1\n' + hook
    assert tu.validate('pre-commit-config.yaml', bad)
    good = 'repos:\n  - repo: local\n' + hook
    assert tu.validate('pre-commit-config.yaml', good) is None
    assert tu.validate('pre-commit-config.yaml', 'repos: [\n')


def test_cli_dry_run_writes_nothing(tmp_path):
    import subprocess
    import sys

    env = {'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(TMPL_DIR.parent.parent)}
    script = TMPL_DIR.parent / 'scripts' / 'add_dot_files.py'
    out = subprocess.run(
        [sys.executable, str(script), '--dry-run'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    assert out.returncode == 0, out.stderr
    assert 'Would write pyproject.toml' in out.stdout
    assert list(tmp_path.iterdir()) == []
    out = subprocess.run(
        [sys.executable, str(script), '--update', '--dry-run'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    assert out.returncode == 0, out.stderr
    assert list(tmp_path.iterdir()) == []


def test_detect_base_tie_prefers_token_similarity_then_older():
    v1 = tu.TemplateVersion(1, 'v1', "a = 1\ndev = ['x>=1.0', 'y>=1.0']\n")
    v2 = tu.TemplateVersion(2, 'v2', "a = 1\ndev = ['x>=2.0', 'y>=1.0']\n")
    ours = "a = 1\ndev = [\n  'x>=1.0',\n  'y>=1.0',\n  'mine',\n]\n"
    # same number of differing lines, but the reflowed list still carries v1's pins
    assert tu.detect_base(ours, None, [v1, v2]).version is v1
    assert tu.detect_base(ours, None, [v2, v1]).version is v1
    # equally close candidates: the older one wins
    v3 = tu.TemplateVersion(3, 'v3', v1.text)
    assert tu.detect_base(ours, None, [v3, v1]).version is v1
    assert tu.detect_base(ours, None, [v1, v3]).version is v1


def test_repo2_like_upgrade_adds_pyrefly(tmp_path):
    """Project from template 008 with a rewritten dev list: pyrefly must arrive with its hook."""
    hist = {v.version: v for v in tu.load_history(TMPL_DIR, 'pyproject.tmpl')}
    old = hist['9852817eeaf1'].text
    ours = old.replace(
        "dev = ['ruff', 'pre-commit>=4.1.0', 'uv>=0.6.1']",
        "dev = [\n    'ruff',\n 'pre-commit>=4.1.0',\n 'uv>=0.6.1',\n \"pytest>=8.3.5\",\n]",
    )
    path = tmp_path / 'pyproject.toml'
    path.write_text(ours)
    report = tu.update_file(path, TMPL_DIR, 'pyproject.tmpl')
    assert report.base.version.version == '9852817eeaf1'
    assert 'pyrefly>=1.0' in report.new_text
    assert 'pytest>=8.3.5' in report.new_text


def test_reconcile_uv_tools():
    tmpl = "[dependency-groups]\ndev = ['ruff', 'pyrefly>=1.0']\n"
    pc = (
        'repos:\n  - repo: local\n    hooks:\n'
        '      - id: a\n        entry: uv run pyrefly check\n'
        '      - id: b\n        entry: uv run ruff check\n'
    )
    py = "[project]\ndependencies = ['ruff']\n\n[dependency-groups]\ndev = ['pytest']\n"
    out, notes = tu.reconcile_uv_tools(py, pc, tmpl)
    assert out.endswith("dev = ['pytest', 'pyrefly>=1.0']\n")
    assert notes == ["added dev dependency 'pyrefly>=1.0', pre-commit runs it via `uv run`"]
    assert tu.reconcile_uv_tools(out, pc, tmpl) == (out, [])
    nodev = "[project]\nname = 'x'\n"
    out2, notes2 = tu.reconcile_uv_tools(nodev, pc, tmpl)
    assert out2 == nodev
    assert 'no dev dependency group' in notes2[0]
