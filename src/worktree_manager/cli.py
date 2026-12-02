from pathlib import Path

import click

from . import git, navigation, selection, worktrees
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


@main.command("pr")
@click.argument("number", type=click.IntRange(min=1))
@click.option(
    "--remote",
    default="origin",
    show_default=True,
    metavar="NAME",
    help="Configured remote containing GitHub pull-request refs.",
)
def pr(number: int, remote: str) -> None:
    """Create a worktree for a GitHub pull request."""
    try:
        settings = Settings.from_env()
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot resolve worktree settings: {exc}") from exc
    try:
        result = worktrees.create_pull_request(
            Path.cwd(), settings, number, remote=remote
        )
    except (git.GitError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Branch: {result.branch}")
    click.echo(f"PR: {result.remote}#{result.number} ({result.sha})")
    click.echo(f"Path: {result.path}")


def _show_listing(repositories: tuple[worktrees.ListedRepository, ...]) -> None:
    linked_count = 0
    dirty_count = 0
    for listed_repo in repositories:
        click.echo(f"project={listed_repo.repository.name}")
        for listed in listed_repo.worktrees:
            tree = listed.worktree
            status = [listed.status.state]
            if tree.locked:
                status.append("locked")
            if tree.prunable:
                status.append("prunable")
            if listed.status.state == "dirty":
                dirty_count += 1
            if not tree.primary:
                linked_count += 1
            reference = (
                f"branch={tree.branch}"
                if tree.branch is not None
                else f"detached={tree.head}"
            )
            checkout = "primary" if tree.primary else "linked"
            click.echo(
                f"  {reference} | checkout={checkout} | "
                f"status={','.join(status)} | path={tree.path}"
            )
    click.echo(
        f"{len(repositories)} repositories | {linked_count} linked worktrees | "
        f"{dirty_count} dirty"
    )


@main.command("ls")
@click.option(
    "--all",
    "all_projects",
    is_flag=True,
    help="Ignore the current directory and list all discovered projects.",
)
def list_worktrees(all_projects: bool) -> None:
    """List worktrees for the current or all discovered repositories."""
    try:
        if all_projects:
            try:
                settings = Settings.from_env()
            except (OSError, RuntimeError) as exc:
                raise click.ClickException(
                    f"Cannot resolve worktree settings: {exc}"
                ) from exc
            repositories = worktrees.inspect_all(settings)
        else:
            repositories = worktrees.inspect_current(Path.cwd())
    except (git.GitError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    _show_listing(repositories)


@main.command("cd")
@click.option(
    "--all",
    "all_projects",
    is_flag=True,
    help="Ignore the current directory and select from all discovered projects.",
)
def change_directory(all_projects: bool) -> None:
    """Select a worktree and print its path for shell navigation.

    The Python command cannot change its parent shell; source shell/wt.zsh to make
    the public wt function change directory after a successful selection.
    """
    try:
        path = navigation.select_path(Path.cwd(), all_projects=all_projects)
    except (git.GitError, navigation.NavigationError, selection.SelectionError) as exc:
        raise click.ClickException(str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot resolve worktree settings: {exc}") from exc
    if path is None:
        raise click.exceptions.Exit(1)
    click.echo(str(path))
