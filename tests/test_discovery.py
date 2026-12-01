import shutil
from pathlib import Path

import pytest
from conftest import git

from worktree_manager.git import GitError, discover_repositories, repository_at
from worktree_manager.settings import Settings


def test_resolves_primary_and_linked_subdirectories(tmp_path: Path, init_repo):
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "manual checkout"
    git(primary, "worktree", "add", "-b", "feature/example", str(linked))
    for checkout in (primary, linked):
        (checkout / "subdir").mkdir()

    repo = repository_at(linked / "subdir")

    assert repo == repository_at(primary / "subdir")
    assert repo.name == "project"
    assert repo.primary == primary
    assert repo.common_dir == primary / ".git"
    assert [
        (tree.path, tree.branch, tree.head, tree.primary) for tree in repo.worktrees
    ] == [
        (primary, "main", git(primary, "rev-parse", "HEAD"), True),
        (linked, "feature/example", git(linked, "rev-parse", "HEAD"), False),
    ]


def test_discovers_only_primary_direct_children_and_deduplicates(
    tmp_path: Path, init_repo
):
    # The code root is itself inside a repo, so a plain directory must not be mistaken
    # for an independent checkout.
    outer = init_repo(tmp_path / "outer")
    root = outer / "code"
    alpha = init_repo(root / "alpha")
    beta = init_repo(root / "beta")
    init_repo(alpha / "nested")
    init_repo(root / "not-a-checkout", bare=True)
    managed = root / "managed trees"
    init_repo(managed)
    (root / "plain directory").mkdir()
    (root / "a-alias").symlink_to(alpha, target_is_directory=True)
    (root / "outside-alias").symlink_to(outer, target_is_directory=True)
    linked = root / "linked"
    git(alpha, "worktree", "add", "-b", "feature", str(linked))

    repos = discover_repositories(root, managed)

    assert [repo.primary for repo in repos] == [alpha, beta]
    assert [repo.name for repo in repos] == ["alpha", "beta"]
    assert [tree.path for tree in repos[0].worktrees] == [alpha, linked]
    assert [tree.path for tree in repos[1].worktrees] == [beta]


def test_discovery_returns_no_repositories_when_code_root_is_missing(tmp_path):
    root = tmp_path / "missing"

    assert discover_repositories(root, root / "worktrees") == ()
    assert not root.exists()


def test_detects_detached_locked_and_prunable_external_worktrees(tmp_path, init_repo):
    primary = init_repo(tmp_path / "project")
    detached = tmp_path / "external with spaces\nand a newline"
    stale = tmp_path / "removed checkout"
    git(primary, "worktree", "add", "--detach", str(detached))
    git(primary, "worktree", "lock", "--reason", "on external disk", str(detached))
    git(primary, "worktree", "add", "-b", "stale", str(stale))
    shutil.rmtree(stale)

    trees = {tree.path: tree for tree in repository_at(primary).worktrees}

    assert trees[detached].branch is None
    assert trees[detached].head == git(primary, "rev-parse", "HEAD")
    assert trees[detached].detached
    assert trees[detached].locked
    assert not trees[detached].prunable
    assert trees[stale].branch == "stale"
    assert trees[stale].prunable
    assert not trees[stale].locked
    assert not trees[stale].path.exists()


def test_rejects_checkout_without_matching_registered_path(tmp_path: Path, init_repo):
    primary = init_repo(tmp_path / "project")
    linked = tmp_path / "registered"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    moved = linked.rename(tmp_path / "moved manually")

    with pytest.raises(GitError, match="not registered at its current path"):
        repository_at(moved)


def test_rejects_bare_repository_from_current_directory(tmp_path, init_repo):
    bare = init_repo(tmp_path / "bare", bare=True)

    with pytest.raises(GitError, match="Bare repositories are not supported"):
        repository_at(bare)


def test_keeps_git_diagnostic_outside_repository(tmp_path):
    with pytest.raises(GitError, match="not a git repository"):
        repository_at(tmp_path)


def test_settings_expand_home_and_normalize_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("WT_CODE_DIR", raising=False)
    monkeypatch.delenv("WT_WORKTREES_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    assert Settings.from_env() == Settings(
        tmp_path / "code", tmp_path / "code" / "worktrees"
    )

    monkeypatch.setenv("WT_CODE_DIR", "~/custom code/../real code")
    assert Settings.from_env().worktrees_dir == tmp_path / "real code" / "worktrees"

    monkeypatch.setenv("WT_WORKTREES_DIR", "external trees")
    assert Settings.from_env() == Settings(
        tmp_path / "real code", tmp_path / "external trees"
    )
