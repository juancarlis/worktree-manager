import click


@click.group("wt")
def main() -> None:
    """Manage Git worktrees across local projects.

    MVP commands are not available yet.
    """


@main.command("help")
@click.pass_context
def show_help(ctx: click.Context) -> None:
    """Show this help message."""
    click.echo(ctx.find_root().get_help())
