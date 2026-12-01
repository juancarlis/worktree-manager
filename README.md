# Worktree Manager

`wt` is a command-line tool in development for managing Git worktrees across local projects. The goal is to keep primary checkouts stable and use separate checkouts for features and pull request reviews.

**Available now:** `wt new` creates a worktree for a new or existing local branch. Use `wt --help` or `wt help` to see available commands. See [SPEC.md](SPEC.md) for the MVP contract and acceptance criteria.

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

The Git inventory is separate from Click. It uses the common Git directory to identify a repository and reads registered worktrees directly from Git, including entries outside the configured worktree directory. Global discovery scans direct children of the code directory, not nested repositories.

## Installation (planned)

From the project root after implementation:

```bash
./install.sh
```

The installer will use `uv tool install --python 3.13 .` and install the Zsh wrapper without editing shell configuration. Follow its printed PATH and `source` instructions. The Python CLI alone can be installed using the uv command above; shell navigation needs the wrapper.

Update with `./install.sh` or `uv tool install --python 3.13 --reinstall .` for the CLI alone. Remove the CLI with `uv tool uninstall worktree-manager`; remove the installed wrapper and its shell activation separately.

## Usage

Run these from the primary checkout, a linked worktree, or a subdirectory of either:

```bash
uv run wt new feature/example
uv run wt new fix/example --base origin/main
uv run wt new --help
```

If you're invoking the development CLI from a different project, point uv at this source project with `uv run --project /path/to/worktree-manager wt new feature/example`; Git discovery uses the shell's current directory.

`wt new` prints the branch, effective base and commit ID for new branches, and the new path. It doesn't switch directories, change the primary checkout, or set an upstream for a new branch. It reuses an existing local branch without resetting it; omit `--base` to reuse a branch. If the branch is already checked out, the command shows that path instead.

### Planned commands

| Command | Purpose |
| --- | --- |
| `wt pr 382` | Create a GitHub PR review worktree |
| `wt ls` | List current repository worktrees |
| `wt ls --all` | List all discovered projects |
| `wt cd --all` | Navigate interactively |
| `wt rm` | Remove a selected linked worktree safely |

## Configuration

Defaults: `WT_CODE_DIR=~/code`, `WT_WORKTREES_DIR=$WT_CODE_DIR/worktrees`. Override either via environment variables. Worktrees are placed under `<worktrees-dir>/<repository>/<branch-or-pr-name>`. Git is the source of truth; no project registry is required.

Managed creation requires the primary checkout to be a direct child of `WT_CODE_DIR`. A branch such as `feature/example` uses the directory name `feature-example`; existing directories and collisions are rejected. Unset Git checkout overrides such as `GIT_DIR` and `GIT_WORK_TREE` so the command can safely resolve the repository from the current directory.

New branches default to the primary checkout's upstream, even when `wt new` runs from a linked worktree. Without an upstream, the primary branch is used locally. If the primary checkout is detached, pass an explicit `--base <ref>`. Local branches, tags and commit IDs are resolved locally. A remote base fetches the selected branch before use; if that fetch fails, the command does not use a stale tracking ref. Remote bases use the standard `refs/remotes/` tracking namespace.

Planned removal will preserve branches and refuse unsafe operations. Worktrees share Git objects, refs, configuration and stash; external services, ports and caches are not automatically isolated. Tests must use temporary repositories rather than real work projects.
