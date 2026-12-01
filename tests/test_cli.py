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
    assert "MVP commands are not available yet." in result.stdout
    assert result.stderr == ""
