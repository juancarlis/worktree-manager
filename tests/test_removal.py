import errno
import fcntl
import os
import pty
import select
import shutil
import signal
import struct
import sys
import termios
import time
from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main


def make_fake_fzf(bin_dir: Path) -> Path:
    executable = bin_dir / "fzf"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "import sys\n"
        "data = sys.stdin.buffer.read()\n"
        "capture = os.environ.get('FAKE_FZF_CAPTURE')\n"
        "if capture:\n"
        "    with open(capture, 'wb') as stream:\n"
        "        stream.write(('\\n'.join(sys.argv[1:]) + '\\n').encode())\n"
        "        stream.write(data)\n"
        "if os.environ.get('FAKE_FZF_CANCEL'):\n"
        "    raise SystemExit(130)\n"
        "match = os.fsencode(os.environ.get('FAKE_FZF_MATCH', ''))\n"
        "records = [record for record in data.split(b'\\0') if record]\n"
        "selected = next((record for record in records if match in record), None)\n"
        "if selected is None:\n"
        "    raise SystemExit(2)\n"
        "sys.stdout.buffer.write(selected + b'\\0')\n"
    )
    executable.chmod(0o755)
    return executable


def run_rm_pty(
    cwd: Path,
    args: list[str],
    *,
    answer: bytes,
    env: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            os.chdir(cwd)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 160, 0, 0))
            child_env = os.environ.copy()
            if env:
                child_env.update(env)
            os.execve(
                sys.executable,
                [
                    sys.executable,
                    "-c",
                    "from worktree_manager.cli import main; main(prog_name='wt')",
                    *args,
                ],
                child_env,
            )
        finally:
            os._exit(125)

    output = bytearray()
    answered = closed = False
    deadline = time.monotonic() + 8
    try:
        while time.monotonic() < deadline:
            if not select.select([terminal], [], [], 0.1)[0]:
                continue
            try:
                chunk = os.read(terminal, 8192)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                closed = True
                break
            output.extend(chunk)
            if not answered and b"Remove this worktree? [y/N]:" in output:
                os.write(terminal, answer + b"\r")
                answered = True
    finally:
        if not closed:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        os.close(terminal)
        _, status = os.waitpid(pid, 0)

    assert answered, bytes(output[-2000:])
    return os.waitstatus_to_exitcode(status), bytes(output).replace(b"\r", b"")


def registered_paths(primary: Path) -> set[Path]:
    output = git(primary, "worktree", "list", "--porcelain")
    return {
        Path(line.removeprefix("worktree "))
        for line in output.splitlines()
        if line.startswith("worktree ")
    }


def add_linked(primary: Path, target: Path, branch: str) -> Path:
    git(primary, "worktree", "add", "-b", branch, str(target))
    return target


def test_rm_explicit_path_requires_tty_and_default_no_preserves_everything(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    linked = add_linked(primary, tmp_path / "linked worktree", "feature/keep")
    branch_sha = git(primary, "rev-parse", "refs/heads/feature/keep")
    monkeypatch.chdir(primary)

    non_tty = CliRunner().invoke(main, ["rm", str(linked)])

    assert non_tty.exit_code == 1
    assert non_tty.stdout == ""
    assert "Path: " + str(linked) in non_tty.stderr
    assert "Branch: feature/keep" in non_tty.stderr
    assert "Local state: clean" in non_tty.stderr
    assert "No upstream is configured" in non_tty.stderr
    assert (
        "Publication has not been verified; no network query was made."
        in non_tty.stderr
    )
    assert non_tty.stderr.endswith(
        "Error: Refusing removal without an interactive TTY.\n"
    )
    assert linked.is_dir()
    assert linked in registered_paths(primary)

    exit_code, output = run_rm_pty(primary, ["rm", str(linked)], answer=b"")

    assert exit_code == 1
    assert b"Remove this worktree? [y/N]:" in output
    assert b"Aborted; worktree was not removed." in output
    assert linked.is_dir()
    assert linked in registered_paths(primary)
    assert git(primary, "rev-parse", "refs/heads/feature/keep") == branch_sha


def test_rm_confirmed_clean_worktree_uses_git_and_preserves_branch(
    tmp_path: Path, init_repo
) -> None:
    primary = init_repo(tmp_path / "project")
    linked = add_linked(primary, tmp_path / "linked with spaces", "feature/remove")
    branch_sha = git(primary, "rev-parse", "refs/heads/feature/remove")

    exit_code, output = run_rm_pty(primary, ["rm", str(linked)], answer=b"y")

    assert exit_code == 0, output
    assert output.endswith(f"Removed worktree: {linked}\n".encode())
    assert not linked.exists()
    assert linked not in registered_paths(primary)
    assert git(primary, "rev-parse", "refs/heads/feature/remove") == branch_sha


def test_rm_selector_offers_only_linked_worktrees_and_respects_scope(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    code_dir = tmp_path / "code projects"
    primary = init_repo(code_dir / "alpha")
    selected = add_linked(primary, tmp_path / "selected checkout", "feature/selected")
    other = init_repo(code_dir / "beta")
    other_linked = add_linked(other, tmp_path / "other checkout", "feature/other")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    capture = tmp_path / "fzf records"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "WT_CODE_DIR": str(code_dir),
        "WT_WORKTREES_DIR": str(code_dir / "managed"),
        "FAKE_FZF_MATCH": "feature/selected",
        "FAKE_FZF_CAPTURE": str(capture),
    }

    exit_code, output = run_rm_pty(primary, ["rm"], answer=b"y", env=env)

    assert exit_code == 0, output
    offered = capture.read_bytes()
    assert b"--prompt=wt rm> " in offered
    assert os.fsencode(str(selected)) in offered
    assert os.fsencode(str(primary)) not in offered
    assert os.fsencode(str(other)) not in offered
    assert os.fsencode(str(other_linked)) not in offered
    assert not selected.exists()
    assert other_linked.is_dir()


def test_rm_explicit_path_must_be_exactly_registered_in_selected_scope(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    code_dir = tmp_path / "code"
    primary = init_repo(code_dir / "alpha")
    linked = add_linked(primary, tmp_path / "alpha linked", "alpha/topic")
    other = init_repo(code_dir / "beta")
    other_linked = add_linked(other, tmp_path / "beta linked", "beta/topic")
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(code_dir / "managed"))
    monkeypatch.chdir(primary)

    nested = CliRunner().invoke(main, ["rm", str(linked / "nested")])
    out_of_scope = CliRunner().invoke(main, ["rm", str(other_linked)])

    for result in (nested, out_of_scope):
        assert result.exit_code == 1
        assert result.stdout == ""
        assert (
            "is not an exact registered linked worktree in the selected scope"
            in result.stderr
        )
    assert linked.is_dir()
    assert other_linked.is_dir()

    exit_code, output = run_rm_pty(
        primary,
        ["rm", "--all", str(other_linked)],
        answer=b"y",
        env={
            "WT_CODE_DIR": str(code_dir),
            "WT_WORKTREES_DIR": str(code_dir / "managed"),
        },
    )
    assert exit_code == 0, output
    assert not other_linked.exists()
    assert linked.is_dir()


def test_rm_cancelled_fzf_does_nothing(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    linked = add_linked(primary, tmp_path / "linked", "feature/cancel")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FZF_CANCEL", "1")
    monkeypatch.chdir(primary)
    monkeypatch.setattr("worktree_manager.cli._stdin_is_tty", lambda: True)

    result = CliRunner().invoke(main, ["rm"])

    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")
    assert linked.is_dir()
    assert linked in registered_paths(primary)

    (bin_dir / "fzf").rename(bin_dir / "fzf-disabled")
    git_executable = shutil.which("git")
    assert git_executable is not None
    (bin_dir / "git").symlink_to(git_executable)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("FAKE_FZF_CANCEL")
    missing = CliRunner().invoke(main, ["rm"])
    assert missing.exit_code == 1
    assert missing.stdout == ""
    assert missing.stderr == "Error: fzf is required for 'wt rm'.\n"
    assert linked.is_dir()
    assert linked in registered_paths(primary)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("staged", "staged, unstaged, or untracked changes"),
        ("unstaged", "staged, unstaged, or untracked changes"),
        ("untracked", "staged, unstaged, or untracked changes"),
        ("ignored", "ignored files"),
        ("detached", "detached HEAD"),
        ("locked", "locked"),
    ],
)
def test_rm_blocks_protected_worktree_states(
    kind: str,
    expected: str,
    tmp_path: Path,
    init_repo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = init_repo(tmp_path / "project")
    if kind == "ignored":
        (primary / ".gitignore").write_text("ignored.cache\n")
        git(primary, "add", ".gitignore")
        git(primary, "commit", "-m", "Ignore cache")
    linked = tmp_path / "linked"
    if kind == "detached":
        git(primary, "worktree", "add", "--detach", str(linked))
    else:
        add_linked(primary, linked, "feature/protected")
    protected = linked / "protected.txt"
    if kind == "staged":
        protected.write_text("staged\n")
        git(linked, "add", "protected.txt")
    elif kind == "unstaged":
        tracked = linked / "tracked.txt"
        tracked.write_text("initial\n")
        git(linked, "add", "tracked.txt")
        git(linked, "commit", "-m", "Tracked file")
        tracked.write_text("changed\n")
        protected = tracked
    elif kind == "untracked":
        protected.write_text("untracked\n")
    elif kind == "ignored":
        protected = linked / "ignored.cache"
        protected.write_text("ignored\n")
    elif kind == "locked":
        git(primary, "worktree", "lock", str(linked))

    monkeypatch.chdir(primary)
    result = CliRunner().invoke(main, ["rm", str(linked)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert expected in result.stderr
    assert "Remove this worktree?" not in result.stderr
    assert linked.is_dir()
    assert linked in registered_paths(primary)
    if kind in {"staged", "unstaged", "untracked", "ignored"}:
        assert protected.exists()


def test_rm_does_not_launch_selection_without_an_interactive_stdin(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    linked = add_linked(primary, tmp_path / "linked", "feature/tty")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    capture = tmp_path / "fzf records"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FZF_CAPTURE", str(capture))
    monkeypatch.setenv("FAKE_FZF_CANCEL", "1")
    monkeypatch.chdir(primary)
    before = registered_paths(primary)

    result = CliRunner().invoke(main, ["rm"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: Refusing removal without an interactive TTY.\n"
    assert not capture.exists()
    assert linked.is_dir()
    assert registered_paths(primary) == before


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_rm_rejects_index_flags_that_can_hide_local_changes(
    flag: str, tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    (primary / "tracked.txt").write_text("committed\n")
    git(primary, "add", "tracked.txt")
    git(primary, "commit", "-m", "Track file")
    linked = add_linked(primary, tmp_path / "linked", "feature/hidden")
    git(linked, "update-index", flag, "tracked.txt")
    protected = linked / "tracked.txt"
    protected.write_text("local changes\n")
    assert git(linked, "status", "--porcelain=v1") == ""
    before = registered_paths(primary)
    head = git(linked, "rev-parse", "HEAD")
    monkeypatch.chdir(primary)
    monkeypatch.setattr("worktree_manager.cli._stdin_is_tty", lambda: True)

    result = CliRunner().invoke(main, ["rm", str(linked)], input="n\n")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "Error: Worktree has assume-unchanged or skip-worktree index entries; "
        f"inspect it manually before removal: {linked}\n"
    )
    assert protected.read_text() == "local changes\n"
    assert registered_paths(primary) == before
    assert git(linked, "rev-parse", "HEAD") == head


def test_rm_rejects_primary_current_and_stale_entries_with_distinct_diagnostics(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    current = add_linked(primary, tmp_path / "current", "feature/current")
    nested = current / "nested"
    nested.mkdir()
    stale = add_linked(primary, tmp_path / "stale", "feature/stale")
    stale.rename(tmp_path / "stale moved")

    monkeypatch.chdir(primary)
    primary_result = CliRunner().invoke(main, ["rm", str(primary)])
    monkeypatch.chdir(nested)
    current_result = CliRunner().invoke(main, ["rm", str(current)])
    monkeypatch.chdir(primary)
    stale_result = CliRunner().invoke(main, ["rm", str(stale)])

    assert "primary checkout" in primary_result.stderr
    assert "contains the current directory" in current_result.stderr
    assert "manual inspection" in stale_result.stderr
    assert any(
        word in stale_result.stderr for word in ("prunable", "missing", "inaccessible")
    )
    assert all(
        result.exit_code == 1
        for result in (primary_result, current_result, stale_result)
    )
    assert current.is_dir()
    assert stale in registered_paths(primary)


def test_rm_warns_for_ahead_and_missing_upstream_without_network_claims(
    tmp_path: Path, init_repo
) -> None:
    primary = init_repo(tmp_path / "project")
    ahead = add_linked(primary, tmp_path / "ahead", "feature/ahead")
    remote = init_repo(tmp_path / "remote.git", bare=True)
    git(primary, "remote", "add", "origin", str(remote))
    git(primary, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(primary, "config", "branch.feature/ahead.remote", "origin")
    git(primary, "config", "branch.feature/ahead.merge", "refs/heads/main")
    (ahead / "commit.txt").write_text("ahead\n")
    git(ahead, "add", "commit.txt")
    git(ahead, "commit", "-m", "Ahead commit")

    ahead_exit, ahead_output = run_rm_pty(primary, ["rm", str(ahead)], answer=b"")

    assert ahead_exit == 1
    assert b"1 commit(s) ahead of refs/remotes/origin/main" in ahead_output
    assert (
        b"Publication has not been verified; no network query was made." in ahead_output
    )
    assert b"published" not in ahead_output.lower()
    assert ahead.is_dir()

    missing = add_linked(primary, tmp_path / "missing upstream", "feature/no-upstream")
    missing_exit, missing_output = run_rm_pty(primary, ["rm", str(missing)], answer=b"")
    assert missing_exit == 1
    assert b"No upstream is configured" in missing_output
    assert (
        b"Publication has not been verified; no network query was made."
        in missing_output
    )
    assert missing.is_dir()


def test_rm_revalidates_after_confirmation_and_retains_git_remove_errors(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    changed = add_linked(primary, tmp_path / "changed", "feature/changed")
    monkeypatch.chdir(primary)
    monkeypatch.setattr("worktree_manager.cli._stdin_is_tty", lambda: True)

    def make_dirty() -> bool:
        (changed / "appeared.txt").write_text("concurrent change\n")
        return True

    monkeypatch.setattr("worktree_manager.cli._confirm_removal", make_dirty)
    result = CliRunner().invoke(main, ["rm", str(changed)])

    assert result.exit_code == 1
    assert "changed after confirmation" in result.stderr
    assert changed.is_dir()
    assert (changed / "appeared.txt").is_file()
    assert changed in registered_paths(primary)

    clean = add_linked(primary, tmp_path / "git rejects", "feature/git-rejects")
    monkeypatch.setattr("worktree_manager.cli._confirm_removal", lambda: True)

    def reject(*args, **kwargs):
        from worktree_manager import git as git_module

        raise git_module.GitError("fatal: synthetic worktree remove rejection")

    monkeypatch.setattr("worktree_manager.git.remove_worktree", reject)
    rejected = CliRunner().invoke(main, ["rm", str(clean)])

    assert rejected.exit_code == 1
    assert rejected.stderr.endswith(
        "Error: fatal: synthetic worktree remove rejection\n"
    )
    assert clean.is_dir()
    assert clean in registered_paths(primary)


def test_rm_rejects_git_routing_overrides(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = init_repo(tmp_path / "project")
    linked = add_linked(primary, tmp_path / "linked", "feature/override")
    monkeypatch.chdir(primary)
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "foreign-index"))

    result = CliRunner().invoke(main, ["rm", str(linked)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "Error: Unset Git checkout overrides before removing a worktree: "
        "GIT_INDEX_FILE.\n"
    )
    assert linked.is_dir()
