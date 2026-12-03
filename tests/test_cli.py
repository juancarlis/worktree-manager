import pytest
from click.testing import CliRunner

from worktree_manager.cli import main


@pytest.mark.parametrize("args", [["--help"], ["help"]])
def test_help_aliases(args: list[str]) -> None:
    runner = CliRunner()
    result = runner.invoke(main, args)
    assert result.exit_code == 0
    assert result.stdout == runner.invoke(main, ["--help"]).stdout
    assert "Manage Git worktrees across local projects." in result.stdout
    assert "Create a worktree for a new or existing local branch." in result.stdout
    assert "Create a worktree for a GitHub pull request." in result.stdout
    assert (
        "List worktrees for the current or all discovered repositories."
        in result.stdout
    )
    assert "Select a worktree and print its path for shell navigation." in result.stdout
    assert (
        "Remove a linked worktree after safety checks and confirmation."
        in result.stdout
    )
    assert (
        "Integrate registered worktrees with the current Herdr session."
        in result.stdout
    )
    assert result.stderr == ""


def test_new_help_documents_base() -> None:
    result = CliRunner().invoke(main, ["new", "--help"])
    assert result.exit_code == 0
    assert "Usage: wt new [OPTIONS] BRANCH" in result.stdout
    assert "--base REF" in result.stdout
    assert "Start a new branch at this ref" in result.stdout
    assert result.stderr == ""


def test_pr_help_documents_remote() -> None:
    result = CliRunner().invoke(main, ["pr", "--help"])
    assert result.exit_code == 0
    assert "Usage: wt pr [OPTIONS] NUMBER" in result.stdout
    assert "--remote NAME" in result.stdout
    assert "Configured remote containing GitHub pull-request refs." in result.stdout
    assert result.stderr == ""


def test_ls_help_documents_global_scope_and_optional_herdr_status() -> None:
    result = CliRunner().invoke(main, ["ls", "--help"])
    assert result.exit_code == 0
    assert result.stdout == (
        "Usage: wt ls [OPTIONS]\n"
        "\n"
        "  List worktrees for the current or all discovered repositories.\n"
        "\n"
        "Options:\n"
        "  --all    Ignore the current directory and list all discovered projects.\n"
        "  --herdr  Show open, available, or unknown state from the current Herdr\n"
        "           session.\n"
        "  --help   Show this message and exit.\n"
    )
    assert result.stderr == ""


def test_herdr_open_help_documents_linked_scope_and_global_selection() -> None:
    result = CliRunner().invoke(main, ["herdr", "open", "--help"])
    assert result.exit_code == 0
    assert result.stdout == (
        "Usage: wt herdr open [OPTIONS]\n"
        "\n"
        "  Select an available linked worktree and open it in Herdr.\n"
        "\n"
        "Options:\n"
        "  --all   Ignore the current directory and select from all discovered projects.\n"
        "  --help  Show this message and exit.\n"
    )
    assert result.stderr == ""


def test_cd_help_documents_global_scope_and_stdout_contract() -> None:
    result = CliRunner().invoke(main, ["cd", "--help"])
    assert result.exit_code == 0
    assert result.stdout == (
        "Usage: wt cd [OPTIONS]\n"
        "\n"
        "  Select a worktree and print its path for shell navigation.\n"
        "\n"
        "  The Python command cannot change its parent shell; source shell/wt.zsh to make\n"
        "  the public wt function change directory after a successful selection.\n"
        "\n"
        "Options:\n"
        "  --all   Ignore the current directory and select from all discovered projects.\n"
        "  --help  Show this message and exit.\n"
    )
    assert result.stderr == ""


def test_rm_help_documents_path_scope_and_confirmation() -> None:
    result = CliRunner().invoke(main, ["rm", "--help"])
    assert result.exit_code == 0
    assert result.stdout == (
        "Usage: wt rm [OPTIONS] [PATH]\n"
        "\n"
        "  Remove a linked worktree after safety checks and confirmation.\n"
        "\n"
        "  Without PATH, select a linked worktree with fzf. Git preserves the local\n"
        "  branch.\n"
        "\n"
        "Options:\n"
        "  --all   Ignore the current directory and select from all discovered projects.\n"
        "  --help  Show this message and exit.\n"
    )
    assert result.stderr == ""
