"""Safety checks and revalidation for linked worktree removal."""

from dataclasses import dataclass
from pathlib import Path

from . import git, navigation, selection


class RemovalError(RuntimeError):
    """A requested worktree cannot be removed safely."""


@dataclass(frozen=True, slots=True)
class Candidate:
    repository: git.Repository
    worktree: git.Worktree

    @property
    def display(self) -> str:
        reference = (
            f"branch={self.worktree.branch}"
            if self.worktree.branch is not None
            else f"detached={self.worktree.head}"
        )
        return f"project={self.repository.name}  {reference}  path={self.worktree.path}"


@dataclass(frozen=True, slots=True)
class Plan:
    common_dir: Path
    primary: Path
    path: Path
    branch: str
    head: str
    local_state: str
    warnings: tuple[str, ...]


def _registered(
    repositories: tuple[git.Repository, ...], path: Path
) -> tuple[git.Repository, git.Worktree] | None:
    for repository in repositories:
        for worktree in repository.worktrees:
            if worktree.path == path:
                return repository, worktree
    return None


def _requested_path(directory: Path, requested: Path) -> Path:
    requested = requested.expanduser()
    if not requested.is_absolute():
        requested = directory / requested
    return requested.resolve(strict=False)


def _choose_path(repositories: tuple[git.Repository, ...]) -> Path | None:
    candidates = tuple(
        Candidate(repository, worktree)
        for repository in repositories
        for worktree in repository.worktrees
        if not worktree.primary
    )
    if not candidates:
        raise RemovalError("No linked worktrees found in the selected scope.")
    selected = selection.choose(
        tuple(
            selection.Choice(candidate.display, candidate) for candidate in candidates
        ),
        command="rm",
    )
    return None if selected is None else selected.worktree.path


def _publication_warnings(
    repository: git.Repository, worktree: git.Worktree
) -> tuple[str, ...]:
    assert worktree.branch is not None
    warnings = []
    try:
        upstream = git.branch_upstream(repository.primary, worktree.branch)
        if upstream is None:
            warnings.append(
                f"No upstream is configured for branch {worktree.branch!r}."
            )
        else:
            ahead, behind = git.ahead_behind(worktree.path, upstream.tracking)
            if ahead and behind:
                warnings.append(
                    f"Branch has diverged from {upstream.tracking}: "
                    f"{ahead} commit(s) ahead and {behind} behind."
                )
            elif ahead:
                warnings.append(
                    f"Branch is {ahead} commit(s) ahead of {upstream.tracking}."
                )
            elif behind:
                warnings.append(
                    f"Branch is {behind} commit(s) behind {upstream.tracking}."
                )
    except git.GitError as exc:
        warnings.append(f"Could not compare HEAD with its configured upstream: {exc}")
    warnings.append("Publication has not been verified; no network query was made.")
    return tuple(warnings)


def _plan_for_path(directory: Path, path: Path, *, all_projects: bool) -> Plan:
    repositories = navigation._repositories(directory, all_projects=all_projects)
    found = _registered(repositories, path)
    if found is None:
        raise RemovalError(
            f"Path is not an exact registered linked worktree in the selected scope: {path}"
        )
    repository, worktree = found
    if worktree.primary:
        raise RemovalError(f"Refusing to remove the primary checkout: {path}")
    if worktree.locked:
        raise RemovalError(
            f"Worktree is locked; inspect it manually before removal: {path}"
        )
    if worktree.prunable:
        raise RemovalError(
            f"Worktree registration is prunable; use manual inspection instead: {path}"
        )
    if worktree.detached or worktree.branch is None:
        raise RemovalError(f"Refusing to remove a worktree with detached HEAD: {path}")

    status = git.worktree_status(repository, worktree)
    if status.state == "missing":
        raise RemovalError(
            f"Worktree path is missing; use manual inspection instead: {path}"
        )
    if status.state == "unknown":
        raise RemovalError(
            f"Worktree is inaccessible or unverifiable; use manual inspection instead: {path}"
        )
    validated = navigation._validated_path(repository, worktree)
    if validated is None or validated != path:
        raise RemovalError(
            f"Worktree is inaccessible or unverifiable; use manual inspection instead: {path}"
        )

    warnings = _publication_warnings(repository, worktree)
    actual_directory = directory.resolve(strict=True)
    if actual_directory == path or actual_directory.is_relative_to(path):
        raise RemovalError(
            f"Refusing to remove the worktree that contains the current directory: {path}"
        )
    if git.has_unverifiable_index_entries(path):
        raise RemovalError(
            "Worktree has assume-unchanged or skip-worktree index entries; "
            f"inspect it manually before removal: {path}"
        )
    if git.removal_has_changes(path):
        raise RemovalError(
            f"Worktree has staged, unstaged, or untracked changes: {path}"
        )
    if git.has_ignored_files(path):
        raise RemovalError(
            f"Worktree contains ignored files and will not be removed: {path}"
        )

    return Plan(
        common_dir=repository.common_dir,
        primary=repository.primary,
        path=path,
        branch=worktree.branch,
        head=worktree.head,
        local_state="clean",
        warnings=warnings,
    )


def prepare(
    directory: Path, requested: Path | None, *, all_projects: bool
) -> Plan | None:
    """Resolve a target in scope and return its confirmed-safe initial facts."""
    repositories = navigation._repositories(directory, all_projects=all_projects)
    if requested is None:
        path = _choose_path(repositories)
        if path is None:
            return None
    else:
        path = _requested_path(directory, requested)
    # Re-read the scoped registry after explicit resolution or interactive selection.
    return _plan_for_path(directory, path, all_projects=all_projects)


def execute(plan: Plan, directory: Path, *, all_projects: bool) -> None:
    """Revalidate a confirmed plan immediately before asking Git to remove it."""
    try:
        current = _plan_for_path(directory, plan.path, all_projects=all_projects)
    except (git.GitError, OSError, RemovalError) as exc:
        raise RemovalError(
            f"Worktree safety state changed after confirmation; refusing removal: {exc}"
        ) from exc
    if current != plan:
        raise RemovalError(
            "Worktree safety state changed after confirmation; refusing removal: "
            f"{plan.path}"
        )
    git.remove_worktree(current.primary, current.path)
