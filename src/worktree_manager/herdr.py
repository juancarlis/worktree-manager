"""Thin, fail-closed integration with the Herdr worktree CLI."""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import git, navigation, selection

_TIMEOUT_SECONDS = 5


class HerdrError(RuntimeError):
    """Herdr state or a requested Herdr action could not be trusted."""


@dataclass(frozen=True, slots=True)
class Candidate:
    common_dir: Path
    path: Path
    display: str


def _diagnostic(stderr: bytes, returncode: int) -> str:
    message = os.fsdecode(stderr).strip()
    return message or f"Herdr exited with status {returncode}."


def _run(*args: str) -> bytes:
    try:
        result = subprocess.run(
            ["herdr", *args],
            capture_output=True,
            check=False,
            timeout=_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise HerdrError("Cannot run Herdr: executable not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise HerdrError(
            f"Herdr did not respond within {_TIMEOUT_SECONDS} seconds."
        ) from exc
    except OSError as exc:
        raise HerdrError(f"Cannot run Herdr: {exc.strerror}.") from exc
    if result.returncode:
        raise HerdrError(_diagnostic(result.stderr, result.returncode))
    return result.stdout


def _parse_inventory(data: bytes) -> dict[Path, str]:
    try:
        envelope = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HerdrError("Herdr returned invalid JSON.") from exc

    if not isinstance(envelope, dict):
        raise HerdrError("Herdr returned a malformed worktree inventory.")
    request_id = envelope.get("id")
    result = envelope.get("result")
    if (
        not isinstance(request_id, str)
        or not request_id
        or not isinstance(result, dict)
    ):
        raise HerdrError("Herdr returned a malformed worktree inventory.")
    if result.get("type") != "worktree_list" or not isinstance(
        result.get("source"), dict
    ):
        raise HerdrError("Herdr returned a malformed worktree inventory.")
    worktrees = result.get("worktrees")
    if not isinstance(worktrees, list):
        raise HerdrError("Herdr returned a malformed worktree inventory.")

    states: dict[Path, str] = {}
    for record in worktrees:
        if not isinstance(record, dict):
            raise HerdrError("Herdr returned a malformed worktree inventory.")
        raw_path = record.get("path")
        workspace_id = record.get("open_workspace_id")
        prunable = record.get("is_prunable")
        if (
            not isinstance(raw_path, str)
            or not raw_path
            or not isinstance(prunable, bool)
        ):
            raise HerdrError("Herdr returned a malformed worktree inventory.")
        if workspace_id is not None and (
            not isinstance(workspace_id, str) or not workspace_id
        ):
            raise HerdrError("Herdr returned a malformed worktree inventory.")
        path = Path(raw_path)
        if not path.is_absolute():
            raise HerdrError("Herdr returned a non-canonical worktree path.")
        if path in states:
            raise HerdrError("Herdr returned a duplicate worktree path.")
        # Herdr lists registrations whose paths no longer exist. Keep these
        # unknown without discarding the valid checkouts in the same response.
        if prunable:
            states[path] = "unknown"
            continue
        try:
            canonical = path.resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise HerdrError("Herdr returned an inaccessible worktree path.") from exc
        if canonical != path:
            raise HerdrError("Herdr returned a non-canonical worktree path.")
        states[path] = "available" if workspace_id is None else "open"
    return states


def inventory(repo: git.Repository) -> dict[Path, str]:
    """Return trusted Herdr state keyed by exact canonical checkout path."""
    data = _run("worktree", "list", "--cwd", str(repo.primary))
    return _parse_inventory(data)


def _candidate(repo: git.Repository, tree: git.Worktree, path: Path) -> Candidate:
    reference = (
        f"branch={tree.branch}" if tree.branch is not None else f"detached={tree.head}"
    )
    return Candidate(
        repo.common_dir,
        path,
        f"project={repo.name}  {reference}  path={path}",
    )


def _available_candidates(
    repositories: tuple[git.Repository, ...],
) -> tuple[Candidate, ...]:
    candidates = []
    for repo in repositories:
        states = inventory(repo)
        for tree in repo.worktrees:
            if tree.primary:
                continue
            path = navigation._validated_path(repo, tree)
            if path is not None and states.get(path) == "available":
                candidates.append(_candidate(repo, tree, path))
    return tuple(candidates)


def _revalidated_candidate(
    directory: Path, selected: Candidate, *, all_projects: bool
) -> tuple[git.Repository, Path]:
    repositories = navigation._repositories(directory, all_projects=all_projects)
    repo = next(
        (repo for repo in repositories if repo.common_dir == selected.common_dir), None
    )
    if repo is None:
        raise HerdrError("The selected checkout is no longer registered.")
    tree = next(
        (
            tree
            for tree in repo.worktrees
            if not tree.primary and tree.path == selected.path
        ),
        None,
    )
    if tree is None:
        raise HerdrError("The selected checkout is no longer registered.")
    path = navigation._validated_path(repo, tree)
    if path is None or path != selected.path:
        raise HerdrError("The selected checkout is no longer accessible.")

    state = inventory(repo).get(path, "unknown")
    if state == "open":
        raise HerdrError("The selected checkout is already open in Herdr.")
    if state != "available":
        raise HerdrError("The selected checkout is no longer available in Herdr.")
    return repo, path


def select_and_open(directory: Path, *, all_projects: bool = False) -> Path | None:
    """Select one available linked checkout, revalidate it, and ask Herdr to open it."""
    repositories = navigation._repositories(directory, all_projects=all_projects)
    candidates = _available_candidates(repositories)
    if not candidates:
        raise HerdrError("No available linked worktrees were reported by Herdr.")
    selected = selection.choose(
        tuple(
            selection.Choice(candidate.display, candidate) for candidate in candidates
        ),
        command="herdr open",
    )
    if selected is None:
        return None

    repo, path = _revalidated_candidate(directory, selected, all_projects=all_projects)
    _run(
        "worktree",
        "open",
        "--cwd",
        str(repo.primary),
        "--path",
        str(path),
    )
    return path
