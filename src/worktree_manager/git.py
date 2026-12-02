"""Git subprocesses and registered worktree inventory."""

import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    """A Git operation failed."""


class InvalidBranch(GitError):
    """The requested value is not a literal Git branch name."""


class InvalidBase(GitError):
    """The explicit base does not resolve to a commit."""


@dataclass(frozen=True, slots=True)
class RemoteRef:
    tracking: str
    remote: str
    source: str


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


def require_path_context() -> None:
    overrides = os.environ.keys() & {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_NAMESPACE",
        "GIT_QUARANTINE_PATH",
        "GIT_SHALLOW_FILE",
    }
    if overrides:
        names = ", ".join(sorted(overrides))
        raise GitError(
            f"Unset Git checkout overrides before creating a worktree: {names}."
        )


def require_removal_context() -> None:
    overrides = os.environ.keys() & {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_NAMESPACE",
        "GIT_QUARANTINE_PATH",
        "GIT_SHALLOW_FILE",
    }
    if overrides:
        names = ", ".join(sorted(overrides))
        raise GitError(
            f"Unset Git checkout overrides before removing a worktree: {names}."
        )


def validate_branch(directory: Path, branch: str) -> None:
    error = InvalidBranch(f"Invalid branch name: {branch!r}.")
    try:
        checked = _git(directory, "check-ref-format", "--branch", branch)
    except GitError as exc:
        raise error from exc
    # Git can expand @{-1} into the previous checkout; require a literal name.
    if checked != os.fsencode(branch) + b"\n":
        raise error


def branch_exists(directory: Path, ref: str) -> bool:
    output = _git(directory, "for-each-ref", "--format=%(refname)", "--", ref)
    return os.fsencode(ref) in output.split(b"\n")


def require_remote(directory: Path, remote: str) -> None:
    remotes = _git(directory, "remote").split(b"\n")
    if not remote or os.fsencode(remote) not in remotes:
        raise GitError(f"Remote {remote!r} is not configured.")


def _pr_ref(remote: str, number: int) -> str:
    # Hex encoding is reversible and collision-free for distinct configured names,
    # while keeping arbitrary valid remote names out of Git ref path syntax.
    encoded_remote = os.fsencode(remote).hex()
    return f"refs/wt/pr/{encoded_remote}/{number}"


def fetch_pr_head(directory: Path, remote: str, number: int) -> str:
    source = f"refs/pull/{number}/head"
    destination = _pr_ref(remote, number)
    output = _git(
        directory,
        "fetch",
        "--porcelain",
        "--verbose",
        "--no-tags",
        "--no-prune",
        "--no-prune-tags",
        "--no-recurse-submodules",
        "--no-write-fetch-head",
        "--refmap=",
        "--",
        remote,
        f"+{source}:{destination}",
    )
    expected = os.fsencode(destination)
    for line in output.splitlines():
        if len(line) < 3 or line[1:2] != b" ":
            continue
        status = line[:1]
        fields = line[2:].split(maxsplit=2)
        if len(fields) != 3 or fields[2] != expected:
            continue
        if status not in {b" ", b"+", b"*", b"="}:
            raise GitError(
                f"Git did not fetch pull request {number} into {destination}."
            )
        sha = fields[1].decode("ascii")
        return resolve_base(directory, sha)
    raise GitError(f"Git did not report the fetched commit for pull request {number}.")


def branch_upstream(directory: Path, branch: str) -> RemoteRef | None:
    ref = f"refs/heads/{branch}"
    output = _git(
        directory,
        "for-each-ref",
        "--format=%(refname)%09%(upstream)%09%(upstream:remotename)%09%(upstream:remoteref)",
        "--",
        ref,
    )
    for line in os.fsdecode(output).split("\n"):
        name, _, fields = line.partition("\t")
        if name == ref:
            tracking, remote, source = fields.split("\t")
            if tracking and remote:
                return RemoteRef(tracking, remote, source)
            break
    configured = _git(
        directory,
        "config",
        "--null",
        "--default",
        "",
        "--get",
        f"branch.{branch}.merge",
    )
    if configured != b"\0":
        raise GitError(f"Cannot resolve the configured upstream for branch {branch!r}.")
    return None


def remote_base(directory: Path, reference: str) -> RemoteRef | None:
    remote_namespace = "refs/remotes/"
    if reference.startswith("refs/") and not reference.startswith(remote_namespace):
        return None

    if reference.startswith(remote_namespace):
        candidates = (reference,)
    else:
        # Match Git's priority for ambiguous short refs, including a remote HEAD alias.
        candidates = (
            f"refs/{reference}",
            f"refs/tags/{reference}",
            f"refs/heads/{reference}",
            f"{remote_namespace}{reference}",
            f"{remote_namespace}{reference}/HEAD",
        )
    output = _git(
        directory, "for-each-ref", "--format=%(refname)%09%(symref)", "--", *candidates
    )
    refs = dict(line.split("\t", 1) for line in os.fsdecode(output).split("\n") if line)
    existing = next((candidate for candidate in candidates if candidate in refs), None)
    if existing and not existing.startswith(remote_namespace):
        return None
    tracking = existing or (
        reference
        if reference.startswith(remote_namespace)
        else f"{remote_namespace}{reference}"
    )
    tracking = refs.get(tracking) or tracking
    remotes = os.fsdecode(_git(directory, "remote")).split("\n")
    for remote in sorted(filter(None, remotes), key=len, reverse=True):
        prefix = f"{remote_namespace}{remote}/"
        if tracking.startswith(prefix) and tracking != prefix:
            return RemoteRef(
                tracking, remote, f"refs/heads/{tracking.removeprefix(prefix)}"
            )
    if existing or reference.startswith(remote_namespace):
        raise GitError(f"No configured remote for base reference {reference!r}.")
    return None


def fetch_base(directory: Path, base: RemoteRef) -> None:
    if not base.tracking.startswith("refs/remotes/") or not base.source.startswith(
        "refs/heads/"
    ):
        raise GitError(
            f"Cannot safely fetch upstream {base.tracking!r}; pass --base explicitly."
        )
    # Fetch the specific remote branch, so a stale tracking ref cannot hide a deleted
    # upstream. Do not honor ref mappings or pruning that can update unrelated refs.
    _git(
        directory,
        "fetch",
        "--no-tags",
        "--no-prune",
        "--no-prune-tags",
        "--no-recurse-submodules",
        "--no-write-fetch-head",
        "--refmap=",
        "--",
        base.remote,
        f"+{base.source}:{base.tracking}",
    )


def resolve_base(directory: Path, reference: str, *, explicit: bool = False) -> str:
    try:
        output = _git(
            directory,
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{reference}^{{commit}}",
        )
    except GitError as exc:
        if explicit:
            raise InvalidBase(f"Cannot resolve {reference!r} to a commit.") from exc
        raise GitError(f"Cannot resolve base {reference!r}: {exc}") from exc
    return output.decode("ascii").removesuffix("\n")


def add_worktree(
    directory: Path, target: Path, branch: str, *, base: str | None
) -> None:
    if base is None:
        _git(
            directory, "worktree", "add", "--no-guess-remote", "--", str(target), branch
        )
    else:
        _git(
            directory,
            "worktree",
            "add",
            "--no-track",
            "-b",
            branch,
            "--",
            str(target),
            base,
        )


def has_unverifiable_index_entries(directory: Path) -> bool:
    # Git's status can omit changes to assume-unchanged and skip-worktree entries.
    output = _git(directory, "ls-files", "--cached", "-v", "-z")
    return any(
        entry[:1] == b"S" or entry[:1].islower() for entry in output.split(b"\0")
    )


def removal_has_changes(directory: Path) -> bool:
    output = _git(
        directory,
        "--no-optional-locks",
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=normal",
        "--ignore-submodules=none",
    )
    return bool(output)


def has_ignored_files(directory: Path) -> bool:
    output = _git(
        directory,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "-z",
    )
    return bool(output)


def ahead_behind(directory: Path, upstream: str) -> tuple[int, int]:
    output = _git(
        directory,
        "rev-list",
        "--left-right",
        "--count",
        f"HEAD...{upstream}",
        "--",
    )
    fields = output.split()
    if len(fields) != 2:
        raise GitError("Git returned an invalid ahead/behind count.")
    try:
        return int(fields[0]), int(fields[1])
    except ValueError as exc:
        raise GitError("Git returned an invalid ahead/behind count.") from exc


def remove_worktree(directory: Path, target: Path) -> None:
    _git(directory, "worktree", "remove", "--", str(target))


@dataclass(frozen=True, slots=True)
class CheckoutStatus:
    state: str


def worktree_status(repo: Repository, tree: Worktree) -> CheckoutStatus:
    """Inspect a registered checkout without refreshing or writing its index."""
    try:
        metadata = tree.path.stat()
    except FileNotFoundError:
        return CheckoutStatus("missing")
    except OSError:
        return CheckoutStatus("unknown")
    if not stat.S_ISDIR(metadata.st_mode):
        return CheckoutStatus("unknown")

    try:
        # A stale registered path may now redirect to another checkout of this repo.
        if tree.path.resolve(strict=True) != tree.path:
            return CheckoutStatus("unknown")
        checkout = _git_path(tree.path, "--show-toplevel")
        common_dir = _git_path(tree.path, "--git-common-dir")
    except (GitError, OSError):
        return CheckoutStatus("unknown")
    if checkout != tree.path or common_dir != repo.common_dir:
        return CheckoutStatus("unknown")

    try:
        output = _git(
            tree.path,
            "--no-optional-locks",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
        )
    except GitError:
        return CheckoutStatus("unknown")
    return CheckoutStatus("dirty" if output else "clean")
