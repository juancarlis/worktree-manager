"""Resolve safe worktree navigation candidates and select one interactively."""

import stat
from dataclasses import dataclass
from pathlib import Path

from . import git, selection
from .settings import Settings


class NavigationError(RuntimeError):
    """No safe navigation result can be produced."""


@dataclass(frozen=True, slots=True)
class Destination:
    repository: git.Repository
    worktree: git.Worktree
    path: Path

    @property
    def display(self) -> str:
        reference = (
            f"branch={self.worktree.branch}"
            if self.worktree.branch is not None
            else f"detached={self.worktree.head}"
        )
        return f"project={self.repository.name}  {reference}  path={self.path}"


def _has_repository_marker(directory: Path) -> bool:
    for candidate in (directory, *directory.parents):
        marker = candidate / ".git"
        try:
            if marker.exists() or marker.is_symlink():
                return True
            if (
                (candidate / "HEAD").is_file()
                and (candidate / "objects").is_dir()
                and (candidate / "refs").is_dir()
            ):
                return True
        except OSError:
            return True
    return False


def _repositories(directory: Path, *, all_projects: bool) -> tuple[git.Repository, ...]:
    if not all_projects:
        try:
            return (git.repository_at(directory),)
        except git.GitError:
            # Git identity is authoritative. Markers are used only to avoid treating a
            # broken checkout or bare repository as an ordinary outside directory.
            if _has_repository_marker(directory):
                raise

    settings = Settings.from_env()
    return git.discover_repositories(settings.code_dir, settings.worktrees_dir)


def _validated_path(repo: git.Repository, tree: git.Worktree) -> Path | None:
    path = tree.path
    if not path.is_absolute():
        return None
    try:
        metadata = path.stat()
        if not stat.S_ISDIR(metadata.st_mode):
            return None
        if path.resolve(strict=True) != path:
            return None
        checkout = git._git_path(path, "--show-toplevel")
        common_dir = git._git_path(path, "--git-common-dir")
    except (git.GitError, OSError):
        return None
    if checkout != path or common_dir != repo.common_dir:
        return None
    return path


def _destinations(repositories: tuple[git.Repository, ...]) -> tuple[Destination, ...]:
    destinations = []
    seen: set[tuple[Path, Path]] = set()
    for repo in repositories:
        for tree in repo.worktrees:
            path = _validated_path(repo, tree)
            if path is None:
                continue
            identity = (repo.common_dir, path)
            if identity in seen:
                continue
            seen.add(identity)
            destinations.append(Destination(repo, tree, path))
    return tuple(destinations)


def select_path(directory: Path, *, all_projects: bool = False) -> Path | None:
    """Select and revalidate an accessible checkout, or return None on cancellation."""
    destinations = _destinations(_repositories(directory, all_projects=all_projects))
    if not destinations:
        raise NavigationError("No accessible worktree checkouts found.")
    selected = selection.choose(
        tuple(selection.Choice(item.display, item) for item in destinations)
    )
    if selected is None:
        return None
    path = _validated_path(selected.repository, selected.worktree)
    if path is None or path != selected.path:
        raise NavigationError("The selected checkout is no longer accessible.")
    return path
