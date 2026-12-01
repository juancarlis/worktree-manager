from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main

PR_NUMBER = 42


@pytest.fixture
def project(tmp_path, monkeypatch, init_repo):
    code = tmp_path / "code projects"
    primary = init_repo(code / "my project")
    managed = tmp_path / "managed trees"
    monkeypatch.setenv("WT_CODE_DIR", str(code))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(managed))
    monkeypatch.chdir(primary)
    return primary, managed / primary.name


@pytest.fixture
def pr_remote(project, tmp_path, init_repo):
    primary, parent = project
    seed = init_repo(tmp_path / "pull request seed")
    (seed / "pr-head.txt").write_text("pull request head\n")
    git(seed, "add", "pr-head.txt")
    git(seed, "commit", "-m", "Pull request head")
    head = git(seed, "rev-parse", "HEAD")
    git(seed, "update-ref", f"refs/pull/{PR_NUMBER}/head", head)
    (seed / "merge-only.txt").write_text("merge ref only\n")
    git(seed, "add", "merge-only.txt")
    git(seed, "commit", "-m", "Synthetic merge ref")
    merge = git(seed, "rev-parse", "HEAD")
    git(seed, "update-ref", f"refs/pull/{PR_NUMBER}/merge", merge)

    remote = init_repo(tmp_path / "pull request remote.git", bare=True)
    git(
        remote,
        "fetch",
        "--no-tags",
        "--",
        str(seed),
        f"refs/pull/{PR_NUMBER}/head:refs/pull/{PR_NUMBER}/head",
        f"refs/pull/{PR_NUMBER}/merge:refs/pull/{PR_NUMBER}/merge",
    )
    git(primary, "remote", "add", "origin", str(remote))
    return primary, parent, remote, head, merge


def run(*args: str):
    return CliRunner().invoke(main, ["pr", *args])


def state(primary: Path) -> tuple[str, str, str]:
    return (
        git(primary, "for-each-ref"),
        git(primary, "worktree", "list", "--porcelain"),
        git(primary, "status", "--porcelain=v1"),
    )


def private_ref(remote: str, number: int) -> str:
    return f"refs/wt/pr/{remote.encode().hex()}/{number}"


def test_creates_review_from_pull_request_head_without_publishing(pr_remote):
    primary, parent, remote, head, merge = pr_remote
    target = parent / f"pr-{PR_NUMBER}"
    before_primary = state(primary)
    primary_head = git(primary, "rev-parse", "HEAD")
    before_remote = git(remote, "for-each-ref")

    result = run(str(PR_NUMBER))

    assert result.exit_code == 0, result.output
    assert result.stdout == (
        f"Branch: review/pr-{PR_NUMBER}\n"
        f"PR: origin#{PR_NUMBER} ({head})\n"
        f"Path: {target}\n"
    )
    assert result.stderr == ""
    assert git(target, "symbolic-ref", "--short", "HEAD") == (f"review/pr-{PR_NUMBER}")
    assert git(target, "rev-parse", "HEAD") == head
    assert git(target, "rev-parse", "HEAD") != merge
    assert (target / "pr-head.txt").read_text() == "pull request head\n"
    assert not (target / "merge-only.txt").exists()
    assert (
        git(
            primary,
            "for-each-ref",
            "--format=%(upstream)",
            f"refs/heads/review/pr-{PR_NUMBER}",
        )
        == ""
    )
    assert git(primary, "rev-parse", private_ref("origin", PR_NUMBER)) == head
    assert git(remote, "for-each-ref") == before_remote
    assert state(primary)[2] == before_primary[2]
    assert git(primary, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(primary, "rev-parse", "HEAD") == primary_head


@pytest.mark.parametrize("name", ["review-source", "review\u2028source"])
def test_uses_exact_configured_custom_remote_and_separate_private_ref(pr_remote, name):
    primary, parent, remote, head, _ = pr_remote
    git(primary, "remote", "remove", "origin")
    git(primary, "remote", "add", name, str(remote))

    result = run(str(PR_NUMBER), "--remote", name)

    assert result.exit_code == 0, result.output
    assert result.stdout == (
        f"Branch: review/pr-{PR_NUMBER}\n"
        f"PR: {name}#{PR_NUMBER} ({head})\n"
        f"Path: {parent / f'pr-{PR_NUMBER}'}\n"
    )
    assert result.stderr == ""
    assert git(primary, "rev-parse", private_ref(name, PR_NUMBER)) == head
    assert git(primary, "for-each-ref", private_ref("origin", PR_NUMBER)) == ""


@pytest.mark.parametrize(
    ("number", "diagnostic"),
    [
        ("0", "0 is not in the range x>=1."),
        ("not-a-number", "'not-a-number' is not a valid integer range."),
    ],
)
def test_rejects_invalid_number_without_changes(project, number, diagnostic):
    primary, parent = project
    before = state(primary)

    result = run(number)

    assert (result.exit_code, result.stdout, result.stderr) == (
        2,
        "",
        (
            "Usage: wt pr [OPTIONS] NUMBER\n"
            "Try 'wt pr --help' for help.\n\n"
            f"Error: Invalid value for 'NUMBER': {diagnostic}\n"
        ),
    )
    assert state(primary) == before
    assert not parent.exists()


@pytest.mark.parametrize("remote", ["missing", "../remote.git"])
def test_rejects_unconfigured_remote_literally_without_fetching(project, remote):
    primary, parent = project
    before = state(primary)

    result = run(str(PR_NUMBER), "--remote", remote)

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Remote {remote!r} is not configured.\n",
    )
    assert state(primary) == before
    assert not parent.exists()
    assert git(primary, "for-each-ref", private_ref(remote, PR_NUMBER)) == ""


@pytest.mark.parametrize("private_position", ["behind", "unchanged"])
def test_accepts_fast_forward_and_unchanged_porcelain_rows(pr_remote, private_position):
    primary, parent, remote, head, _ = pr_remote
    staging = "refs/test/pr-head"
    git(
        primary,
        "fetch",
        "--no-tags",
        "--",
        str(remote),
        f"refs/pull/{PR_NUMBER}/head:{staging}",
    )
    existing = (
        head
        if private_position == "unchanged"
        else git(primary, "rev-parse", f"{staging}^")
    )
    private = private_ref("origin", PR_NUMBER)
    git(primary, "update-ref", private, existing)

    result = run(str(PR_NUMBER))

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert git(primary, "rev-parse", private) == head
    assert git(parent / f"pr-{PR_NUMBER}", "rev-parse", "HEAD") == head


def test_repeated_review_is_rejected_without_refreshing(pr_remote):
    primary, parent, remote, head, merge = pr_remote
    target = parent / f"pr-{PR_NUMBER}"
    first = run(str(PR_NUMBER))
    assert first.exit_code == 0, first.output
    private = private_ref("origin", PR_NUMBER)

    git(remote, "update-ref", f"refs/pull/{PR_NUMBER}/head", merge)
    before = state(primary)

    repeated = run(str(PR_NUMBER))

    assert (repeated.exit_code, repeated.stdout, repeated.stderr) == (
        1,
        "",
        (
            f"Error: Branch 'review/pr-{PR_NUMBER}' is already checked out at "
            f"{target}; existing PR reviews are not refreshed.\n"
        ),
    )
    assert state(primary) == before
    assert git(target, "rev-parse", "HEAD") == head
    assert git(primary, "rev-parse", private) == head


def test_rejects_git_environment_that_redirects_checkout(
    project, init_repo, monkeypatch
):
    primary, parent = project
    foreign = init_repo(primary.parent / "other")
    before = state(primary), state(foreign)

    with monkeypatch.context() as routed:
        routed.setenv("GIT_DIR", str(foreign / ".git"))
        routed.setenv("GIT_WORK_TREE", str(foreign))
        result = run(str(PR_NUMBER))

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        (
            "Error: Unset Git checkout overrides before creating a worktree: "
            "GIT_DIR, GIT_WORK_TREE.\n"
        ),
    )
    assert (state(primary), state(foreign)) == before
    assert not parent.exists()


def test_existing_review_branch_advises_wt_new_without_fetching(pr_remote):
    primary, parent, remote, head, _ = pr_remote
    branch = f"review/pr-{PR_NUMBER}"
    git(primary, "branch", branch)
    before = state(primary)
    before_remote = git(remote, "for-each-ref")

    result = run(str(PR_NUMBER))

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        (
            f"Error: Branch {branch!r} already exists; use 'wt new {branch}' if "
            "its checkout was removed.\n"
        ),
    )
    assert state(primary) == before
    assert git(remote, "for-each-ref") == before_remote
    assert not parent.exists()
    assert git(primary, "for-each-ref", private_ref("origin", PR_NUMBER)) == ""
    assert git(primary, "rev-parse", f"refs/heads/{branch}") != head


def test_existing_destination_is_rejected_before_fetch(pr_remote):
    primary, parent, _, _, _ = pr_remote
    target = parent / f"pr-{PR_NUMBER}"
    target.mkdir(parents=True)
    (target / "keep").write_text("unchanged\n")
    before = state(primary)

    result = run(str(PR_NUMBER))

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: Worktree destination already exists: {target}\n",
    )
    assert state(primary) == before
    assert (target / "keep").read_text() == "unchanged\n"
    assert git(primary, "for-each-ref", private_ref("origin", PR_NUMBER)) == ""


def test_missing_pr_preserves_git_error_and_never_uses_stale_private_ref(pr_remote):
    primary, parent, _, _, _ = pr_remote
    missing = 404
    stale = git(primary, "rev-parse", "HEAD")
    private = private_ref("origin", missing)
    git(primary, "update-ref", private, stale)
    before = state(primary)

    result = run(str(missing))

    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        f"Error: fatal: couldn't find remote ref refs/pull/{missing}/head\n",
    )
    assert state(primary) == before
    assert git(primary, "rev-parse", private) == stale
    assert git(primary, "for-each-ref", f"refs/heads/review/pr-{missing}") == ""
    assert not (parent / f"pr-{missing}").exists()
