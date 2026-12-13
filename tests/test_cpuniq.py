import os
from argparse import Namespace

import pytest

from dot_tools.scripts import cpuniq


@pytest.fixture
def picked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / '0_picked'
    d.mkdir()
    f = d / 'a.jpg'
    f.write_bytes(b'image data')
    return f


@pytest.mark.parametrize('mode', ['move', 'copy'])
@pytest.mark.parametrize(
    ('src', 'dst'),
    [
        ('0_picked/a.jpg', '0_picked'),
        ('./0_picked/a.jpg', '0_picked/'),
        ('{abs}/0_picked/a.jpg', '{abs}/0_picked'),
        ('{abs}/0_picked/a.jpg', '0_picked'),
        ('0_picked/a.jpg', '{abs}/0_picked'),
        ('0_picked/../0_picked/a.jpg', '0_picked'),
    ],
)
def test_same_dir_is_noop(picked, tmp_path, src, dst, mode):
    src = cpuniq.Path(src.format(abs=tmp_path))
    dst = cpuniq.Path(dst.format(abs=tmp_path))

    cpuniq.copy(src, dst, Namespace(mode=mode))

    assert picked.read_bytes() == b'image data'
    assert os.listdir(picked.parent) == ['a.jpg']


def test_same_dir_via_symlinked_dir_is_noop(picked, tmp_path):
    (tmp_path / 'link').symlink_to(picked.parent)

    cpuniq.copy(tmp_path / 'link' / 'a.jpg', picked.parent, Namespace(mode='move'))

    assert picked.read_bytes() == b'image data'
    assert os.listdir(picked.parent) == ['a.jpg']


def test_move_identical_into_other_dir_removes_src(picked, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'a.jpg').write_bytes(b'image data')

    cpuniq.copy(picked, other, Namespace(mode='move'))

    assert not picked.exists()
    assert (other / 'a.jpg').read_bytes() == b'image data'
