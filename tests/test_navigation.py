import errno
import fcntl
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "shell" / "wt.zsh"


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
        "mode = os.environ.get('FAKE_FZF_MODE', 'select')\n"
        "if os.environ.get('FAKE_FZF_REQUIRE_CLEAN') and (\n"
        "    os.environ.get('FZF_DEFAULT_OPTS')\n"
        "    or os.environ.get('FZF_DEFAULT_OPTS_FILE')\n"
        "):\n"
        "    raise SystemExit(3)\n"
        "records = [record for record in data.split(b'\\0') if record]\n"
        "if mode == 'cancel':\n"
        "    raise SystemExit(130)\n"
        "if mode == 'foreign':\n"
        "    sys.stdout.buffer.write(b'not-an-offered-record\\0')\n"
        "    raise SystemExit(0)\n"
        "if mode == 'multi':\n"
        "    if records:\n"
        "        sys.stdout.buffer.write(records[0] + b'\\0' + records[0] + b'\\0')\n"
        "    raise SystemExit(0)\n"
        "match = os.fsencode(os.environ.get('FAKE_FZF_MATCH', ''))\n"
        "selected = next((record for record in records if match in record), None)\n"
        "if selected is None:\n"
        "    raise SystemExit(2)\n"
        "if mode == 'invalidate':\n"
        "    target = os.environ['FAKE_FZF_INVALIDATE']\n"
        "    os.rename(target, target + ' moved')\n"
        "sys.stdout.buffer.write(selected + b'\\0')\n"
    )
    executable.chmod(0o755)
    return executable


def cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    bin_dir = tmp_path / "test bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir


def make_wt_executable(bin_dir: Path) -> Path:
    executable = bin_dir / "wt"
    executable.write_text(
        f"#!{sys.executable}\nfrom worktree_manager.cli import main\nmain()\n"
    )
    executable.chmod(0o755)
    return executable


def run_zsh(script: str, env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is required for the real wrapper integration test")
    return subprocess.run(
        [zsh, "-f", "-c", script],
        env=env,
        capture_output=True,
        check=False,
    )


def test_real_fzf_renders_and_navigates_in_interactive_zsh(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    zsh = shutil.which("zsh")
    if not zsh or not shutil.which("fzf"):
        pytest.skip("real interactive navigation requires Zsh and fzf")
    primary = init_repo(tmp_path / "project")
    linked = tmp_path / "worktree with spaces"
    git(primary, "worktree", "add", "-b", "feature/pty", str(linked))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make_wt_executable(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TERM", "xterm")

    pid, terminal = pty.fork()
    if pid == 0:
        try:
            os.chdir(primary)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 140, 0, 0))
            os.execl(
                zsh,
                zsh,
                "-f",
                "-c",
                'source "$1"; wt cd; result=$?; '
                'printf "\\nWT_RESULT:%s:%s\\n" "$result" "$PWD"; exit "$result"',
                "wt-navigation-test",
                str(WRAPPER),
            )
        finally:
            os._exit(125)

    output = bytearray()
    queried = accepted = closed = False
    deadline = time.monotonic() + 5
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
            if not queried and b"wt cd>" in output:
                os.write(terminal, b"feature/pty")
                queried = True
            if queried and not accepted and b"1/2" in output:
                os.write(terminal, b"\r")
                accepted = True
    finally:
        if not closed:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        os.close(terminal)
        _, status = os.waitpid(pid, 0)

    assert queried and accepted, (
        f"fzf did not render the filtered result: {bytes(output[-1500:])!r}"
    )
    assert os.waitstatus_to_exitcode(status) == 0
    assert b"WT_RESULT:0:" + os.fsencode(linked) + b"\r\n" in output


def test_cd_scopes_to_current_repository_from_primary_linked_and_subdirectories(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = cli_env(monkeypatch, tmp_path)
    code_dir = tmp_path / "code projects"
    primary = init_repo(code_dir / "project one")
    linked = tmp_path / "manual checkout with spaces"
    git(primary, "worktree", "add", "-b", "feature/selected", str(linked))
    other = init_repo(code_dir / "other project")
    primary_subdir = primary / "nested"
    linked_subdir = linked / "nested"
    primary_subdir.mkdir()
    linked_subdir.mkdir()
    capture = tmp_path / "fzf input"
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(code_dir / "managed trees"))
    monkeypatch.setenv("FAKE_FZF_MATCH", "feature/selected")
    monkeypatch.setenv("FAKE_FZF_CAPTURE", str(capture))
    monkeypatch.setenv("FAKE_FZF_REQUIRE_CLEAN", "1")
    monkeypatch.setenv("FZF_DEFAULT_OPTS", "--filter=foreign --no-read0")
    monkeypatch.setenv("FZF_DEFAULT_OPTS_FILE", str(tmp_path / "fzf defaults"))

    for cwd in (primary, primary_subdir, linked, linked_subdir):
        monkeypatch.chdir(cwd)
        result = CliRunner().invoke(main, ["cd"])

        assert result.exit_code == 0, result.output
        assert result.stdout == f"{linked}\n"
        assert result.stderr == ""
        records = capture.read_bytes()
        assert b"--prompt=wt cd> \n" in records
        assert b"--read0\n" in records
        assert b"--print0\n" in records
        assert os.fsencode(str(primary)) in records
        assert os.fsencode(str(linked)) in records
        assert os.fsencode(str(other)) not in records
        assert b"\0" in records
    assert bin_dir.is_dir()


def test_cd_uses_global_inventory_outside_git_and_all_forces_global_scope(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_env(monkeypatch, tmp_path)
    code_dir = tmp_path / "code root"
    alpha = init_repo(code_dir / "alpha")
    beta = init_repo(code_dir / "beta project")
    external = tmp_path / "external beta checkout"
    git(beta, "worktree", "add", "-b", "beta/selected", str(external))
    outside = tmp_path / "outside git"
    outside.mkdir()
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(code_dir / "managed trees"))
    monkeypatch.setenv("FAKE_FZF_MATCH", "beta/selected")

    for cwd, args in ((outside, ["cd"]), (alpha, ["cd", "--all"])):
        monkeypatch.chdir(cwd)
        result = CliRunner().invoke(main, args)

        assert result.exit_code == 0, result.output
        assert result.stdout == f"{external}\n"
        assert result.stderr == ""


def test_cd_includes_only_accessible_canonical_checkouts(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_env(monkeypatch, tmp_path)
    primary = init_repo(tmp_path / "code" / "project")
    usable = tmp_path / "usable external"
    missing = tmp_path / "missing external"
    redirected = tmp_path / "redirected external"
    git(primary, "worktree", "add", "-b", "usable", str(usable))
    git(primary, "worktree", "add", "-b", "missing", str(missing))
    git(primary, "worktree", "add", "-b", "redirected", str(redirected))
    missing.rename(tmp_path / "moved missing")
    redirected.rename(tmp_path / "moved redirected")
    redirected.symlink_to(primary, target_is_directory=True)
    capture = tmp_path / "offered records"
    monkeypatch.setenv("FAKE_FZF_MATCH", "usable")
    monkeypatch.setenv("FAKE_FZF_CAPTURE", str(capture))
    monkeypatch.chdir(primary)

    result = CliRunner().invoke(main, ["cd"])

    assert result.exit_code == 0, result.output
    assert result.stdout == f"{usable}\n"
    offered = capture.read_bytes()
    assert os.fsencode(str(usable)) in offered
    assert os.fsencode(str(missing)) not in offered
    assert os.fsencode(str(redirected)) not in offered


def test_cd_revalidates_the_selected_checkout_after_fzf(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_env(monkeypatch, tmp_path)
    primary = init_repo(tmp_path / "project")
    selected = tmp_path / "selected checkout"
    git(primary, "worktree", "add", "-b", "selected", str(selected))
    monkeypatch.chdir(primary)
    monkeypatch.setenv("FAKE_FZF_MODE", "invalidate")
    monkeypatch.setenv("FAKE_FZF_MATCH", "branch=selected")
    monkeypatch.setenv("FAKE_FZF_INVALIDATE", str(selected))

    result = CliRunner().invoke(main, ["cd"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: The selected checkout is no longer accessible.\n"


@pytest.mark.parametrize("mode", ["foreign", "multi"])
def test_cd_rejects_untrusted_or_ambiguous_fzf_output(
    mode: str, tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_env(monkeypatch, tmp_path)
    primary = init_repo(tmp_path / "project")
    monkeypatch.chdir(primary)
    monkeypatch.setenv("FAKE_FZF_MODE", mode)

    result = CliRunner().invoke(main, ["cd"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: fzf returned an invalid selection.\n"


def test_cd_cancel_is_silent_and_missing_fzf_is_a_clear_error(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = cli_env(monkeypatch, tmp_path)
    primary = init_repo(tmp_path / "project")
    monkeypatch.chdir(primary)
    monkeypatch.setenv("FAKE_FZF_MODE", "cancel")

    cancelled = CliRunner().invoke(main, ["cd"])

    assert (cancelled.exit_code, cancelled.stdout, cancelled.stderr) == (1, "", "")

    (bin_dir / "fzf").rename(bin_dir / "fzf-disabled")
    git_executable = shutil.which("git")
    assert git_executable is not None
    (bin_dir / "git").symlink_to(git_executable)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("FAKE_FZF_MODE")
    missing = CliRunner().invoke(main, ["cd"])

    assert missing.exit_code == 1
    assert missing.stdout == ""
    assert missing.stderr == "Error: fzf is required for 'wt cd'.\n"


def test_cd_does_not_fallback_from_a_broken_git_checkout(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_env(monkeypatch, tmp_path)
    code_dir = tmp_path / "code"
    init_repo(code_dir / "discoverable")
    broken = tmp_path / "broken checkout"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: /does/not/exist\n")
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.chdir(broken)

    result = CliRunner().invoke(main, ["cd"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Error:" in result.stderr
    assert "discoverable" not in result.stderr


def test_zsh_wrapper_changes_the_real_shell_directory_and_preserves_newlines(
    tmp_path: Path, init_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "wrapper bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    make_wt_executable(bin_dir)
    primary = init_repo(tmp_path / "code" / "project")
    target = tmp_path / "checkout with spaces\nand newline"
    git(primary, "worktree", "add", "-b", "selected", str(target))
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
            "WRAPPER": str(WRAPPER),
            "START": str(primary),
            "FAKE_FZF_MATCH": "selected",
        }
    )

    result = run_zsh(
        'source "$WRAPPER"; builtin cd -- "$START"; '
        'wt cd; rc=$?; print -rn -- "$rc"$\'\\0\'"$PWD"',
        env,
    )

    assert result.returncode == 0
    assert result.stdout == b"0\0" + os.fsencode(target)
    assert result.stderr == b""


def test_zsh_wrapper_cancel_keeps_cwd_and_delegates_help(
    tmp_path: Path, init_repo
) -> None:
    bin_dir = tmp_path / "wrapper bin"
    bin_dir.mkdir()
    make_fake_fzf(bin_dir)
    make_wt_executable(bin_dir)
    primary = init_repo(tmp_path / "project")
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
            "WRAPPER": str(WRAPPER),
            "START": str(primary),
            "FAKE_FZF_MODE": "cancel",
        }
    )

    cancelled = run_zsh(
        'source "$WRAPPER"; builtin cd -- "$START"; '
        'wt cd; rc=$?; print -rn -- "$rc"$\'\\0\'"$PWD"',
        env,
    )

    assert cancelled.returncode == 0
    assert cancelled.stdout == b"1\0" + os.fsencode(primary)
    assert cancelled.stderr == b""

    for args in ("cd --help", "cd --all --help", "ls --help"):
        helped = run_zsh(f'source "$WRAPPER"; wt {args}', env)
        assert helped.returncode == 0
        assert b"Usage: wt " in helped.stdout
        assert b"--help" in helped.stdout
        assert helped.stderr == b""

    (bin_dir / "fzf").rename(bin_dir / "fzf-disabled")
    git_executable = shutil.which("git")
    assert git_executable is not None
    (bin_dir / "git").symlink_to(git_executable)
    missing_env = env | {"PATH": str(bin_dir)}
    missing_env.pop("FAKE_FZF_MODE")
    missing = run_zsh(
        'source "$WRAPPER"; builtin cd -- "$START"; '
        'wt cd; rc=$?; print -rn -- "$rc"$\'\\0\'"$PWD"',
        missing_env,
    )

    assert missing.returncode == 0
    assert missing.stdout == b"1\0" + os.fsencode(primary)
    assert missing.stderr == b"Error: fzf is required for 'wt cd'.\n"
