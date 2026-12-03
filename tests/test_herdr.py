import json
import os
import shutil
import sys
from pathlib import Path

from click.testing import CliRunner
from conftest import git

from worktree_manager.cli import main


def _inventory(*entries: tuple[Path, str | None]) -> dict[str, object]:
    return {
        "id": "test-request",
        "result": {
            "source": {
                "repo_key": "fixture-repo",
                "repo_name": "fixture",
                "repo_root": str(entries[0][0]) if entries else "/fixture",
                "source_checkout_path": str(entries[0][0]) if entries else "/fixture",
            },
            "type": "worktree_list",
            "worktrees": [
                {
                    "path": str(path),
                    "is_prunable": not path.exists(),
                    **({"open_workspace_id": workspace_id} if workspace_id else {}),
                }
                for path, workspace_id in entries
            ],
        },
    }


def _install_fake_commands(
    tmp_path: Path,
    monkeypatch,
    responses: list[dict[str, object]],
    *,
    fzf_match: str | None = None,
    fzf_replace_with: Path | None = None,
) -> tuple[Path, Path]:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    state_path = tmp_path / "herdr-responses.json"
    herdr_log = tmp_path / "herdr-calls.jsonl"
    fzf_log = tmp_path / "fzf-calls.jsonl"
    state_path.write_text(json.dumps(responses))

    herdr_executable = bin_dir / "herdr"
    herdr_executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "state_path = pathlib.Path(os.environ['FAKE_HERDR_STATE'])\n"
        "log_path = pathlib.Path(os.environ['FAKE_HERDR_LOG'])\n"
        "with log_path.open('a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "responses = json.loads(state_path.read_text())\n"
        "if not responses:\n"
        "    print('unexpected Herdr call', file=sys.stderr)\n"
        "    raise SystemExit(97)\n"
        "response = responses.pop(0)\n"
        "state_path.write_text(json.dumps(responses))\n"
        "stdout = response.get('stdout', '')\n"
        "if not isinstance(stdout, str):\n"
        "    stdout = json.dumps(stdout)\n"
        "sys.stdout.write(stdout)\n"
        "sys.stderr.write(response.get('stderr', ''))\n"
        "raise SystemExit(response.get('returncode', 0))\n"
    )
    herdr_executable.chmod(0o755)

    fzf_executable = bin_dir / "fzf"
    fzf_executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, shutil, sys\n"
        "data = sys.stdin.buffer.read()\n"
        "log_path = pathlib.Path(os.environ['FAKE_FZF_LOG'])\n"
        "with log_path.open('a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "match = os.environ.get('FAKE_FZF_MATCH')\n"
        "if match is None:\n"
        "    raise SystemExit(130)\n"
        "records = [record for record in data.split(b'\\0') if record]\n"
        "selected = next((record for record in records if match.encode() in record), None)\n"
        "if selected is None:\n"
        "    raise SystemExit(1)\n"
        "replacement = os.environ.get('FAKE_FZF_REPLACE_WITH')\n"
        "if replacement is not None:\n"
        "    selected_path = pathlib.Path(match)\n"
        "    shutil.rmtree(selected_path)\n"
        "    selected_path.symlink_to(replacement, target_is_directory=True)\n"
        "sys.stdout.buffer.write(selected + b'\\0')\n"
    )
    fzf_executable.chmod(0o755)

    monkeypatch.setenv("FAKE_HERDR_STATE", str(state_path))
    monkeypatch.setenv("FAKE_HERDR_LOG", str(herdr_log))
    monkeypatch.setenv("FAKE_FZF_LOG", str(fzf_log))
    if fzf_match is None:
        monkeypatch.delenv("FAKE_FZF_MATCH", raising=False)
    else:
        monkeypatch.setenv("FAKE_FZF_MATCH", fzf_match)
    if fzf_replace_with is None:
        monkeypatch.delenv("FAKE_FZF_REPLACE_WITH", raising=False)
    else:
        monkeypatch.setenv("FAKE_FZF_REPLACE_WITH", str(fzf_replace_with))
    monkeypatch.setenv("PATH", os.pathsep.join((str(bin_dir), os.environ["PATH"])))
    return herdr_log, fzf_log


def _calls(path: Path) -> list[list[str]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_ls_herdr_all_reports_open_available_and_unknown_once_per_repository(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    code_dir = tmp_path / "code"
    worktrees_dir = code_dir / "trees"
    alpha = init_repo(code_dir / "alpha")
    beta = init_repo(code_dir / "beta")
    linked = tmp_path / "alpha-linked"
    stale = tmp_path / "alpha-stale"
    git(alpha, "worktree", "add", "-b", "feature", str(linked))
    git(alpha, "worktree", "add", "-b", "stale", str(stale))
    stale.rename(tmp_path / "alpha-moved")
    worktrees_dir.mkdir()
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(worktrees_dir))
    monkeypatch.chdir(tmp_path)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {
                "stdout": _inventory(
                    (alpha, "workspace-alpha"), (linked, None), (stale, None)
                )
            },
            {"stdout": _inventory()},
        ],
    )

    result = CliRunner().invoke(main, ["ls", "--all", "--herdr"])

    assert result.exit_code == 0
    assert result.stdout == (
        "project=alpha\n"
        f"  branch=main | checkout=primary | status=clean | herdr=open | path={alpha}\n"
        f"  branch=feature | checkout=linked | status=clean | herdr=available | path={linked}\n"
        f"  branch=stale | checkout=linked | status=missing,prunable | herdr=unknown | path={stale}\n"
        "project=beta\n"
        f"  branch=main | checkout=primary | status=clean | herdr=unknown | path={beta}\n"
        "2 repositories | 2 linked worktrees | 0 dirty\n"
    )
    assert result.stderr == ""
    assert _calls(herdr_log) == [
        ["worktree", "list", "--cwd", str(alpha)],
        ["worktree", "list", "--cwd", str(beta)],
    ]


def test_herdr_open_selects_available_linked_checkout_and_rechecks_before_open(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked checkout"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    nested = linked / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    registry_before = git(primary, "worktree", "list", "--porcelain")
    herdr_log, fzf_log = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {"stdout": _inventory((primary, "workspace-primary"), (linked, None))},
            {"stdout": _inventory((primary, "workspace-primary"), (linked, None))},
            {"stdout": {"id": "open-request", "result": {"opened": True}}},
        ],
        fzf_match=str(linked),
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 0
    assert result.stdout == f"Opened Herdr worktree: {linked}\n"
    assert result.stderr == ""
    assert _calls(herdr_log) == [
        ["worktree", "list", "--cwd", str(primary)],
        ["worktree", "list", "--cwd", str(primary)],
        ["worktree", "open", "--cwd", str(primary), "--path", str(linked)],
    ]
    assert len(_calls(fzf_log)) == 1
    assert git(primary, "worktree", "list", "--porcelain") == registry_before


def test_regular_listing_does_not_call_herdr_even_when_its_output_would_be_invalid(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path, monkeypatch, [{"stdout": "not json"}]
    )

    result = CliRunner().invoke(main, ["ls"])

    assert result.exit_code == 0
    assert result.stdout == (
        "project=project\n"
        f"  branch=main | checkout=primary | status=clean | path={primary}\n"
        "1 repositories | 0 linked worktrees | 0 dirty\n"
    )
    assert result.stderr == ""
    assert _calls(herdr_log) == []


def test_ls_herdr_keeps_listing_useful_when_inventory_is_invalid(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(linked)
    herdr_log, _ = _install_fake_commands(
        tmp_path, monkeypatch, [{"stdout": "not json"}]
    )

    result = CliRunner().invoke(main, ["ls", "--herdr"])

    assert result.exit_code == 0
    assert result.stdout == (
        "project=project\n"
        f"  branch=main | checkout=primary | status=clean | herdr=unknown | path={primary}\n"
        f"  branch=feature | checkout=linked | status=clean | herdr=unknown | path={linked}\n"
        "1 repositories | 1 linked worktrees | 0 dirty\n"
    )
    assert result.stderr == (
        "Herdr status unavailable for project=project: Herdr returned invalid JSON.\n"
    )
    assert _calls(herdr_log) == [["worktree", "list", "--cwd", str(primary)]]


def test_ls_herdr_treats_duplicate_canonical_entries_as_unknown(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [{"stdout": _inventory((primary, None), (primary, "workspace"))}],
    )

    result = CliRunner().invoke(main, ["ls", "--herdr"])

    assert result.exit_code == 0
    assert f"herdr=unknown | path={primary}" in result.stdout
    assert result.stderr == (
        "Herdr status unavailable for project=project: "
        "Herdr returned a duplicate worktree path.\n"
    )
    assert len(_calls(herdr_log)) == 1


def test_ls_herdr_reports_unknown_when_herdr_executable_is_missing(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    monkeypatch.chdir(primary)
    bin_dir = tmp_path / "git-only-bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(bin_dir))

    result = CliRunner().invoke(main, ["ls", "--herdr"])

    assert result.exit_code == 0
    assert f"herdr=unknown | path={primary}" in result.stdout
    assert result.stderr == (
        "Herdr status unavailable for project=project: "
        "Cannot run Herdr: executable not found.\n"
    )


def test_ls_herdr_rejects_malformed_request_id_type(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    monkeypatch.chdir(primary)
    malformed = _inventory((primary, None))
    malformed["id"] = 42
    herdr_log, _ = _install_fake_commands(
        tmp_path, monkeypatch, [{"stdout": malformed}]
    )

    result = CliRunner().invoke(main, ["ls", "--herdr"])

    assert result.exit_code == 0
    assert f"herdr=unknown | path={primary}" in result.stdout
    assert result.stderr == (
        "Herdr status unavailable for project=project: "
        "Herdr returned a malformed worktree inventory.\n"
    )
    assert len(_calls(herdr_log)) == 1


def test_herdr_open_rejects_unknown_inventory_without_running_fzf(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, fzf_log = _install_fake_commands(
        tmp_path, monkeypatch, [{"stdout": "not json"}], fzf_match=str(linked)
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: Herdr returned invalid JSON.\n"
    assert len(_calls(herdr_log)) == 1
    assert _calls(fzf_log) == []


def test_herdr_open_cancellation_has_no_open_side_effect(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, fzf_log = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [{"stdout": _inventory((primary, "workspace"), (linked, None))}],
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == ""
    assert _calls(herdr_log) == [["worktree", "list", "--cwd", str(primary)]]
    assert len(_calls(fzf_log)) == 1


def test_herdr_open_aborts_when_selected_checkout_becomes_open(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {"stdout": _inventory((primary, "workspace"), (linked, None))},
            {"stdout": _inventory((primary, "workspace"), (linked, "new-workspace"))},
        ],
        fzf_match=str(linked),
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: The selected checkout is already open in Herdr.\n"
    assert _calls(herdr_log) == [
        ["worktree", "list", "--cwd", str(primary)],
        ["worktree", "list", "--cwd", str(primary)],
    ]


def test_herdr_open_aborts_when_selected_checkout_becomes_unknown(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {"stdout": _inventory((primary, "workspace"), (linked, None))},
            {"stdout": _inventory((primary, "workspace"))},
        ],
        fzf_match=str(linked),
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "Error: The selected checkout is no longer available in Herdr.\n"
    )
    assert _calls(herdr_log) == [
        ["worktree", "list", "--cwd", str(primary)],
        ["worktree", "list", "--cwd", str(primary)],
    ]


def test_herdr_open_aborts_when_selected_checkout_path_is_replaced(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [{"stdout": _inventory((primary, "workspace"), (linked, None))}],
        fzf_match=str(linked),
        fzf_replace_with=primary,
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: The selected checkout is no longer accessible.\n"
    assert _calls(herdr_log) == [["worktree", "list", "--cwd", str(primary)]]


def test_herdr_open_surfaces_backend_failure_without_claiming_success(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    primary = init_repo(tmp_path / "code" / "project")
    linked = tmp_path / "linked"
    git(primary, "worktree", "add", "-b", "feature", str(linked))
    monkeypatch.chdir(primary)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {"stdout": _inventory((primary, "workspace"), (linked, None))},
            {"stdout": _inventory((primary, "workspace"), (linked, None))},
            {"returncode": 7, "stderr": "Herdr refused the open\n"},
        ],
        fzf_match=str(linked),
    )

    result = CliRunner().invoke(main, ["herdr", "open"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Error: Herdr refused the open\n"
    assert _calls(herdr_log)[-1] == [
        "worktree",
        "open",
        "--cwd",
        str(primary),
        "--path",
        str(linked),
    ]


def test_herdr_open_all_selects_from_discovered_projects(
    tmp_path: Path, init_repo, monkeypatch
) -> None:
    code_dir = tmp_path / "code"
    worktrees_dir = code_dir / "trees"
    alpha = init_repo(code_dir / "alpha")
    beta = init_repo(code_dir / "beta")
    linked = tmp_path / "beta-linked"
    git(beta, "worktree", "add", "-b", "feature", str(linked))
    worktrees_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("WT_CODE_DIR", str(code_dir))
    monkeypatch.setenv("WT_WORKTREES_DIR", str(worktrees_dir))
    monkeypatch.chdir(outside)
    herdr_log, _ = _install_fake_commands(
        tmp_path,
        monkeypatch,
        [
            {"stdout": _inventory((alpha, "alpha-workspace"))},
            {"stdout": _inventory((beta, "beta-workspace"), (linked, None))},
            {"stdout": _inventory((beta, "beta-workspace"), (linked, None))},
            {"stdout": {"id": "open-request", "result": {"opened": True}}},
        ],
        fzf_match=str(linked),
    )

    result = CliRunner().invoke(main, ["herdr", "open", "--all"])

    assert result.exit_code == 0
    assert result.stdout == f"Opened Herdr worktree: {linked}\n"
    assert result.stderr == ""
    assert _calls(herdr_log) == [
        ["worktree", "list", "--cwd", str(alpha)],
        ["worktree", "list", "--cwd", str(beta)],
        ["worktree", "list", "--cwd", str(beta)],
        ["worktree", "open", "--cwd", str(beta), "--path", str(linked)],
    ]
