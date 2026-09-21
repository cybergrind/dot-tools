#!/usr/bin/env python3
import argparse
import logging
import shutil
import subprocess
from pathlib import Path

from fan_tools.python import rel_path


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
    return parser.parse_args()


def create_templates(args):
    for src, dct in TEMPLATES.items():
        if dct['path'].exists():
            print(f'Skip writting {dct["path"]}. Already exists')
            continue
        print(f'Writting {dct["path"]}')
        dct['path'].write_bytes(src.read_bytes())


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
    create_templates(args)
    if args.install:
        install_pre_commit()


if __name__ == '__main__':
    main()
