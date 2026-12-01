# Worktree Manager

`wt` is a command-line tool in development for managing Git worktrees across local projects. The goal is to keep primary checkouts stable and use separate checkouts for features and pull request reviews.

**Available now:** the `wt` development entry point (`wt --help` or `wt help`) and the internal, read-only Git inventory. The worktree commands below are still planned. See [SPEC.md](SPEC.md) for the MVP contract and acceptance criteria.

## Requirements

- Python 3.13+ (managed by uv; development baseline: 3.13)
- uv, Git 2.43+, Zsh (for shell navigation)
- fzf for interactive selection only
- Click for CLI parsing; pytest and Ruff for development

## Development

```bash
uv python install 3.13
uv sync --locked
uv run wt --help
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Tests use temporary Git repositories and do not need network access after dependency setup.

Use `uv add <package>` or `uv add --dev <package>` for dependencies. Commit `pyproject.toml`, `uv.lock` and `.python-version`, not `.venv`.

The Git inventory is separate from Click. It uses the common Git directory to identify a repository and reads registered worktrees directly from Git, including entries outside the configured worktree directory. Global discovery scans direct children of the code directory, not nested repositories. The next implementation step is `wt new`.

## Installation (planned)

From the project root after implementation:

```bash
./install.sh
```

The installer will use `uv tool install --python 3.13 .` and install the Zsh wrapper without editing shell configuration. Follow its printed PATH and `source` instructions. The Python CLI alone can be installed using the uv command above; shell navigation needs the wrapper.

Update with `./install.sh` or `uv tool install --python 3.13 --reinstall .` for the CLI alone. Remove the CLI with `uv tool uninstall worktree-manager`; remove the installed wrapper and its shell activation separately.

## Usage (planned)

| Command | Purpose |
| --- | --- |
| `wt new feature/example` | Create or reuse a feature branch |
| `wt new fix/example --base origin/main` | Create from an explicit base |
| `wt pr 382` | Create a GitHub PR review worktree |
| `wt ls` | List current repository worktrees |
| `wt ls --all` | List all discovered projects |
| `wt cd --all` | Navigate interactively |
| `wt rm` | Remove a selected linked worktree safely |

## Configuration

Defaults: `WT_CODE_DIR=~/code`, `WT_WORKTREES_DIR=$WT_CODE_DIR/worktrees`. Override either via environment variables. Worktrees are placed under `<worktrees-dir>/<repository>/<branch-or-pr-name>`. Git is the source of truth; no project registry is required.

New branches default to the primary checkout's branch upstream (fetched first), or its local branch if no upstream exists. An explicit `--base` overrides this for new branches. Existing branches are reused without resetting them.

Removal preserves branches and refuses unsafe operations. Worktrees share Git objects, refs, configuration and stash; external services, ports and caches are not automatically isolated. Tests must use temporary repositories rather than real work projects.
