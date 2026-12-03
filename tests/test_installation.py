import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"
WRAPPER = ROOT / "shell" / "wt.zsh"
MANAGED_MARKER = "# worktree-manager: managed-zsh-wrapper-v1"


def make_fake_uv(bin_dir: Path) -> Path:
    executable = bin_dir / "uv"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "from pathlib import Path\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "tool_dir = Path(os.environ['FAKE_UV_TOOL_DIR'])\n"
        "bin_path = Path(os.environ['FAKE_UV_BIN_DIR'])\n"
        "capture = Path(os.environ['FAKE_UV_CAPTURE'])\n"
        "if args == ['tool', 'dir']:\n"
        "    print(tool_dir)\n"
        "    raise SystemExit(0)\n"
        "if args == ['tool', 'dir', '--bin']:\n"
        "    print(bin_path)\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['tool', 'install']:\n"
        "    capture.parent.mkdir(parents=True, exist_ok=True)\n"
        "    with capture.open('ab') as stream:\n"
        "        stream.write(b'\\0'.join(os.fsencode(arg) for arg in args) + b'\\n')\n"
        "    version_capture = os.environ.get('FAKE_UV_VERSION_CAPTURE')\n"
        "    if version_capture:\n"
        "        source_marker = Path(args[-1]) / 'fixture-version.txt'\n"
        "        Path(version_capture).write_text(source_marker.read_text())\n"
        "    status = int(os.environ.get('FAKE_UV_INSTALL_STATUS', '0'))\n"
        "    if status:\n"
        "        print('synthetic uv install failure', file=sys.stderr)\n"
        "        raise SystemExit(status)\n"
        "    environment = tool_dir / 'worktree-manager'\n"
        "    (environment / 'bin').mkdir(parents=True, exist_ok=True)\n"
        "    (environment / 'pyvenv.cfg').write_text('managed by fake uv\\n')\n"
        "    (environment / 'uv-receipt.toml').write_text(\n"
        "        '[[tool.requirements]]\\nname = \\\"worktree-manager\\\"\\n'\n"
        "        '[[tool.entrypoints]]\\nname = \\\"wt\\\"\\n'\n"
        "    )\n"
        "    target = environment / 'bin' / 'wt'\n"
        "    target.write_text('#!/bin/sh\\nexit 0\\n')\n"
        "    target.chmod(0o755)\n"
        "    bin_path.mkdir(parents=True, exist_ok=True)\n"
        "    entrypoint = bin_path / 'wt'\n"
        "    if entrypoint.is_symlink() or entrypoint.exists():\n"
        "        entrypoint.unlink()\n"
        "    entrypoint.symlink_to(target)\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(f'unexpected fake uv arguments: {args!r}')\n"
    )
    executable.chmod(0o755)
    return executable


def base_env(tmp_path: Path) -> tuple[dict[str, str], Path, Path, Path]:
    fake_bin = tmp_path / "fake commands"
    fake_bin.mkdir()
    make_fake_uv(fake_bin)
    git = shutil.which("git")
    assert git is not None
    (fake_bin / "git").symlink_to(git)

    tool_dir = tmp_path / "uv tools with spaces"
    bin_dir = tmp_path / "uv bin $dollar ' quote"
    capture = tmp_path / "uv calls.bin"
    home = tmp_path / "home with spaces"
    data_home = tmp_path / "data home $dollar ' quote"
    home.mkdir()
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "HOME": str(home),
            "XDG_DATA_HOME": str(data_home),
            "FAKE_UV_TOOL_DIR": str(tool_dir),
            "FAKE_UV_BIN_DIR": str(bin_dir),
            "FAKE_UV_CAPTURE": str(capture),
        }
    )
    return env, tool_dir, bin_dir, capture


def run_installer(
    tmp_path: Path,
    env: dict[str, str],
    *args: str,
    installer: Path = INSTALLER,
) -> subprocess.CompletedProcess[str]:
    outside = tmp_path / "unrelated caller directory"
    outside.mkdir(exist_ok=True)
    return subprocess.run(
        [str(installer), *args],
        cwd=outside,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result


def make_update_checkout(tmp_path: Path) -> tuple[Path, Path, Path]:
    seed = tmp_path / "seed source with spaces"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    git(seed, "config", "user.name", "Installer Test")
    git(seed, "config", "user.email", "installer@example.invalid")
    shutil.copy2(INSTALLER, seed / "install.sh")
    wrapper_dir = seed / "shell"
    wrapper_dir.mkdir()
    shutil.copy2(WRAPPER, wrapper_dir / "wt.zsh")
    (seed / "fixture-version.txt").write_text("version 1\n")
    git(seed, "add", "install.sh", "shell/wt.zsh", "fixture-version.txt")
    git(seed, "commit", "-m", "fixture version 1")

    origin = tmp_path / "stable upstream mirror.git"
    git(tmp_path, "clone", "--mirror", str(seed), str(origin))
    checkout = tmp_path / "installed checkout with spaces"
    git(tmp_path, "clone", str(origin), str(checkout))
    git(checkout, "config", "user.name", "Installer Test")
    git(checkout, "config", "user.email", "installer@example.invalid")
    return seed, origin, checkout


def advance_update_upstream(seed: Path, origin: Path) -> str:
    (seed / "fixture-version.txt").write_text("version 2\n")
    with (seed / "shell" / "wt.zsh").open("a") as stream:
        stream.write("# fixture version 2\n")
    git(seed, "add", "fixture-version.txt", "shell/wt.zsh")
    git(seed, "commit", "-m", "fixture version 2")
    git(
        origin,
        "fetch",
        "--no-tags",
        str(seed),
        "refs/heads/main:refs/heads/main",
    )
    return git(seed, "rev-parse", "HEAD").stdout.strip()


def captured_calls(path: Path) -> list[list[str]]:
    if not path.exists():
        return []
    return [
        [os.fsdecode(argument) for argument in line.split(b"\0")]
        for line in path.read_bytes().splitlines()
    ]


def create_registered_tool(tool_dir: Path, bin_dir: Path) -> None:
    environment = tool_dir / "worktree-manager"
    executable = environment / "bin" / "wt"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    (environment / "pyvenv.cfg").write_text("managed by uv\n")
    (environment / "uv-receipt.toml").write_text(
        '[[tool.requirements]]\nname = "worktree-manager"\n'
        '[[tool.entrypoints]]\nname = "wt"\n'
    )
    bin_dir.mkdir(parents=True)
    (bin_dir / "wt").symlink_to(executable)


@pytest.mark.parametrize("through_symlink", [False, True])
def test_installs_from_unrelated_cwd_with_custom_paths_and_safe_instructions(
    tmp_path: Path, through_symlink: bool
) -> None:
    env, _tool_dir, bin_dir, capture = base_env(tmp_path)
    installer = INSTALLER
    if through_symlink:
        installer = tmp_path / "installer link"
        installer.symlink_to(INSTALLER)

    result = run_installer(tmp_path, env, installer=installer)

    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    assert result.returncode == 0, result.stderr
    assert captured_calls(capture) == [
        [
            "tool",
            "install",
            "--python",
            "3.13",
            "--reinstall",
            str(ROOT),
        ]
    ]
    assert wrapper.read_bytes() == WRAPPER.read_bytes()
    assert MANAGED_MARKER in wrapper.read_text()
    output_lines = [line.strip() for line in result.stdout.splitlines()]
    path_line = next(line for line in output_lines if line.startswith("export PATH="))
    source_line = next(line for line in output_lines if line.startswith("source "))
    assert shlex.split(path_line) == ["export", f"PATH={bin_dir}:$PATH"]
    assert shlex.split(source_line) == ["source", str(wrapper)]
    assert not (Path(env["HOME"]) / ".zshrc").exists()


def test_repeat_install_updates_only_managed_wrapper_and_skips_identical_copy(
    tmp_path: Path,
) -> None:
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    first = run_installer(tmp_path, env)
    assert first.returncode == 0, first.stderr
    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    first_stat = wrapper.stat()

    second = run_installer(tmp_path, env)
    assert second.returncode == 0, second.stderr
    assert wrapper.stat().st_ino == first_stat.st_ino
    assert wrapper.stat().st_mtime_ns == first_stat.st_mtime_ns

    wrapper.write_text(MANAGED_MARKER + "\n# old managed wrapper\n")
    third = run_installer(tmp_path, env)
    assert third.returncode == 0, third.stderr
    assert wrapper.read_bytes() == WRAPPER.read_bytes()
    assert len(captured_calls(capture)) == 3


@pytest.mark.parametrize(
    "kind", ["regular", "foreign-symlink", "dangling-symlink", "directory"]
)
def test_refuses_foreign_executable_conflicts_without_touching_them(
    tmp_path: Path, kind: str
) -> None:
    env, _tool_dir, bin_dir, capture = base_env(tmp_path)
    bin_dir.mkdir(parents=True)
    conflict = bin_dir / "wt"
    if kind == "regular":
        conflict.write_text("foreign executable\n")
    elif kind == "foreign-symlink":
        foreign = tmp_path / "foreign wt"
        foreign.write_text("foreign executable\n")
        conflict.symlink_to(foreign)
    elif kind == "dangling-symlink":
        conflict.symlink_to(tmp_path / "missing target")
    else:
        conflict.mkdir()
    before = conflict.lstat()
    link_target = os.readlink(conflict) if conflict.is_symlink() else None

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert "Refusing" in result.stderr and str(conflict) in result.stderr
    assert not capture.exists()
    assert conflict.lstat().st_ino == before.st_ino
    if link_target is not None:
        assert os.readlink(conflict) == link_target


@pytest.mark.parametrize(
    "kind", ["regular", "symlink", "dangling-symlink", "directory"]
)
def test_refuses_foreign_wrapper_conflicts_without_touching_them(
    tmp_path: Path, kind: str
) -> None:
    env, tool_dir, bin_dir, capture = base_env(tmp_path)
    create_registered_tool(tool_dir, bin_dir)
    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    wrapper.parent.mkdir(parents=True)
    if kind == "regular":
        wrapper.write_text("foreign wrapper\n")
    elif kind == "symlink":
        foreign = tmp_path / "foreign wrapper"
        foreign.write_text("foreign wrapper\n")
        wrapper.symlink_to(foreign)
    elif kind == "dangling-symlink":
        wrapper.symlink_to(tmp_path / "missing wrapper")
    else:
        wrapper.mkdir()
    before = wrapper.lstat()
    link_target = os.readlink(wrapper) if wrapper.is_symlink() else None

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert "Refusing" in result.stderr and str(wrapper) in result.stderr
    assert not capture.exists()
    assert wrapper.lstat().st_ino == before.st_ino
    if link_target is not None:
        assert os.readlink(wrapper) == link_target


def test_refuses_wrapper_path_with_symlink_component(tmp_path: Path) -> None:
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    real_data = tmp_path / "foreign data location"
    real_data.mkdir()
    sentinel = real_data / "keep.txt"
    sentinel.write_text("do not change\n")
    linked_data = tmp_path / "linked data"
    linked_data.symlink_to(real_data, target_is_directory=True)
    env["XDG_DATA_HOME"] = str(linked_data)

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert "path component is a symlink" in result.stderr
    assert sentinel.read_text() == "do not change\n"
    assert not capture.exists()
    assert not (real_data / "worktree-manager").exists()


def test_refuses_symlinked_wrapper_package_directory_before_uv_install(
    tmp_path: Path,
) -> None:
    env, _tool_dir, bin_dir, capture = base_env(tmp_path)
    data_home = Path(env["XDG_DATA_HOME"])
    data_home.mkdir()
    foreign = tmp_path / "foreign directory"
    foreign.mkdir()
    sentinel = foreign / "keep"
    sentinel.write_text("do not change\n")
    package_dir = data_home / "worktree-manager"
    package_dir.symlink_to(foreign, target_is_directory=True)

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.endswith(
        f"Error: Refusing wrapper location because a path component is a symlink: {package_dir}\n"
    )
    assert not capture.exists()
    assert not bin_dir.exists()
    assert package_dir.is_symlink()
    assert tuple(foreign.iterdir()) == (sentinel,)
    assert sentinel.read_text() == "do not change\n"


def test_refuses_unregistered_or_overlapping_tool_environment(tmp_path: Path) -> None:
    env, tool_dir, _bin_dir, capture = base_env(tmp_path)
    ambiguous = tool_dir / "worktree-manager"
    ambiguous.mkdir(parents=True)
    sentinel = ambiguous / "keep.txt"
    sentinel.write_text("do not change\n")

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert "registered uv tool" in result.stderr
    assert sentinel.read_text() == "do not change\n"
    assert not capture.exists()

    overlap = tmp_path / "overlap"
    env["FAKE_UV_TOOL_DIR"] = str(overlap)
    env["XDG_DATA_HOME"] = str(overlap / "worktree-manager" / "nested data")
    second = run_installer(tmp_path, env)
    assert second.returncode == 1
    assert "inside the uv tool environment" in second.stderr
    assert not capture.exists()


@pytest.mark.parametrize(
    ("missing", "message"),
    [("uv", "uv is required"), ("git", "Git is required")],
)
def test_missing_required_commands_fail_before_changes(
    tmp_path: Path, missing: str, message: str
) -> None:
    command_dir = tmp_path / "required commands"
    command_dir.mkdir()
    bash = shutil.which("bash")
    assert bash is not None
    (command_dir / "bash").symlink_to(bash)
    if missing != "uv":
        make_fake_uv(command_dir)
    if missing != "git":
        git = shutil.which("git")
        assert git is not None
        (command_dir / "git").symlink_to(git)
    env = {
        "PATH": str(command_dir),
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "FAKE_UV_TOOL_DIR": str(tmp_path / "tools"),
        "FAKE_UV_BIN_DIR": str(tmp_path / "bin"),
        "FAKE_UV_CAPTURE": str(tmp_path / "capture"),
    }

    result = run_installer(tmp_path, env)

    assert result.returncode == 1
    assert message in result.stderr
    assert not Path(env["FAKE_UV_CAPTURE"]).exists()
    assert not Path(env["XDG_DATA_HOME"]).exists()


def test_missing_optional_commands_are_informational(tmp_path: Path) -> None:
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    fake_bin = Path(env["PATH"].split(os.pathsep)[0])
    required = (
        "bash",
        "mkdir",
        "mktemp",
        "cmp",
        "cp",
        "mv",
        "ln",
        "rm",
        "chmod",
        "readlink",
        "grep",
    )
    for name in required:
        executable = shutil.which(name)
        assert executable is not None
        path = fake_bin / name
        if not path.exists():
            path.symlink_to(executable)
    env["PATH"] = str(fake_bin)

    result = run_installer(tmp_path, env)

    assert result.returncode == 0, result.stderr
    assert "fzf was not found" in result.stderr
    assert "Zsh was not found" in result.stderr
    assert captured_calls(capture)


def test_uv_failure_status_is_preserved_and_wrapper_is_not_created(
    tmp_path: Path,
) -> None:
    env, _tool_dir, _bin_dir, _capture = base_env(tmp_path)
    env["FAKE_UV_INSTALL_STATUS"] = "37"

    result = run_installer(tmp_path, env)

    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    assert result.returncode == 37
    assert "synthetic uv install failure" in result.stderr
    assert not wrapper.exists()


def test_update_fast_forwards_then_installs_updated_source_and_wrapper(
    tmp_path: Path,
) -> None:
    seed, origin, checkout = make_update_checkout(tmp_path)
    expected_head = advance_update_upstream(seed, origin)
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    version_capture = tmp_path / "installed source version"
    env["FAKE_UV_VERSION_CAPTURE"] = str(version_capture)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    assert result.returncode == 0, result.stderr
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == expected_head
    assert git(checkout, "rev-parse", "@{upstream}").stdout.strip() == expected_head
    assert version_capture.read_text() == "version 2\n"
    assert captured_calls(capture)[0][-1] == str(checkout)
    assert wrapper.read_bytes() == (checkout / "shell" / "wt.zsh").read_bytes()
    assert "fixture version 2" in wrapper.read_text()


def test_update_when_already_at_upstream_installs_current_source(
    tmp_path: Path,
) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    version_capture = tmp_path / "installed source version"
    env.update(
        {
            "FAKE_UV_VERSION_CAPTURE": str(version_capture),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 0, result.stderr
    assert version_capture.read_text() == "version 1\n"
    assert captured_calls(capture)[0][-1] == str(checkout)


def test_plain_install_does_not_fetch_or_update_checkout(tmp_path: Path) -> None:
    seed, origin, checkout = make_update_checkout(tmp_path)
    advance_update_upstream(seed, origin)
    original_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    version_capture = tmp_path / "installed source version"
    env["FAKE_UV_VERSION_CAPTURE"] = str(version_capture)

    result = run_installer(tmp_path, env, installer=checkout / "install.sh")

    assert result.returncode == 0, result.stderr
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == original_head
    assert version_capture.read_text() == "version 1\n"
    assert captured_calls(capture)[0][-1] == str(checkout)


@pytest.mark.parametrize("dirty_kind", ["tracked", "untracked"])
def test_update_refuses_dirty_checkout_including_untracked_files(
    tmp_path: Path, dirty_kind: str
) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    if dirty_kind == "tracked":
        (checkout / "fixture-version.txt").write_text("locally changed\n")
    else:
        (checkout / "untracked local file").write_text("keep me\n")
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "clean" in result.stderr.lower()
    assert not capture.exists()


def test_update_preserves_an_ignored_file_that_the_upstream_would_overwrite(
    tmp_path: Path,
) -> None:
    seed, origin, checkout = make_update_checkout(tmp_path)
    original_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    with (checkout / ".git/info/exclude").open("a") as stream:
        stream.write("\nlocal-settings\n")
    protected = checkout / "local-settings"
    protected.write_text("local configuration\n")
    assert git(checkout, "status", "--porcelain=v1").stdout == ""
    (seed / "local-settings").write_text("new upstream defaults\n")
    git(seed, "add", "local-settings")
    advance_update_upstream(seed, origin)
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "nothing was installed" in result.stderr
    assert protected.read_text() == "local configuration\n"
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == original_head
    assert not capture.exists()


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_update_refuses_index_flags_that_hide_local_edits(
    tmp_path: Path, flag: str
) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    protected = checkout / "fixture-version.txt"
    git(checkout, "update-index", flag, protected.name)
    protected.write_text("a hidden local edit\n")
    assert git(checkout, "status", "--porcelain=v1").stdout == ""
    original_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "assume-unchanged or skip-worktree" in result.stderr
    assert protected.read_text() == "a hidden local edit\n"
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == original_head
    assert not capture.exists()


def test_update_refuses_locally_ahead_checkout_without_installing(
    tmp_path: Path,
) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    (checkout / "local-only.txt").write_text("local commit\n")
    git(checkout, "add", "local-only.txt")
    git(checkout, "commit", "-m", "local ahead commit")
    local_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "upstream" in result.stderr.lower()
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == local_head
    assert not capture.exists()


def test_update_refuses_diverged_checkout_without_installing(tmp_path: Path) -> None:
    seed, origin, checkout = make_update_checkout(tmp_path)
    advance_update_upstream(seed, origin)
    (checkout / "local-only.txt").write_text("local commit\n")
    git(checkout, "add", "local-only.txt")
    git(checkout, "commit", "-m", "diverging local commit")
    local_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode != 0
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == local_head
    assert not capture.exists()


@pytest.mark.parametrize("checkout_state", ["detached", "no-upstream"])
def test_update_requires_attached_branch_with_upstream(
    tmp_path: Path, checkout_state: str
) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    if checkout_state == "detached":
        git(checkout, "checkout", "--detach")
        expected = "attached"
    else:
        git(checkout, "branch", "--unset-upstream")
        expected = "upstream"
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert expected in result.stderr.lower()
    assert not capture.exists()


def test_update_access_failure_stops_before_uv_install(tmp_path: Path) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    git(checkout, "remote", "set-url", "origin", str(tmp_path / "missing upstream.git"))
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode != 0
    assert not capture.exists()


def test_update_requires_installer_source_to_be_exact_git_root(tmp_path: Path) -> None:
    parent = tmp_path / "parent repository"
    nested = parent / "nested installer source"
    (nested / "shell").mkdir(parents=True)
    shutil.copy2(INSTALLER, nested / "install.sh")
    shutil.copy2(WRAPPER, nested / "shell" / "wt.zsh")
    git(parent, "init", "-b", "main")
    git(parent, "config", "user.name", "Installer Test")
    git(parent, "config", "user.email", "installer@example.invalid")
    git(parent, "add", ".")
    git(parent, "commit", "-m", "nested installer")
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    result = run_installer(tmp_path, env, "--update", installer=nested / "install.sh")

    assert result.returncode == 1
    assert "root" in result.stderr.lower()
    assert not capture.exists()


def test_update_rejects_git_context_override_before_install(tmp_path: Path) -> None:
    _seed, _origin, checkout = make_update_checkout(tmp_path)
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    env["GIT_INDEX_FILE"] = str(tmp_path / "redirected index")

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "GIT_INDEX_FILE" in result.stderr
    assert not capture.exists()


def test_update_preflights_wrapper_conflict_before_fast_forward(tmp_path: Path) -> None:
    seed, origin, checkout = make_update_checkout(tmp_path)
    advance_update_upstream(seed, origin)
    original_head = git(checkout, "rev-parse", "HEAD").stdout.strip()
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)
    wrapper = Path(env["XDG_DATA_HOME"]) / "worktree-manager" / "wt.zsh"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("foreign wrapper\n")

    result = run_installer(tmp_path, env, "--update", installer=checkout / "install.sh")

    assert result.returncode == 1
    assert "wrapper" in result.stderr.lower()
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == original_head
    assert wrapper.read_text() == "foreign wrapper\n"
    assert not capture.exists()


def test_help_and_invalid_arguments_exit_before_side_effects(tmp_path: Path) -> None:
    env, _tool_dir, _bin_dir, capture = base_env(tmp_path)

    help_result = run_installer(tmp_path, env, "--help")
    invalid_result = run_installer(tmp_path, env, "--not-an-option")

    assert help_result.returncode == 0
    assert "Usage:" in help_result.stdout
    assert help_result.stderr == ""
    assert invalid_result.returncode == 2
    assert "--not-an-option" in invalid_result.stderr
    assert "Usage:" in invalid_result.stderr
    assert not capture.exists()
    assert not Path(env["XDG_DATA_HOME"]).exists()
