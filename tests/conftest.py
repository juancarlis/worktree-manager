import os
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in tuple(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.removesuffix("\n")


@pytest.fixture
def init_repo():
    def init(path: Path, *, bare: bool = False) -> Path:
        path.mkdir(parents=True)
        if bare:
            git(path, "init", "--bare")
        else:
            git(path, "init", "--initial-branch=main")
            git(path, "config", "user.name", "Worktree Tests")
            git(path, "config", "user.email", "worktree-tests@example.invalid")
            git(path, "commit", "--allow-empty", "-m", "Initial commit")
        return path

    return init
