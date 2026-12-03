import sys
from pathlib import Path

import click

from . import git, herdr, navigation, removal, selection, worktrees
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


def _show_listing(
    repositories: tuple[worktrees.ListedRepository, ...],
    herdr_states: dict[tuple[Path, Path], str] | None = None,
) -> None:
    linked_count = 0
    dirty_count = 0
    for listed_repo in repositories:
        repo = listed_repo.repository
        click.echo(f"project={repo.name}")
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
            herdr_status = ""
            if herdr_states is not None:
                herdr_status = f" | herdr={herdr_states.get((repo.common_dir, tree.path), 'unknown')}"
            click.echo(
                f"  {reference} | checkout={checkout} | "
                f"status={','.join(status)}{herdr_status} | path={tree.path}"
            )
    click.echo(
        f"{len(repositories)} repositories | {linked_count} linked worktrees | "
        f"{dirty_count} dirty"
    )


def _herdr_listing_states(
    repositories: tuple[worktrees.ListedRepository, ...],
) -> dict[tuple[Path, Path], str]:
    states: dict[tuple[Path, Path], str] = {}
    for listed_repo in repositories:
        repo = listed_repo.repository
        try:
            inventory = herdr.inventory(repo)
        except herdr.HerdrError as exc:
            click.echo(
                f"Herdr status unavailable for project={repo.name}: {exc}", err=True
            )
            continue
        for listed in listed_repo.worktrees:
            tree = listed.worktree
            path = navigation._validated_path(repo, tree)
            if path is not None:
                states[(repo.common_dir, tree.path)] = inventory.get(path, "unknown")
    return states


@main.command("ls")
@click.option(
    "--all",
    "all_projects",
    is_flag=True,
    help="Ignore the current directory and list all discovered projects.",
)
@click.option(
    "--herdr",
    "show_herdr",
    is_flag=True,
    help="Show open, available, or unknown state from the current Herdr session.",
)
def list_worktrees(all_projects: bool, show_herdr: bool) -> None:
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
    states = _herdr_listing_states(repositories) if show_herdr else None
    _show_listing(repositories, states)


@main.group("herdr")
def herdr_commands() -> None:
    """Integrate registered worktrees with the current Herdr session."""


@herdr_commands.command("open")
@click.option(
    "--all",
    "all_projects",
    is_flag=True,
    help="Ignore the current directory and select from all discovered projects.",
)
def open_in_herdr(all_projects: bool) -> None:
    """Select an available linked worktree and open it in Herdr."""
    try:
        path = herdr.select_and_open(Path.cwd(), all_projects=all_projects)
    except (git.GitError, herdr.HerdrError, selection.SelectionError) as exc:
        raise click.ClickException(str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot resolve worktree settings: {exc}") from exc
    if path is None:
        raise click.exceptions.Exit(1)
    click.echo(f"Opened Herdr worktree: {path}")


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


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def _confirm_removal() -> bool:
    return click.confirm("Remove this worktree?", default=False, err=True)


def _show_removal_plan(plan: removal.Plan) -> None:
    click.echo(f"Path: {plan.path}", err=True)
    click.echo(f"Branch: {plan.branch}", err=True)
    click.echo(f"Local state: {plan.local_state}", err=True)
    click.echo("Warnings:", err=True)
    for warning in plan.warnings:
        click.echo(f"  - {warning}", err=True)


@main.command("rm")
@click.argument("path", required=False, type=click.Path(path_type=Path))
@click.option(
    "--all",
    "all_projects",
    is_flag=True,
    help="Ignore the current directory and select from all discovered projects.",
)
def remove_worktree(path: Path | None, all_projects: bool) -> None:
    """Remove a linked worktree after safety checks and confirmation.

    Without PATH, select a linked worktree with fzf. Git preserves the local
    branch.
    """
    if path is None and not _stdin_is_tty():
        raise click.ClickException("Refusing removal without an interactive TTY.")
    try:
        git.require_removal_context()
        plan = removal.prepare(Path.cwd(), path, all_projects=all_projects)
    except (git.GitError, removal.RemovalError, selection.SelectionError) as exc:
        raise click.ClickException(str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot resolve worktree settings: {exc}") from exc
    if plan is None:
        return

    _show_removal_plan(plan)
    if not _stdin_is_tty():
        raise click.ClickException("Refusing removal without an interactive TTY.")
    if not _confirm_removal():
        click.echo("Aborted; worktree was not removed.", err=True)
        raise click.exceptions.Exit(1)

    try:
        removal.execute(plan, Path.cwd(), all_projects=all_projects)
    except (git.GitError, OSError, removal.RemovalError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Removed worktree: {plan.path}")
