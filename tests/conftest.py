import io
import os
import tarfile
import zipfile

import pytest

from novarar.core.libarchive_backend import LibArchiveBackend


@pytest.fixture
def backend():
    return LibArchiveBackend()


@pytest.fixture
def tree(tmp_path):
    """A small source tree: docs/readme.txt, docs/sub/data.bin, top.txt."""
    root = tmp_path / "src"
    (root / "docs" / "sub").mkdir(parents=True)
    (root / "docs" / "readme.txt").write_text("hello novarar\n" * 50)
    (root / "docs" / "sub" / "data.bin").write_bytes(os.urandom(70_000))
    (root / "top.txt").write_text("top level\n")
    return root


@pytest.fixture
def sample_zip(tmp_path, tree):
    path = tmp_path / "sample.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(tree.rglob("*")):
            zf.write(p, p.relative_to(tree.parent).as_posix())
    return path


def make_tar(path, members):
    """members: list of (TarInfo kwargs, bytes|None)."""
    with tarfile.open(path, "w") as tf:
        for spec, data in members:
            info = tarfile.TarInfo(spec.pop("name"))
            for key, value in spec.items():
                setattr(info, key, value)
            if data is not None:
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            else:
                tf.addfile(info)
    return path


def tree_files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
