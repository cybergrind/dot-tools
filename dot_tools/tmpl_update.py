"""
Three-way update of project files that were generated from dot-tools templates.

A generated file carries a stamp on its first line naming the template and the content hash
of the template version it came from. Old template versions ship with the package under
``templates/history/<template>/<order>-<hash>``, so the base of a three-way merge is always
available. Files created before stamps existed get their base detected by similarity.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


HISTORY_DIR_NAME = 'history'
# projectile treats any line without a known prefix as an ignore pattern, so no comment there
NO_STAMP = {'projectile.tmpl'}
STAMP_RE = re.compile(r'^# dot-tools: template=(?P<name>\S+) version=(?P<version>[0-9a-f]{12})\n?')
CONFLICT_RE = re.compile(
    r'<<<<<<< project\n(?P<ours>.*?)'
    r'\|\|\|\|\|\|\| template-old\n(?P<base>.*?)'
    r'=======\n(?P<theirs>.*?)'
    r'>>>>>>> template-new\n',
    re.DOTALL,
)
REQ_RE = re.compile(
    r'^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*'
    r'(?:(?P<op>>=|==|~=|!=|<=|<|>)\s*(?P<ver>[0-9][0-9.]*)[^\s]*)?\s*$'
)
RESOLVE_MODES = ('ours', 'theirs', 'markers')
MARKER = '<<<<<<< project'
# above this share of differing lines the closest template version is not a plausible base
MAX_UNRELATED_RATIO = 0.5


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def make_stamp(name: str, version: str) -> str:
    return f'# dot-tools: template={name} version={version}\n'


def split_stamp(text: str) -> tuple[str | None, str]:
    m = STAMP_RE.match(text)
    if not m:
        return None, text
    return m.group('version'), text[m.end() :]


def stamped(name: str, text: str) -> str:
    if name in NO_STAMP:
        return text
    return make_stamp(name, content_hash(text)) + text


@dataclass
class TemplateVersion:
    order: int
    version: str
    text: str


def load_history(tmpl_dir: Path, name: str) -> list[TemplateVersion]:
    """All known versions of a template, oldest first. The current template is always last."""
    versions = []
    hist = tmpl_dir / HISTORY_DIR_NAME / name
    if hist.is_dir():
        for p in sorted(hist.iterdir()):
            order, _, version = p.name.partition('-')
            versions.append(TemplateVersion(int(order), version, p.read_text()))
    current = (tmpl_dir / name).read_text()
    cur_hash = content_hash(current)
    versions = [v for v in versions if v.version != cur_hash]
    versions.append(TemplateVersion(len(versions) + 1, cur_hash, current))
    return versions


@dataclass
class BaseChoice:
    version: TemplateVersion
    how: str  # stamp | exact | detected
    diff_lines: int


def _diff_lines(a: str, b: str) -> int:
    diff = difflib.unified_diff(a.splitlines(), b.splitlines(), n=0, lineterm='')
    return sum(1 for line in diff if line[:1] in '+-' and not line.startswith(('+++', '---')))


TOKEN_RE = re.compile(r'\w+|[^\w\s]')


def _diff_tokens(a: str, b: str) -> int:
    """Differing tokens, whitespace-insensitive: a reflowed line still resembles its origin."""
    ta, tb = TOKEN_RE.findall(a), TOKEN_RE.findall(b)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != 'equal')


def detect_base(ours: str, stamp: str | None, history: list[TemplateVersion]) -> BaseChoice:
    if stamp:
        for v in history:
            if v.version == stamp:
                return BaseChoice(v, 'stamp', _diff_lines(v.text, ours))
    # Rank by differing lines, then by differing tokens (a rewritten line still resembles the
    # version it came from). Remaining ties go to the OLDER version: a base that is too new
    # silently drops template additions, one that is too old only produces visible conflicts.
    ranked = []
    for v in history:
        d = _diff_lines(v.text, ours)
        ranked.append((d, _diff_tokens(v.text, ours), v.order, v))
    d, _, _, v = min(ranked, key=lambda r: r[:3])
    return BaseChoice(v, 'exact' if d == 0 else 'detected', d)


@dataclass
class Conflict:
    ours: str
    base: str
    theirs: str


@dataclass
class MergeResult:
    text: str
    conflicts: list[Conflict] = field(default_factory=list)


def merge3(ours: str, base: str, theirs: str, resolve: str = 'ours') -> MergeResult:
    """
    Three-way merge via `git merge-file`. Conflicts are resolved to the project side by default;
    every conflict is reported so nothing disappears silently.
    """
    if resolve not in RESOLVE_MODES:
        raise ValueError(f'resolve must be one of {RESOLVE_MODES}, got {resolve!r}')
    if shutil.which('git') is None:
        raise RuntimeError('git is required for the three-way merge')
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for fname, text in (('project', ours), ('template-old', base), ('template-new', theirs)):
            p = Path(td, fname)
            p.write_text(text)
            paths.append(str(p))
        labels = ['-L', 'project', '-L', 'template-old', '-L', 'template-new']
        proc = subprocess.run(
            ['git', 'merge-file', '-p', '--diff3', *labels, *paths],
            capture_output=True,
            text=True,
            check=False,
        )
    if proc.returncode >= 128:
        raise RuntimeError(f'git merge-file failed: {proc.stderr.strip()}')
    conflicts = []

    def _resolve(m: re.Match) -> str:
        c = Conflict(m.group('ours'), m.group('base'), m.group('theirs'))
        conflicts.append(c)
        if resolve == 'ours':
            return c.ours
        if resolve == 'theirs':
            return c.theirs
        return m.group(0)

    text = CONFLICT_RE.sub(_resolve, proc.stdout)
    return MergeResult(text, conflicts)


def _parse_req(raw: str) -> tuple[str | None, tuple[int, ...] | None, str]:
    """(normalised name, floor for `>=` pins else None, raw). Name is None if unparseable."""
    m = REQ_RE.match(raw)
    if not m:
        return None, None, raw
    floor = None
    if m.group('op') == '>=':
        floor = tuple(int(x) for x in m.group('ver').strip('.').split('.'))
    return m.group('name').lower().replace('_', '-'), floor, raw


def _dev_names(doc) -> set[str]:
    dev = doc.get('dependency-groups', {}).get('dev')
    if dev is None:
        return set()
    return {name for raw in dev for name in [_parse_req(str(raw))[0]] if name}


def _dev_floors(doc) -> dict[str, tuple[tuple[int, ...], str]]:
    dev = doc.get('dependency-groups', {}).get('dev')
    if dev is None:
        return {}
    out = {}
    for raw in dev:
        name, floor, raw = _parse_req(str(raw))
        if name and floor:
            out[name] = (floor, raw)
    return out


def _add_new_keys(doc, base, tmpl, path: str, notes: list[str]) -> None:
    """Keys that are new in the template (absent in base) and absent in the project get added."""
    import tomlkit

    for key in tmpl:
        if key in doc:
            tval, dval = tmpl[key], doc[key]
            bval = base.get(key) if hasattr(base, 'get') else None
            if hasattr(tval, 'keys') and hasattr(dval, 'keys'):
                _add_new_keys(
                    dval, bval if hasattr(bval, 'keys') else {}, tval, f'{path}{key}.', notes
                )
            continue
        if hasattr(base, 'get') and key in base:
            continue  # existed in the old template and the project dropped it: their call
        doc[key] = tomlkit.item(tmpl[key].unwrap()) if not hasattr(tmpl[key], 'keys') else tmpl[key]
        notes.append(f'added new key {path}{key}')


def apply_pyproject_rules(merged: str, base: str, theirs: str) -> tuple[str, list[str]]:
    """
    Line merge drops exactly the changes that collide with project edits. Two structural rules
    recover the common ones without overriding project decisions:
    - raise a dev dependency floor when the template raised it above the project's floor
    - add keys that are new in the template and missing in the project
    """
    import tomlkit

    notes: list[str] = []
    try:
        doc = tomlkit.parse(merged)
        base_doc = tomlkit.parse(base)
        tmpl_doc = tomlkit.parse(theirs)
    except Exception as e:
        return merged, [f'skipped structural rules, toml parse failed: {e}']

    dev = doc.get('dependency-groups', {}).get('dev')
    tmpl_dev = tmpl_doc.get('dependency-groups', {}).get('dev')
    if dev is not None and tmpl_dev is not None:
        base_floors = _dev_floors(base_doc)
        tmpl_floors = _dev_floors(tmpl_doc)
        literal = True
        for i, raw in enumerate(list(dev)):
            if hasattr(dev[i], 'as_string'):
                literal = dev[i].as_string().startswith("'")
            name, floor, raw = _parse_req(str(raw))
            if not name or name not in tmpl_floors:
                continue
            t_floor, t_raw = tmpl_floors[name]
            b_floor = base_floors.get(name, (None, ''))[0]
            if floor is None:
                if t_floor != b_floor:
                    notes.append(
                        f'dev dependency {raw!r} is not a `>=` pin, template wants {t_raw!r}'
                    )
                continue
            if t_floor > floor and (b_floor is None or t_floor > b_floor):
                dev[i] = tomlkit.string(t_raw, literal=literal)
                notes.append(f'raised dev dependency floor {raw!r} -> {t_raw!r}')
        # dependencies the template introduced (absent in base) that the project lacks
        have = _dev_names(doc)
        base_names = _dev_names(base_doc)
        for raw in tmpl_dev:
            name = _parse_req(str(raw))[0]
            if name and name not in have and name not in base_names:
                dev.append(tomlkit.string(str(raw), literal=literal))
                notes.append(f'added dev dependency {str(raw)!r}')

    _add_new_keys(doc, base_doc, tmpl_doc, '', notes)
    return tomlkit.dumps(doc), notes


def _check_pre_commit(doc) -> str | None:
    """A line merge can move local-hook entries under a remote repo header. Catch that."""
    for repo in doc.get('repos') or []:
        if not isinstance(repo, dict):
            return 'repos entry is not a mapping'
        local = repo.get('repo') == 'local'
        for hook in repo.get('hooks') or []:
            if not isinstance(hook, dict):
                return 'hook entry is not a mapping'
            has_local_keys = 'entry' in hook and 'language' in hook
            if local and not has_local_keys:
                return f'local hook {hook.get("id")!r} lacks entry/language'
            if not local and has_local_keys:
                return f'hook {hook.get("id")!r} carries entry/language under {repo.get("repo")!r}'
    return None


def validate(name: str, text: str) -> str | None:
    """Return a reason the merged text is unusable, or None."""
    if name == 'pyproject.tmpl':
        import tomlkit

        try:
            tomlkit.parse(text)
        except Exception as e:
            return f'result is not valid TOML: {e}'
        return None
    if name in ('pre-commit-config.yaml', 'yamllint.tmpl'):
        import yaml

        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as e:
            return f'result is not valid YAML: {e}'
        if name == 'pre-commit-config.yaml' and isinstance(doc, dict):
            return _check_pre_commit(doc)
    return None


UV_RUN_RE = re.compile(r'^\s*entry:\s*uv run (?P<tool>[A-Za-z0-9._-]+)', re.MULTILINE)


def _dep_names(doc) -> set[str]:
    names = _dev_names(doc)
    for raw in doc.get('project', {}).get('dependencies', []) or []:
        name = _parse_req(str(raw))[0]
        if name:
            names.add(name)
    return names


def reconcile_uv_tools(
    pyproject: str, pre_commit: str, tmpl_pyproject: str
) -> tuple[str, list[str]]:
    """
    Every tool the pre-commit config runs through `uv run` must be installable by uv, whatever
    base the merge picked. Adds missing ones to the dev group with the template's pin.
    """
    import tomlkit

    tools = set(UV_RUN_RE.findall(pre_commit))
    if not tools:
        return pyproject, []
    try:
        doc = tomlkit.parse(pyproject)
        tmpl_doc = tomlkit.parse(tmpl_pyproject)
    except Exception:
        return pyproject, []
    missing = sorted(tools - _dep_names(doc))
    if not missing:
        return pyproject, []
    dev = doc.get('dependency-groups', {}).get('dev')
    notes = []
    if dev is None:
        tools_list = ', '.join(missing)
        notes.append(
            f'pre-commit runs {tools_list} via `uv run` but there is no dev dependency group'
        )
        return pyproject, notes
    tmpl_raw = {}
    for raw in tmpl_doc.get('dependency-groups', {}).get('dev', []) or []:
        name = _parse_req(str(raw))[0]
        if name:
            tmpl_raw[name] = str(raw)
    literal = True
    if len(dev) and hasattr(dev[0], 'as_string'):
        literal = dev[0].as_string().startswith("'")
    for tool in missing:
        raw = tmpl_raw.get(tool, tool)
        dev.append(tomlkit.string(raw, literal=literal))
        notes.append(f'added dev dependency {raw!r}, pre-commit runs it via `uv run`')
    return tomlkit.dumps(doc), notes


@dataclass
class UpdateReport:
    path: Path
    base: BaseChoice | None = None
    old_text: str = ''
    new_text: str = ''
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    status: str = (
        ''  # created | up-to-date | updated | stamp only | nothing applied | skipped | failed
    )
    error: str | None = None  # set when the result must not be written

    @property
    def changed(self) -> bool:
        return self.old_text != self.new_text

    def diff(self) -> str:
        return ''.join(
            difflib.unified_diff(
                self.old_text.splitlines(keepends=True),
                self.new_text.splitlines(keepends=True),
                fromfile=str(self.path),
                tofile=f'{self.path} (updated)',
            )
        )


def update_file(path: Path, tmpl_dir: Path, name: str, resolve: str = 'ours') -> UpdateReport:
    """Compute the updated content of `path` from template `name`. Writes nothing."""
    history = load_history(tmpl_dir, name)
    theirs = history[-1]
    report = UpdateReport(path)
    if not path.exists():
        report.new_text = stamped(name, theirs.text)
        report.status = 'created'
        return report

    report.old_text = path.read_text()
    if not report.old_text.strip():
        report.new_text = stamped(name, theirs.text)
        report.status = 'created'
        return report

    stamp, ours = split_stamp(report.old_text)
    report.new_text = report.old_text
    if MARKER in ours:
        report.status = (
            'skipped, unresolved conflict markers from a previous --conflicts markers run'
        )
        return report
    if not ours.endswith('\n'):
        ours += '\n'
    report.base = detect_base(ours, stamp, history)
    base = report.base.version
    if stamp and report.base.how != 'stamp':
        report.notes.append(
            f'stamp version {stamp} is unknown, base detected by similarity instead'
        )
    if report.base.how == 'detected':
        total = len(base.text.splitlines()) + len(ours.splitlines())
        ratio = report.base.diff_lines / max(total, 1)
        if ratio > MAX_UNRELATED_RATIO:
            report.status = (
                f'skipped, does not look generated from {name} '
                f'({ratio:.0%} of lines differ from the closest version)'
            )
            return report

    if base.version == theirs.version:
        merged = ours  # already on the current template, possibly with local edits on top
    else:
        res = merge3(ours, base.text, theirs.text, resolve)
        merged = res.text
        report.conflicts = res.conflicts
        if name == 'pyproject.tmpl':
            if resolve == 'markers':
                report.notes.append('structural pyproject rules skipped in markers mode')
            else:
                merged, notes = apply_pyproject_rules(merged, base.text, theirs.text)
                report.notes.extend(notes)
        if resolve != 'markers':
            report.error = validate(name, merged)

    if report.error:
        report.status = f'failed, {report.error}. Try --conflicts markers and resolve by hand'
        return report

    report.new_text = merged if name in NO_STAMP else make_stamp(name, theirs.version) + merged
    if report.new_text == report.old_text:
        report.status = 'up-to-date'
    elif merged != ours:
        report.status = 'updated'
        if resolve == 'markers' and report.conflicts:
            report.status = f'updated, {len(report.conflicts)} conflict(s) left as markers'
    elif report.conflicts:
        report.status = 'nothing applied, every template change conflicted'
    else:
        report.status = 'stamp only'
    return report


def format_report(report: UpdateReport, resolve: str) -> str:
    lines = []
    if report.status == 'created':
        lines.append(f'{report.path}: missing, writing from template')
        return '\n'.join(lines)
    b = report.base
    if b is None:
        lines.append(f'{report.path}: {report.status}')
    else:
        how = {
            'stamp': f'base from stamp ({b.version.version})',
            'exact': f'base exact match ({b.version.version})',
            'detected': f'base detected ({b.version.version}, {b.diff_lines} lines differ)',
        }[b.how]
        lines.append(f'{report.path}: {report.status}, {how}')
    for note in report.notes:
        lines.append(f'  note: {note}')
    kept = {
        'ours': 'kept project version',
        'theirs': 'took template version',
        'markers': 'left markers',
    }[resolve]
    for c in report.conflicts:
        lines.append(f'  conflict, {kept}:')
        lines.append(_indent('project : ', c.ours))
        lines.append(_indent('template: ', c.theirs))
    return '\n'.join(lines)


def _indent(label: str, text: str) -> str:
    body = text.rstrip('\n').splitlines() or ['<empty>']
    pad = ' ' * len(label)
    return '\n'.join(f'    {label if i == 0 else pad}{line}' for i, line in enumerate(body))


def dump_history(tmpl_dir: Path, names: list[str]) -> list[Path]:
    """
    Maintainer helper: materialise every committed version of each template (plus the working
    tree one) under templates/history so the package can ship them. Idempotent, append-only.
    """
    repo = tmpl_dir.parent.parent
    written = []
    for name in names:
        rel = (tmpl_dir / name).relative_to(repo)
        shas = subprocess.run(
            ['git', '-C', str(repo), 'log', '--reverse', '--format=%H', '--', str(rel)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        texts = []
        for sha in shas:
            proc = subprocess.run(
                ['git', '-C', str(repo), 'show', f'{sha}:{rel}'],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0:
                texts.append(proc.stdout)
        texts.append((tmpl_dir / name).read_text())
        hist = tmpl_dir / HISTORY_DIR_NAME / name
        hist.mkdir(parents=True, exist_ok=True)
        known = {p.name.partition('-')[2]: p for p in hist.iterdir()}
        order = len(known)
        for text in texts:
            h = content_hash(text)
            if h in known:
                continue
            order += 1
            p = hist / f'{order:03d}-{h}'
            p.write_text(text)
            known[h] = p
            written.append(p)
    return written
