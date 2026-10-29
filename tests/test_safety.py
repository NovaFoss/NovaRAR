import pytest

from novarar.core.safety import (
    UnsafePath,
    is_within,
    join_inside,
    normalize_member_path,
    symlink_target_is_safe,
    unique_path,
)


@pytest.mark.parametrize("raw, expected", [
    ("a/b.txt", "a/b.txt"),
    ("./a/./b.txt", "a/b.txt"),
    ("/etc/passwd", "etc/passwd"),
    ("//x//y/", "x/y"),
    ("C:/Windows/x", "Windows/x"),
    ("dir/", "dir"),
    ("name\\with\\backslash", "name\\with\\backslash"),
])
def test_normalize_accepts(raw, expected):
    assert normalize_member_path(raw) == expected


@pytest.mark.parametrize("raw", [
    "../evil", "a/../../evil", "a/..", "..\\evil", "a\\..\\..\\x", "", "/", ".", "a\x00b",
])
def test_normalize_rejects(raw):
    with pytest.raises(UnsafePath):
        normalize_member_path(raw)


def test_is_within():
    assert is_within("/d", "/d/x")
    assert is_within("/d", "/d")
    assert not is_within("/d", "/dx")
    assert not is_within("/d", "/")


def test_join_inside():
    assert join_inside("/d", "a/b") == "/d/a/b"
    with pytest.raises(UnsafePath):
        join_inside("/d", "../x")


@pytest.mark.parametrize("link, target, ok", [
    ("/d/a/l", "b", True),
    ("/d/a/l", "../b", True),
    ("/d/a/l", "../../b", False),
    ("/d/l", "/etc/passwd", False),
    ("/d/l", "", False),
])
def test_symlink_target(link, target, ok):
    assert symlink_target_is_safe("/d", link, target) is ok


def test_unique_path(tmp_path):
    (tmp_path / "f.tar.gz").write_text("x")
    assert unique_path(str(tmp_path / "f.tar.gz")) == str(tmp_path / "f (2).tar.gz")
    assert unique_path(str(tmp_path / "new")) == str(tmp_path / "new")
