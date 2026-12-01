from dataclasses import dataclass
from pathlib import Path

from . import git
from .settings import Settings


class ExistingBranchWithBase(ValueError):
    """An explicit base cannot be used to change an existing branch."""


@dataclass(frozen=True, slots=True)
class Base:
    reference: str
    sha: str
    local: bool


@dataclass(frozen=True, slots=True)
class Creation:
    branch: str
    path: Path
    base: Base | None


@dataclass(frozen=True, slots=True)
class PullRequestCreation:
    number: int
    remote: str
    branch: str
    path: Path
    sha: str


def _base(repo: git.Repository, reference: str | None) -> Base:
    primary = repo.primary
    explicit = reference is not None
    if reference is None:
        branch = repo.worktrees[0].branch
        if branch is None:
            raise git.GitError("Primary checkout is detached; pass --base explicitly.")
        reference = f"refs/heads/{branch}"
        upstream = git.branch_upstream(primary, branch)
    else:
        upstream = git.remote_base(primary, reference)
    if upstream is None:
        return Base(
            reference,
            git.resolve_base(primary, reference, explicit=explicit),
            local=True,
        )
    if upstream.remote == ".":
        return Base(
            upstream.tracking, git.resolve_base(primary, upstream.tracking), local=True
        )
    git.fetch_base(primary, upstream)
    return Base(
        upstream.tracking, git.resolve_base(primary, upstream.tracking), local=False
    )


def _check_destination(target: Path) -> None:
    project = target.parent
    if project.is_symlink():
        raise git.GitError(f"Managed project directory is a symlink: {project}")
    if project.resolve() != project:
        raise git.GitError(
            f"Managed project directory is no longer canonical: {project}"
        )
    if target.exists() or target.is_symlink():
        raise git.GitError(f"Worktree destination already exists: {target}")


def _target(repo: git.Repository, settings: Settings, branch: str) -> Path:
    project = settings.worktrees_dir / repo.name
    target = project / branch.replace("/", "-")
    _check_destination(target)
    repositories = {repo.common_dir: repo}
    repositories.update(
        (other.common_dir, other)
        for other in git.discover_repositories(
            settings.code_dir, settings.worktrees_dir
        )
    )
    for other in repositories.values():
        for tree in other.worktrees:
            checkout = tree.path.resolve()
            if checkout == target:
                raise git.GitError(
                    f"Worktree destination is already registered: {target}"
                )
            if target.is_relative_to(checkout):
                raise git.GitError(
                    f"Worktree destination is inside a registered checkout: {checkout}"
                )
            if other.common_dir != repo.common_dir and checkout.is_relative_to(project):
                raise git.GitError(
                    f"Managed project directory contains a worktree from {other.primary}: {project}"
                )

    if project.is_dir():
        # The shared managed root can also contain worktrees from a different code root.
        # A .git marker is only a lead; verify its registered path and common identity with Git.
        for child in (project, *project.iterdir()):
            marker = child / ".git"
            if child.is_symlink() or not (marker.exists() or marker.is_symlink()):
                continue
            other = git.repository_at(child)
            if other.common_dir != repo.common_dir:
                raise git.GitError(
                    f"Managed project directory contains a worktree from {other.primary}: {project}"
                )
    return target


def create(
    directory: Path, settings: Settings, branch: str, *, base: str | None
) -> Creation:
    git.require_path_context()
    repo = git.repository_at(directory)
    if repo.primary.parent != settings.code_dir:
        raise git.GitError(
            f"Primary checkout must be a direct child of {settings.code_dir}: {repo.primary}"
        )
    git.validate_branch(repo.primary, branch)
    for tree in repo.worktrees:
        if tree.branch == branch:
            raise git.GitError(
                f"Branch {branch!r} is already checked out at {tree.path}."
            )
    exists = git.branch_exists(repo.primary, f"refs/heads/{branch}")
    if exists and base is not None:
        raise ExistingBranchWithBase(
            f"--base cannot be used with existing branch {branch!r}."
        )
    target = _target(repo, settings, branch)
    effective = None if exists else _base(repo, base)
    _check_destination(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    git.add_worktree(
        repo.primary, target, branch, base=effective.sha if effective else None
    )
    return Creation(branch, target, effective)


def create_pull_request(
    directory: Path, settings: Settings, number: int, *, remote: str
) -> PullRequestCreation:
    git.require_path_context()
    repo = git.repository_at(directory)
    if repo.primary.parent != settings.code_dir:
        raise git.GitError(
            f"Primary checkout must be a direct child of {settings.code_dir}: {repo.primary}"
        )
    branch = f"review/pr-{number}"
    branch_ref = f"refs/heads/{branch}"
    git.validate_branch(repo.primary, branch)
    for tree in repo.worktrees:
        if tree.branch == branch:
            raise git.GitError(
                f"Branch {branch!r} is already checked out at {tree.path}; "
                "existing PR reviews are not refreshed."
            )
    if git.branch_exists(repo.primary, branch_ref):
        raise git.GitError(
            f"Branch {branch!r} already exists; use 'wt new {branch}' if its "
            "checkout was removed."
        )
    target = _target(repo, settings, f"pr-{number}")
    git.require_remote(repo.primary, remote)
    sha = git.fetch_pr_head(repo.primary, remote, number)
    if git.branch_exists(repo.primary, branch_ref):
        raise git.GitError(
            f"Branch {branch!r} was created while the pull request was fetched; "
            f"use 'wt new {branch}' if its checkout was removed."
        )
    _check_destination(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    git.add_worktree(repo.primary, target, branch, base=sha)
    return PullRequestCreation(number, remote, branch, target, sha)


@dataclass(frozen=True, slots=True)
class ListedWorktree:
    worktree: git.Worktree
    status: git.CheckoutStatus


@dataclass(frozen=True, slots=True)
class ListedRepository:
    repository: git.Repository
    worktrees: tuple[ListedWorktree, ...]


def inspect_repositories(
    repositories: tuple[git.Repository, ...],
) -> tuple[ListedRepository, ...]:
    return tuple(
        ListedRepository(
            repo,
            tuple(
                ListedWorktree(tree, git.worktree_status(repo, tree))
                for tree in repo.worktrees
            ),
        )
        for repo in repositories
    )


def inspect_current(directory: Path) -> tuple[ListedRepository, ...]:
    return inspect_repositories((git.repository_at(directory),))


def inspect_all(settings: Settings) -> tuple[ListedRepository, ...]:
    return inspect_repositories(
        git.discover_repositories(settings.code_dir, settings.worktrees_dir)
    )
