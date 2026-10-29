import os

from novarar.core.jobs import Job
from novarar.core.models import ConflictPolicy, ExtractResult
from novarar.core.staging import merge_into

from .conftest import tree_files


def run(staging, dest, policy=ConflictPolicy.OVERWRITE, links=()):
    result = ExtractResult()
    merge_into(str(staging), str(dest), lambda _rel: policy, result, Job(), links)
    return result


def test_merge_moves_tree_and_strips_setuid(tmp_path):
    staging, dest = tmp_path / "s", tmp_path / "d"
    (staging / "a/b").mkdir(parents=True)
    dest.mkdir()
    f = staging / "a/b/tool"
    f.write_text("x")
    os.chmod(f, 0o4755)
    result = run(staging, dest)
    assert tree_files(dest) == ["a", "a/b", "a/b/tool"]
    assert not os.stat(dest / "a/b/tool").st_mode & 0o7000
    assert result.extracted == 3


def test_merge_never_writes_through_existing_symlink(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    staging, dest = tmp_path / "s", tmp_path / "d"
    (staging / "etc").mkdir(parents=True)
    (staging / "etc/passwd").write_text("pwned")
    dest.mkdir()
    os.symlink(outside, dest / "etc")
    run(staging, dest, ConflictPolicy.OVERWRITE)
    assert list(outside.iterdir()) == []
    assert (dest / "etc").is_dir() and not (dest / "etc").is_symlink()

    os.unlink(dest / "etc/passwd")
    os.rmdir(dest / "etc")
    os.symlink(outside, dest / "etc")
    (staging / "etc").mkdir(exist_ok=True)
    (staging / "etc/passwd").write_text("pwned")
    result = run(staging, dest, ConflictPolicy.SKIP)
    assert list(outside.iterdir()) == [] and result.skipped


def test_merge_replaces_symlinked_file_not_its_target(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("original")
    staging, dest = tmp_path / "s", tmp_path / "d"
    staging.mkdir()
    dest.mkdir()
    (staging / "f.txt").write_text("new")
    os.symlink(victim, dest / "f.txt")
    run(staging, dest)
    assert victim.read_text() == "original"
    assert (dest / "f.txt").read_text() == "new" and not (dest / "f.txt").is_symlink()


def test_merge_link_rules(tmp_path):
    staging, dest = tmp_path / "s", tmp_path / "d"
    (staging / "a/b").mkdir(parents=True)
    dest.mkdir()
    os.symlink("/etc", staging / "planted")  # links from the tool itself are dropped
    result = run(staging, dest, links=[
        ("ok", "a"),
        ("abs", "/etc"),
        ("a/b/s", "../../x"),
        ("a/b/t", "s/../../.."),  # escapes only through the chain
    ])
    assert os.readlink(dest / "ok") == "a"
    assert not (dest / "planted").exists() and not (dest / "abs").exists()
    assert not (dest / "a/b/t").is_symlink()
    reasons = dict(result.skipped)
    assert "abs" in reasons and "a/b/t" in reasons


def test_merge_conflict_rename(tmp_path):
    staging, dest = tmp_path / "s", tmp_path / "d"
    staging.mkdir()
    dest.mkdir()
    (staging / "r.txt").write_text("new")
    (dest / "r.txt").write_text("old")
    run(staging, dest, ConflictPolicy.RENAME)
    assert (dest / "r.txt").read_text() == "old"
    assert (dest / "r (2).txt").read_text() == "new"
