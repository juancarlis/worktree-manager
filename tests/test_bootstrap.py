import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "bootstrap.sh"
CANONICAL_REPOSITORY = "https://github.com/juancarlis/worktree-manager.git"


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def write_installer(path: Path) -> None:
    path.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        "{\n"
        '  printf \'version=%s\\n\' "$(cat -- "${BASH_SOURCE[0]%/*}/fixture-version.txt")"\n'
        "  printf 'cwd=%s\\n' \"$PWD\"\n"
        "  printf 'argc=%s\\n' \"$#\"\n"
        "  printf 'source=%s\\n' \"${BASH_SOURCE[0]%/*}\"\n"
        '} >> "$BOOTSTRAP_INSTALL_CAPTURE"\n'
        'exit "${BOOTSTRAP_INSTALL_STATUS:-0}"\n'
    )
    path.chmod(0o755)


def commit_version(seed: Path, version: str, message: str) -> None:
    (seed / "fixture-version.txt").write_text(f"{version}\n")
    git(seed, "add", "fixture-version.txt")
    git(seed, "commit", "-m", message)


def make_remote(tmp_path: Path) -> Path:
    seed = tmp_path / "seed repository"
    seed.mkdir()
    git(seed, "init", "-b", "trunk")
    git(seed, "config", "user.name", "Bootstrap Test")
    git(seed, "config", "user.email", "bootstrap@example.invalid")
    write_installer(seed / "install.sh")
    (seed / "fixture-version.txt").write_text("trunk\n")
    git(seed, "add", "install.sh", "fixture-version.txt")
    git(seed, "commit", "-m", "trunk version")

    git(seed, "switch", "-c", "main")
    commit_version(seed, "main", "main version")

    git(seed, "switch", "-c", "tag-source")
    commit_version(seed, "annotated-tag", "tagged version")
    git(seed, "tag", "-a", "v1.2.3", "-m", "fixture release")

    git(seed, "switch", "main")
    git(seed, "switch", "-c", "v1.2.3")
    commit_version(seed, "same-named-branch", "branch named like tag")
    git(seed, "switch", "trunk")

    origin = tmp_path / "offline origin.git"
    git(tmp_path, "clone", "--bare", str(seed), str(origin))
    assert git(origin, "symbolic-ref", "HEAD") == "refs/heads/trunk"
    return origin


def make_environment(tmp_path: Path, origin: Path) -> tuple[dict[str, str], Path, Path]:
    command_dir = tmp_path / "fixture commands"
    command_dir.mkdir()
    uv = command_dir / "uv"
    uv.write_text("#!/bin/sh\nexit 0\n")
    uv.chmod(0o755)

    git_config = tmp_path / "git config"
    git_config.write_text(
        f'[url "{origin.as_uri()}"]\n\tinsteadOf = {CANONICAL_REPOSITORY}\n'
    )
    temp_root = tmp_path / "bootstrap temporary directories"
    temp_root.mkdir()
    capture = tmp_path / "installer calls"
    home = tmp_path / "home"
    home.mkdir()

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{command_dir}{os.pathsep}{env['PATH']}",
            "HOME": str(home),
            "TMPDIR": str(temp_root),
            "GIT_CONFIG_GLOBAL": str(git_config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
            "BOOTSTRAP_INSTALL_CAPTURE": str(capture),
        }
    )
    return env, temp_root, capture


def run_bootstrap(
    cwd: Path, env: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-s", "--", *args],
        cwd=cwd,
        env=env,
        input=BOOTSTRAP.read_text(),
        capture_output=True,
        text=True,
        check=False,
    )


def captured_calls(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    lines = path.read_text().splitlines()
    assert len(lines) % 4 == 0
    return [
        dict(line.split("=", 1) for line in lines[index : index + 4])
        for index in range(0, len(lines), 4)
    ]


def assert_cleaned(temp_root: Path, calls: list[dict[str, str]]) -> None:
    assert list(temp_root.iterdir()) == []
    for call in calls:
        assert not Path(call["source"]).exists()


def test_streamed_default_fetches_main_not_remote_head_and_cleans_up(
    tmp_path: Path,
) -> None:
    origin = make_remote(tmp_path)
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller with spaces"
    caller.mkdir()

    result = run_bootstrap(caller, env)

    calls = captured_calls(capture)
    assert result.returncode == 0, result.stderr
    assert calls == [
        {
            "version": "main",
            "cwd": str(caller),
            "argc": "0",
            "source": calls[0]["source"],
        }
    ]
    assert_cleaned(temp_root, calls)


def test_tag_fetches_exact_annotated_tag_not_same_named_branch(
    tmp_path: Path,
) -> None:
    origin = make_remote(tmp_path)
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller"
    caller.mkdir()

    result = run_bootstrap(caller, env, "--tag", "v1.2.3")

    calls = captured_calls(capture)
    assert result.returncode == 0, result.stderr
    assert calls[0]["version"] == "annotated-tag"
    assert calls[0]["argc"] == "0"
    assert_cleaned(temp_root, calls)


@pytest.mark.parametrize(
    "args",
    [
        ("--unknown",),
        ("--tag",),
        ("--tag", ""),
        ("--tag", "bad..tag"),
        ("--tag", "v1.2.3", "extra"),
    ],
)
def test_invalid_arguments_exit_two_before_creating_temporary_files(
    tmp_path: Path, args: tuple[str, ...]
) -> None:
    origin = tmp_path / "unused.git"
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller"
    caller.mkdir()

    result = run_bootstrap(caller, env, *args)

    assert result.returncode == 2
    assert "Usage:" in result.stderr
    assert not capture.exists()
    assert list(temp_root.iterdir()) == []


def test_help_exits_before_download(tmp_path: Path) -> None:
    origin = tmp_path / "unused.git"
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller"
    caller.mkdir()

    result = run_bootstrap(caller, env, "--help")

    assert result.returncode == 0
    assert "--tag NAME" in result.stdout
    assert result.stderr == ""
    assert not capture.exists()
    assert list(temp_root.iterdir()) == []


@pytest.mark.parametrize("failure", ["missing-ref", "network"])
def test_download_failures_do_not_install_and_clean_up(
    tmp_path: Path, failure: str
) -> None:
    origin = make_remote(tmp_path)
    configured_origin = origin if failure == "missing-ref" else tmp_path / "missing.git"
    env, temp_root, capture = make_environment(tmp_path, configured_origin)
    caller = tmp_path / "caller"
    caller.mkdir()
    args = ("--tag", "v9.9.9") if failure == "missing-ref" else ()

    result = run_bootstrap(caller, env, *args)

    assert result.returncode != 0
    assert "Could not download" in result.stderr
    assert not capture.exists()
    assert list(temp_root.iterdir()) == []


def test_installer_failure_status_is_preserved_and_temporary_checkout_is_removed(
    tmp_path: Path,
) -> None:
    origin = make_remote(tmp_path)
    env, temp_root, capture = make_environment(tmp_path, origin)
    env["BOOTSTRAP_INSTALL_STATUS"] = "37"
    caller = tmp_path / "caller"
    caller.mkdir()

    result = run_bootstrap(caller, env)

    calls = captured_calls(capture)
    assert result.returncode == 37
    assert len(calls) == 1
    assert_cleaned(temp_root, calls)


def test_repeated_runs_delegate_without_arguments_and_leave_caller_unchanged(
    tmp_path: Path,
) -> None:
    origin = make_remote(tmp_path)
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller"
    caller.mkdir()
    sentinel = caller / "keep.txt"
    sentinel.write_text("unchanged\n")

    first = run_bootstrap(caller, env)
    second = run_bootstrap(caller, env)

    calls = captured_calls(capture)
    assert first.returncode == second.returncode == 0
    assert [call["version"] for call in calls] == ["main", "main"]
    assert [call["cwd"] for call in calls] == [str(caller), str(caller)]
    assert [call["argc"] for call in calls] == ["0", "0"]
    assert sentinel.read_text() == "unchanged\n"
    assert_cleaned(temp_root, calls)


def test_git_routing_environment_cannot_redirect_temporary_repository(
    tmp_path: Path,
) -> None:
    origin = make_remote(tmp_path)
    env, temp_root, capture = make_environment(tmp_path, origin)
    caller = tmp_path / "caller"
    caller.mkdir()
    outside_git_dir = tmp_path / "must not be git dir"
    outside_work_tree = tmp_path / "must not be work tree"
    outside_work_tree.mkdir()
    sentinel = outside_work_tree / "keep.txt"
    sentinel.write_text("unchanged\n")
    hook_dir = tmp_path / "global hooks"
    hook_dir.mkdir()
    hook_capture = tmp_path / "hook must not run"
    post_checkout = hook_dir / "post-checkout"
    post_checkout.write_text(
        "#!/bin/sh\n"
        "printf 'unexpected hook execution\\n' > \"$BOOTSTRAP_HOOK_CAPTURE\"\n"
    )
    post_checkout.chmod(0o755)
    with Path(env["GIT_CONFIG_GLOBAL"]).open("a") as config:
        config.write(f"[core]\n\thooksPath = {hook_dir}\n")
    env.update(
        {
            "GIT_DIR": str(outside_git_dir),
            "GIT_WORK_TREE": str(outside_work_tree),
            "GIT_INDEX_FILE": str(tmp_path / "must not be index"),
            "GIT_COMMON_DIR": str(tmp_path / "must not be common dir"),
            "BOOTSTRAP_HOOK_CAPTURE": str(hook_capture),
        }
    )

    result = run_bootstrap(caller, env)

    calls = captured_calls(capture)
    assert result.returncode == 0, result.stderr
    assert not outside_git_dir.exists()
    assert not hook_capture.exists()
    assert sentinel.read_text() == "unchanged\n"
    assert sorted(path.name for path in outside_work_tree.iterdir()) == ["keep.txt"]
    assert_cleaned(temp_root, calls)
