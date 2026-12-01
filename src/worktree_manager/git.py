"""Read-only inventory backed by Git's registered worktrees."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    """Git could not provide a repository inventory."""


@dataclass(frozen=True, slots=True)
class Worktree:
    path: Path
    branch: str | None
    head: str
    primary: bool
    detached: bool
    locked: bool
    prunable: bool


@dataclass(frozen=True, slots=True)
class Repository:
    name: str
    primary: Path
    common_dir: Path
    worktrees: tuple[Worktree, ...]


def _git(directory: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise GitError(f"Cannot run Git: {exc.strerror}") from exc
    if result.returncode:
        diagnostic = os.fsdecode(result.stderr).removesuffix("\n")
        raise GitError(
            diagnostic or f"git {args[0]} exited with status {result.returncode}."
        )
    return result.stdout


def _git_path(directory: Path, option: str) -> Path:
    data = _git(directory, "rev-parse", "--path-format=absolute", option)
    return Path(os.fsdecode(data.removesuffix(b"\n"))).resolve()


def _worktrees(directory: Path) -> tuple[Worktree, ...]:
    data = _git(directory, "worktree", "list", "--porcelain", "-z")
    worktrees = []
    for record in data.split(b"\0\0"):
        if not record:
            continue
        fields: dict[bytes, bytes] = {}
        for field in record.split(b"\0"):
            key, _, value = field.partition(b" ")
            fields[key] = value
        if b"bare" in fields:
            raise GitError("Bare repositories are not supported.")
        if not fields.get(b"worktree") or not fields.get(b"HEAD"):
            raise GitError("Git returned an incomplete worktree record.")
        branch = fields.get(b"branch")
        worktrees.append(
            Worktree(
                path=Path(os.fsdecode(fields[b"worktree"])),
                branch=os.fsdecode(branch.removeprefix(b"refs/heads/"))
                if branch
                else None,
                head=fields[b"HEAD"].decode("ascii"),
                primary=not worktrees,
                detached=b"detached" in fields,
                locked=b"locked" in fields,
                prunable=b"prunable" in fields,
            )
        )
    return tuple(worktrees)


def repository_at(directory: Path) -> Repository:
    """Return the inventory shared by the primary and all linked checkouts."""
    if _git(directory, "rev-parse", "--is-bare-repository") == b"true\n":
        raise GitError("Bare repositories are not supported.")
    checkout = _git_path(directory, "--show-toplevel")
    common_dir = _git_path(checkout, "--git-common-dir")
    worktrees = _worktrees(checkout)
    if not worktrees:
        raise GitError("Git returned no registered worktrees.")
    if not any(tree.path.resolve() == checkout for tree in worktrees):
        raise GitError(f"Checkout is not registered at its current path: {checkout}")
    primary = worktrees[0].path.resolve()
    return Repository(primary.name, primary, common_dir, worktrees)


def discover_repositories(
    code_dir: Path, worktrees_dir: Path
) -> tuple[Repository, ...]:
    """Find primary checkouts that are direct children of the code directory."""
    code_dir = code_dir.resolve()
    worktrees_dir = worktrees_dir.resolve()
    try:
        children = list(code_dir.iterdir())
    except FileNotFoundError:
        return ()

    repositories: dict[Path, Repository] = {}
    for child in children:
        checkout = child.resolve()
        if checkout.parent != code_dir or checkout == worktrees_dir:
            continue
        # Without this marker Git could walk up into an enclosing repository.
        marker = checkout / ".git"
        if not marker.exists() and not marker.is_symlink():
            continue
        repo = repository_at(checkout)
        if repo.primary == checkout:
            repositories[repo.common_dir] = repo
    return tuple(sorted(repositories.values(), key=lambda repo: repo.name))
