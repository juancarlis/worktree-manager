from pathlib import Path

import click

from . import git, worktrees
from .settings import Settings


@click.group("wt")
def main() -> None:
    """Manage Git worktrees across local projects."""


@main.command("help")
@click.pass_context
def show_help(ctx: click.Context) -> None:
    """Show this help message."""
    click.echo(ctx.find_root().get_help())


@main.command("new")
@click.argument("branch")
@click.option(
    "--base",
    metavar="REF",
    help="Start a new branch at this ref instead of the primary checkout's branch or upstream.",
)
def new(branch: str, base: str | None) -> None:
    """Create a worktree for a new or existing local branch."""
    try:
        settings = Settings.from_env()
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot resolve worktree settings: {exc}") from exc
    try:
        result = worktrees.create(Path.cwd(), settings, branch, base=base)
    except git.InvalidBranch as exc:
        raise click.BadParameter(str(exc), param_hint="BRANCH") from exc
    except git.InvalidBase as exc:
        raise click.BadParameter(str(exc), param_hint="--base") from exc
    except worktrees.ExistingBranchWithBase as exc:
        raise click.UsageError(str(exc)) from exc
    except (git.GitError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(
        f"Branch: {result.branch}" + (" (reused)" if result.base is None else "")
    )
    if result.base is not None:
        label = ", local" if result.base.local else ""
        click.echo(f"Base: {result.base.reference} ({result.base.sha}{label})")
    click.echo(f"Path: {result.path}")
