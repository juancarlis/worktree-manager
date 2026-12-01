import shutil
from pathlib import Path

from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main


def index_snapshot(checkout: Path) -> tuple[bytes, int]:
    git_dir = Path(git(checkout, "rev-parse", "--path-format=absolute", "--git-dir"))
    index = git_dir / "index"
    return index.read_bytes(), index.stat().st_mtime_ns


def test_lists_current_repository_from_primary_and_linked_worktrees(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "external checkout"
    git(primary, "worktree", "add", "-b", "feature/example", str(linked))
    primary_subdir = primary / "nested"
    linked_subdir = linked / "nested"
    primary_subdir.mkdir()
    linked_subdir.mkdir()
    before = {checkout: index_snapshot(checkout) for checkout in (primary, linked)}
    expected = (
        "project=project\n"
        f"  branch=main | checkout=primary | status=clean | path={primary}\n"
        "  branch=feature/example | checkout=linked | status=clean | "
        f"path={linked}\n"
        "1 repositories | 1 linked worktrees | 0 dirty\n"
    )

    for cwd in (primary, primary_subdir, linked, linked_subdir):
        monkeypatch.chdir(cwd)
        result = CliRunner().invoke(main, ["ls"])

        assert result.exit_code == 0
        assert result.stdout == expected
        assert result.stderr == ""
        assert {checkout: index_snapshot(checkout) for checkout in before} == before


def test_lists_all_discovered_projects_and_special_external_worktrees(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    code_dir = tmp_path / "code root"
    worktrees_dir = code_dir / "managed trees"
    alpha = init_repo(code_dir / "alpha")
    beta = init_repo(code_dir / "beta")
    worktrees_dir.mkdir()
    (code_dir / "plain directory").mkdir()

    manual = tmp_path / "manual external"
    detached = tmp_path / "detached external"
    missing = tmp_path / "missing external"
    git(alpha, "worktree", "add", "-b", "manual/external", str(manual))
    git(alpha, "worktree", "add", "--detach", str(detached))
    git(alpha, "worktree", "lock", "--reason", "offline disk", str(detached))
    git(alpha, "worktree", "add", "-b", "stale", str(missing))
    shutil.rmtree(missing)
    sha = git(alpha, "rev-parse", "HEAD")
    before = {alpha: index_snapshot(alpha), beta: index_snapshot(beta)}

    outside = tmp_path / "outside"
    primary_subdir = alpha / "nested"
    linked_subdir = manual / "nested"
    for directory in (outside, primary_subdir, linked_subdir):
        directory.mkdir()
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(worktrees_dir))
    expected = (
        "project=alpha\n"
        f"  branch=main | checkout=primary | status=clean | path={alpha}\n"
        f"  detached={sha} | checkout=linked | status=clean,locked | path={detached}\n"
        "  branch=manual/external | checkout=linked | status=clean | "
        f"path={manual}\n"
        f"  branch=stale | checkout=linked | status=missing,prunable | path={missing}\n"
        "project=beta\n"
        f"  branch=main | checkout=primary | status=clean | path={beta}\n"
        "2 repositories | 3 linked worktrees | 0 dirty\n"
    )

    for cwd in (outside, alpha, primary_subdir, manual, linked_subdir):
        monkeypatch.chdir(cwd)
        result = CliRunner().invoke(main, ["ls", "--all"])

        assert result.exit_code == 0
        assert result.stdout == expected
        assert result.stderr == ""
        assert {repo: index_snapshot(repo) for repo in before} == before


def test_reports_staged_unstaged_untracked_and_status_failure_without_false_clean(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    tracked = primary / "tracked.txt"
    tracked.write_text("base\n")
    git(primary, "add", "tracked.txt")
    git(primary, "commit", "-m", "Add tracked file")

    unstaged = tmp_path / "unstaged"
    untracked = tmp_path / "untracked"
    broken = tmp_path / "broken index"
    git(primary, "worktree", "add", "-b", "unstaged", str(unstaged))
    git(primary, "worktree", "add", "-b", "untracked", str(untracked))
    git(primary, "worktree", "add", "-b", "broken", str(broken))

    tracked.write_text("staged\n")
    git(primary, "add", "tracked.txt")
    (unstaged / "tracked.txt").write_text("unstaged\n")
    (untracked / "new.txt").write_text("untracked\n")
    broken_git_dir = Path(
        git(broken, "rev-parse", "--path-format=absolute", "--git-dir")
    )
    broken_index = broken_git_dir / "index"
    broken_index.write_bytes(b"corrupt")
    primary_before = index_snapshot(primary)
    broken_before = broken_index.read_bytes()
    monkeypatch.chdir(primary)

    result = CliRunner().invoke(main, ["ls"])

    assert result.exit_code == 0
    assert result.stdout == (
        "project=project\n"
        f"  branch=main | checkout=primary | status=dirty | path={primary}\n"
        f"  branch=broken | checkout=linked | status=unknown | path={broken}\n"
        f"  branch=unstaged | checkout=linked | status=dirty | path={unstaged}\n"
        f"  branch=untracked | checkout=linked | status=dirty | path={untracked}\n"
        "1 repositories | 3 linked worktrees | 3 dirty\n"
    )
    assert result.stderr == ""
    assert index_snapshot(primary) == primary_before
    assert broken_index.read_bytes() == broken_before


def test_reused_registered_paths_are_unknown_not_clean(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    outer = init_repo(tmp_path / "outer")
    plain = tmp_path / "plain replacement"
    nested = outer / "nested replacement"
    foreign = tmp_path / "foreign replacement"
    symlink = tmp_path / "symlink replacement"
    git(primary, "worktree", "add", "-b", "plain", str(plain))
    git(primary, "worktree", "add", "-b", "nested", str(nested))
    git(primary, "worktree", "add", "-b", "foreign", str(foreign))
    git(primary, "worktree", "add", "-b", "symlink", str(symlink))
    shutil.rmtree(plain)
    plain.mkdir()
    shutil.rmtree(nested)
    nested.mkdir()
    shutil.rmtree(foreign)
    init_repo(foreign)
    shutil.rmtree(symlink)
    symlink.symlink_to(primary, target_is_directory=True)
    monkeypatch.chdir(primary)

    result = CliRunner().invoke(main, ["ls"])

    assert result.exit_code == 0
    assert result.stdout == (
        "project=project\n"
        f"  branch=main | checkout=primary | status=clean | path={primary}\n"
        f"  branch=foreign | checkout=linked | status=unknown | path={foreign}\n"
        f"  branch=nested | checkout=linked | status=unknown,prunable | path={nested}\n"
        f"  branch=plain | checkout=linked | status=unknown,prunable | path={plain}\n"
        f"  branch=symlink | checkout=linked | status=unknown | path={symlink}\n"
        "1 repositories | 4 linked worktrees | 0 dirty\n"
    )
    assert result.stderr == ""


def test_local_listing_requires_repository(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["ls"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "Error: fatal: not a git repository (or any of the parent directories): .git\n"
    )
