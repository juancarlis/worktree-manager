from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main


@pytest.fixture
def project(tmp_path, monkeypatch, init_repo):
    code = tmp_path / "code projects"
    primary = init_repo(code / "my project")
    managed = tmp_path / "managed trees"
    monkeypatch.setenv("WT_CODE_DIR", str(code))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(managed))
    monkeypatch.chdir(primary)
    return primary, managed / primary.name


def run(*args: str):
    return CliRunner().invoke(main, ["new", *args])


def state(primary: Path) -> tuple[str, str]:
    return git(primary, "for-each-ref"), git(primary, "worktree", "list", "--porcelain")


def usage_error(message: str) -> str:
    return f"Usage: wt new [OPTIONS] BRANCH\nTry 'wt new --help' for help.\n\nError: {message}\n"


def assert_created(result, branch, target, *, base=None, sha=None, local=True):
    assert result.exit_code == 0, result.output
    base_line = f"Base: {base} ({sha}{', local' if local else ''})\n" if base else ""
    reused = " (reused)" if base is None else ""
    assert result.stdout == f"Branch: {branch}{reused}\n{base_line}Path: {target}\n"
    assert result.stderr == ""
    assert git(target, "symbolic-ref", "--short", "HEAD") == branch
    if sha is not None:
        assert git(target, "rev-parse", "HEAD") == sha


@pytest.mark.parametrize("dirty", [False, True])
def test_creates_feature_without_touching_primary(project, dirty):
    primary, parent = project
    original = primary / "notes.txt"
    if dirty:
        original.write_text("staged\n")
        git(primary, "add", "notes.txt")
        original.write_text("staged and unstaged\n")
        (primary / "untracked.txt").write_text("local file\n")
    head = git(primary, "rev-parse", "HEAD")
    status = git(primary, "status", "--porcelain=v1")
    index = (primary / ".git/index").read_bytes() if dirty else None
    target = parent / "feature-DMP-9000"
    assert not parent.exists()

    result = run("feature/DMP-9000")

    assert_created(result, "feature/DMP-9000", target, base="refs/heads/main", sha=head)
    assert git(primary, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(primary, "rev-parse", "HEAD") == head
    assert git(primary, "status", "--porcelain=v1") == status
    assert (
        git(primary, "for-each-ref", "--format=%(upstream)", "refs/heads/feature/")
        == ""
    )
    assert not (target / "untracked.txt").exists()
    if dirty:
        assert original.read_text() == "staged and unstaged\n"
        assert (primary / "untracked.txt").read_text() == "local file\n"
        assert (primary / ".git/index").read_bytes() == index


def test_from_linked_subdirectory_uses_primary_branch(project, monkeypatch):
    primary, parent = project
    head = git(primary, "rev-parse", "HEAD")
    linked = primary.parent.parent / "external checkout"
    git(primary, "worktree", "add", "-b", "feature/previous", str(linked))
    git(linked, "commit", "--allow-empty", "-m", "Linked-only commit")
    subdir = linked / "nested"
    subdir.mkdir()
    monkeypatch.chdir(subdir)

    result = run("feature/next")

    assert_created(
        result,
        "feature/next",
        parent / "feature-next",
        base="refs/heads/main",
        sha=head,
    )
    assert Path.cwd() == subdir


def test_reuses_existing_branch_without_changing_head(project, monkeypatch):
    primary, parent = project
    sha = git(primary, "rev-parse", "HEAD")
    git(primary, "branch", "existing")
    git(primary, "commit", "--allow-empty", "-m", "Advance only main")
    subdir = primary / "nested"
    subdir.mkdir()
    monkeypatch.chdir(subdir)

    result = run("existing")

    assert_created(result, "existing", parent / "existing", sha=sha)
    assert git(primary, "rev-parse", "refs/heads/existing") == sha


def test_rejects_base_for_existing_branch(project):
    primary, parent = project
    git(primary, "branch", "existing")
    before = state(primary)

    result = run("existing", "--base", "main")

    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr == usage_error(
        "--base cannot be used with existing branch 'existing'."
    )
    assert state(primary) == before
    assert not parent.exists()


def test_rejects_checked_out_branch_with_existing_path(project):
    primary, parent = project
    linked = primary.parent.parent / "manual checkout"
    git(primary, "worktree", "add", "-b", "taken", str(linked))
    before = state(primary)

    result = run("taken")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert (
        result.stderr == f"Error: Branch 'taken' is already checked out at {linked}.\n"
    )
    assert state(primary) == before
    assert not parent.exists()


def test_rejects_normalized_name_collision_and_unowned_directory(project):
    primary, parent = project
    parent.mkdir(parents=True)
    existing = parent / "unowned"
    existing.mkdir()
    (existing / "keep").write_text("unchanged")
    assert run("topic/name").exit_code == 0
    before = state(primary)

    for branch in ("unowned", "topic-name"):
        result = run(branch)
        assert result.exit_code == 1
        assert result.stdout == ""
        assert (
            result.stderr
            == f"Error: Worktree destination already exists: {parent / branch}\n"
        )
        assert state(primary) == before
    assert (existing / "keep").read_text() == "unchanged"


@pytest.mark.parametrize("branch", ["../escape", "@{-1}"])
def test_invalid_branch_rejected_without_changes(project, branch):
    primary, parent = project
    git(primary, "switch", "-c", "previous")
    git(primary, "switch", "main")  # @{-1} is a resolvable shorthand, not a new name.
    before = state(primary)

    result = run(branch)

    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr == usage_error(
        f"Invalid value for BRANCH: Invalid branch name: {branch!r}."
    )
    assert state(primary) == before
    assert not parent.exists()


def test_explicit_local_base_and_invalid_ref_with_detached_primary(project):
    primary, parent = project
    git(primary, "tag", "baseline")
    sha = git(primary, "rev-parse", "HEAD")
    git(primary, "switch", "--detach")
    before = state(primary)

    missing = run("feature/missing")
    invalid = run("feature/invalid", "--base", "no-such-ref")

    assert (missing.exit_code, missing.stdout, missing.stderr) == (
        1,
        "",
        "Error: Primary checkout is detached; pass --base explicitly.\n",
    )
    assert invalid.exit_code == 2
    assert invalid.stdout == ""
    assert invalid.stderr == usage_error(
        "Invalid value for --base: Cannot resolve 'no-such-ref' to a commit."
    )
    assert state(primary) == before
    assert not parent.exists()

    explicit = run("feature/tag", "--base", "baseline")

    assert_created(
        explicit, "feature/tag", parent / "feature-tag", base="baseline", sha=sha
    )
    assert git(primary, "rev-parse", "HEAD") == sha


@pytest.fixture
def remote_project(project, tmp_path, init_repo):
    primary, parent = project
    remote = init_repo(tmp_path / "remote origin.git", bare=True)
    git(primary, "remote", "add", "origin", str(remote))
    git(primary, "push", "origin", "main")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    git(primary, "switch", "-c", "develop")
    old = git(primary, "rev-parse", "HEAD")
    git(primary, "commit", "--allow-empty", "-m", "Advance integration")
    latest = git(primary, "rev-parse", "HEAD")
    git(primary, "push", "-u", "origin", "develop")
    git(primary, "reset", "--hard", old)
    git(primary, "update-ref", "refs/remotes/origin/develop", old)
    return primary, parent, remote, old, latest


@pytest.mark.parametrize(
    "base", [None, "origin/develop", "refs/remotes/origin/develop"]
)
def test_fetches_the_selected_integration_branch(remote_project, base):
    primary, parent, _, old, latest = remote_project
    args = ("--base", base) if base is not None else ()

    result = run("feature/fresh", *args)

    assert_created(
        result,
        "feature/fresh",
        parent / "feature-fresh",
        base="refs/remotes/origin/develop",
        sha=latest,
        local=False,
    )
    assert git(primary, "rev-parse", "HEAD") == old
    assert git(primary, "symbolic-ref", "--short", "HEAD") == "develop"
    assert git(primary, "rev-parse", "refs/remotes/origin/develop") == latest
    assert (
        git(primary, "for-each-ref", "--format=%(upstream)", "refs/heads/feature/fresh")
        == ""
    )


def test_fetch_failure_does_not_reuse_stale_tracking_ref(remote_project):
    primary, parent, remote, old, _ = remote_project
    git(remote, "update-ref", "-d", "refs/heads/develop")
    before = state(primary)

    result = run("feature/stale")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "Error: fatal: couldn't find remote ref refs/heads/develop\n",
    )
    assert state(primary) == before
    assert git(primary, "rev-parse", "refs/remotes/origin/develop") == old
    assert not parent.exists()


def test_rejects_git_environment_that_redirects_checkout(
    project, init_repo, monkeypatch
):
    primary, parent = project
    foreign = init_repo(primary.parent / "other")
    before = state(primary), state(foreign)

    with monkeypatch.context() as routed:
        routed.setenv("GIT_DIR", str(foreign / ".git"))
        routed.setenv("GIT_WORK_TREE", str(foreign))
        result = run("feature/redirected")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "Error: Unset Git checkout overrides before creating a worktree: GIT_DIR, GIT_WORK_TREE.\n",
    )
    assert (state(primary), state(foreign)) == before
    assert not parent.parent.exists()


def test_rejects_primary_outside_code_dir(project, tmp_path, monkeypatch):
    primary, parent = project
    code = tmp_path / "other code"
    monkeypatch.setenv("WT_CODE_DIR", str(code))
    before = state(primary)

    result = run("feature/new")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Primary checkout must be a direct child of {code}: {primary}\n",
    )
    assert state(primary) == before
    assert not parent.exists()


def test_rejects_symlink_managed_project_without_writing_outside(project, tmp_path):
    primary, parent = project
    outside = tmp_path / "outside"
    outside.mkdir()
    parent.parent.mkdir()
    parent.symlink_to(outside, target_is_directory=True)
    before = state(primary)

    result = run("feature/new")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Managed project directory is a symlink: {parent}\n",
    )
    assert state(primary) == before
    assert list(outside.iterdir()) == []


def test_rejects_managed_destination_inside_a_checkout(project, monkeypatch):
    primary, _ = project
    monkeypatch.setenv("WT_WORKTREES_DIR", str(primary.parent))
    before = state(primary)

    result = run("feature/new")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Worktree destination is inside a registered checkout: {primary}\n",
    )
    assert state(primary) == before
    assert not (primary / "feature-new").exists()


def test_rejects_project_basename_already_used_by_another_repo(
    project, tmp_path, init_repo
):
    primary, parent = project
    other = init_repo(tmp_path / "different root" / primary.name)
    parent.mkdir(parents=True)
    git(other, "worktree", "add", "-b", "foreign", str(parent / "foreign"))
    before = state(primary), state(other)

    result = run("feature/new")

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Managed project directory contains a worktree from {other}: {parent}\n",
    )
    assert (state(primary), state(other)) == before
    assert not (parent / "feature-new").exists()
