#!/usr/bin/env python3
import argparse
import logging
import shutil
import subprocess
import sys
from pathlib import Path

from fan_tools.python import rel_path

from dot_tools.tmpl_update import (
    RESOLVE_MODES,
    dump_history,
    format_report,
    make_stamp,
    reconcile_uv_tools,
    split_stamp,
    stamped,
    update_file,
)


logging.basicConfig(level=logging.DEBUG, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
log = logging.getLogger('add_dot_files')


TMPL_DIR = rel_path('../templates/')

# fmt: off
TEMPLATES = {
    TMPL_DIR / 'editorconfig.tmpl': {
        'path': Path('.editorconfig'),
    },
    TMPL_DIR / 'pyproject.tmpl': {
        'path': Path('pyproject.toml'),
    },
    TMPL_DIR / 'projectile.tmpl': {
        'path': Path('.projectile'),
    },
    TMPL_DIR / 'yamllint.tmpl': {
        'path': Path('.yamllint'),
    },
    TMPL_DIR / 'pre-commit-config.yaml': {
        'path': Path('.pre-commit-config.yaml'),
    },
}
# fmt: on


def parse_args():
    parser = argparse.ArgumentParser(
        description='Drop common project boilerplate into the current directory'
    )
    parser.add_argument(
        '--install',
        action='store_true',
        help='run `pre-commit install` after writing the config',
    )
    parser.add_argument(
        '-u',
        '--update',
        action='store_true',
        help='three-way merge template changes into files that already exist',
    )
    parser.add_argument(
        '-n',
        '--dry-run',
        action='store_true',
        help='print what would be written (and with --update the diff), write nothing',
    )
    parser.add_argument(
        '--conflicts',
        choices=RESOLVE_MODES,
        default='ours',
        help='with --update: on conflict keep the project version (ours, default), '
        'take the template version (theirs), or leave conflict markers (markers)',
    )
    parser.add_argument(
        '--dump-history',
        action='store_true',
        help='maintainer: materialise template versions from git into templates/history',
    )
    return parser.parse_args()


def create_templates(args):
    for src, dct in TEMPLATES.items():
        if dct['path'].exists():
            print(f'Skip writting {dct["path"]}. Already exists')
            continue
        if args.dry_run:
            print(f'Would write {dct["path"]}')
            continue
        print(f'Writting {dct["path"]}')
        dct['path'].write_text(stamped(src.name, src.read_text()))


def update_templates(args) -> int:
    """
    Merge template changes into existing files. Returns the number of conflicts, so a dry run
    can be used as a check.
    """
    reports = {
        src.name: update_file(dct['path'], TMPL_DIR, src.name, resolve=args.conflicts)
        for src, dct in TEMPLATES.items()
    }
    reconcile_reports(reports)
    conflicts = 0
    for src, dct in TEMPLATES.items():
        report = reports[src.name]
        print(format_report(report, args.conflicts))
        conflicts += len(report.conflicts)
        if report.error or not report.changed:
            continue
        if args.dry_run:
            print(report.diff())
            continue
        dct['path'].write_text(report.new_text)
    return conflicts


def reconcile_reports(reports):
    """Cross-file rule: tools the merged pre-commit config runs via `uv run` must be dev deps."""
    py, pc = reports['pyproject.tmpl'], reports['pre-commit-config.yaml']
    if py.error or pc.error or py.status.startswith('skipped') or pc.status.startswith('skipped'):
        return
    stamp, body = split_stamp(py.new_text)
    text, notes = reconcile_uv_tools(body, pc.new_text, (TMPL_DIR / 'pyproject.tmpl').read_text())
    if not notes:
        return
    py.notes.extend(notes)
    if text != body:
        py.new_text = (make_stamp('pyproject.tmpl', stamp) if stamp else '') + text
        if py.status in ('up-to-date', 'stamp only') or py.status.startswith('nothing applied'):
            py.status = 'updated'


def install_pre_commit():
    """
    A .pre-commit-config.yaml on disk does nothing until `pre-commit install` writes the git hook.
    Prefer `uv run` so the hook and the project use the same pre-commit version.
    """
    if not Path('.git').exists():
        print('Skip pre-commit install. Not a git repository root')
        return
    hook = Path('.git/hooks/pre-commit')
    if hook.exists():
        print(f'Skip pre-commit install. {hook} already exists')
        return
    candidates = []
    if shutil.which('uv'):
        candidates.append(['uv', 'run', 'pre-commit', 'install'])
    if shutil.which('pre-commit'):
        candidates.append(['pre-commit', 'install'])
    if not candidates:
        print('Skip pre-commit install. Neither uv nor pre-commit found on PATH')
        return
    for cmd in candidates:
        print(f'Running {" ".join(cmd)}')
        if subprocess.run(cmd, check=False).returncode == 0:
            return
        print(f'Failed: {" ".join(cmd)}')
    print('pre-commit install failed. Run it manually once the environment is set up')


def main():
    args = parse_args()
    if args.dump_history:
        for p in dump_history(TMPL_DIR, [src.name for src in TEMPLATES]):
            print(f'Wrote {p}')
        return
    if args.update:
        update_templates(args)
    else:
        create_templates(args)
    if args.install:
        install_pre_commit()


if __name__ == '__main__':
    sys.exit(main())
