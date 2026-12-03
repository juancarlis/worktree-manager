# Worktree Manager

`wt` is a command-line tool in development for managing Git worktrees across local projects. The goal is to keep primary checkouts stable and use separate checkouts for features and pull request reviews.

**Available now:** `wt new` creates a worktree for a new or existing local branch, `wt pr` creates a worktree for a GitHub pull request head, `wt ls [--all] [--herdr]` lists registered worktrees and optional Herdr session state, `wt herdr open [--all]` selects an available linked checkout to open in Herdr, `wt cd [--all]` selects a checkout for shell navigation, and `wt rm [<path>] [--all]` safely removes a linked worktree while preserving its branch. Use `wt --help` or `wt help` to see available commands. See [SPEC.md](SPEC.md) for the MVP contract and acceptance criteria.

## Requirements

- Bash, Git 2.43+, and [uv](https://docs.astral.sh/uv/) for installation
- `curl` only for the remote installation command shown below
- Python 3.13+ (installed or selected by uv; development baseline: 3.13)
- Zsh only for shell navigation with `wt cd`
- fzf only for interactive selection
- Herdr 0.9.3+ only for the opt-in Herdr listing and open commands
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

To exercise real directory changes during development, put the development entry point on `PATH` and source the wrapper for the current Zsh session only:

```zsh
export UV_PROJECT_ENVIRONMENT="$(mktemp -d)/venv"
uv sync --locked
export PATH="$UV_PROJECT_ENVIRONMENT/bin:$PATH"
source "$PWD/shell/wt.zsh"
wt cd --help
```

This does not edit `.zshrc` or any other dotfile. The environment and `source` command apply only to the current shell unless you choose to repeat them later.

Use `uv add <package>` or `uv add --dev <package>` for dependencies. Commit `pyproject.toml`, `uv.lock` and `.python-version`, not `.venv`.

The Git inventory is separate from Click. It uses the common Git directory to identify a repository and reads registered worktrees directly from Git, including entries outside the configured worktree directory. Global discovery scans direct children of the code directory, not nested repositories.

## Installation

### Remote installation

Install Git and `uv` first, then run:

```bash
curl -fsSL https://raw.githubusercontent.com/juancarlis/worktree-manager/main/bootstrap.sh | bash
```

The bootstrap fetches the exact `refs/heads/main` reference from the canonical GitHub repository into a temporary directory, checks out that commit, and runs the repository's existing `install.sh` without arguments. The bootstrap cleans up the temporary checkout on exit, including after an error or a catchable interruption. The installer continues to use `uv`; neither script uses `sudo`, installs system packages, edits dotfiles, or sources shell configuration.

Run the same command again to update or reinstall from the current `main`. To install the commit currently named by a specific tag instead, pass a tag name through Bash (replace the example version with a real published tag):

```bash
curl -fsSL https://raw.githubusercontent.com/juancarlis/worktree-manager/main/bootstrap.sh | bash -s -- --tag vX.Y.Z
```

`--tag` fetches only the exact `refs/tags/NAME` reference and fails if it does not exist; it does not fall back to a branch with the same name. A Git tag can be moved by a repository maintainer, and the bootstrap does not claim that tags are immutable or verify tag signatures.

The Zsh wrapper is copied to `${XDG_DATA_HOME:-$HOME/.local/share}/worktree-manager/wt.zsh`. At the end, the installer prints shell-safe commands for the actual uv executable directory and wrapper path. For example, using common defaults:

```zsh
export PATH="$HOME/.local/bin:$PATH"
source "$HOME/.local/share/worktree-manager/wt.zsh"
```

Add those lines to your Zsh configuration only if you choose. Zsh is needed for `wt cd` to change the current shell; without the wrapper, the Python command can only print the selected path. `fzf` is needed only by interactive selection, so commands such as `wt new`, `wt pr`, `wt ls`, and explicit-path `wt rm` remain available without it.

Verify the installation without changing any worktrees:

```bash
wt --help
wt ls --all
```

### Inspect before running

To inspect the bootstrap before executing it, download it to a file first:

```bash
curl -fsSLo bootstrap.sh https://raw.githubusercontent.com/juancarlis/worktree-manager/main/bootstrap.sh
less bootstrap.sh
bash -n bootstrap.sh
bash bootstrap.sh
```

`bash -n` checks shell syntax only; it does not establish that a script is safe. The bootstrap also downloads and delegates to `install.sh`, so inspect both scripts before installation by cloning the repository:

```bash
git clone https://github.com/juancarlis/worktree-manager.git
cd worktree-manager
less bootstrap.sh install.sh
bash -n bootstrap.sh && bash -n install.sh
./install.sh
```

### Local installation and updates

The existing local installation mechanism remains supported. A plain local install or reinstall uses exactly the checked-out source and does not fetch:

```bash
git clone https://github.com/juancarlis/worktree-manager.git
cd worktree-manager
./install.sh
```

The installer resolves the checkout from its own location, so it may be invoked from any working directory. It asks uv for its configured tool and executable directories, then runs `uv tool install --python 3.13 --reinstall <absolute-checkout-path>`. The installation is isolated and does not depend on the checkout at runtime.

From a local clone, update the configured upstream and reinstall the tool and wrapper with:

```bash
./install.sh --update
```

Update mode requires a clean Git checkout (including no untracked files), on a branch that tracks a configured remote branch. It fetches only that branch and fast-forwards to its fetched commit before invoking uv, without fetching tags or submodules. It stops before installation if the fetch fails, the checkout is ahead or has diverged, or Git would overwrite an ignored file. Index flags that can hide edits (`assume-unchanged` or `skip-worktree`) and Git overrides that can redirect the checkout also stop the update. It never creates merge commits, rebases, resets, stashes, switches branches, pushes, or falls back to stale source.

Plain `./install.sh` remains a local reinstall: it never fetches or pulls and installs exactly the source already present, including a source archive that is not a Git checkout. Both modes refresh the isolated CLI and managed wrapper even when the version number has not changed. If the wrapper changes, run the printed `source` line again in each open Zsh shell where you want the updated function immediately.

The installer refuses unrecognized files, symlinks, directories, ambiguous uv environments, and unsafe overlaps rather than overwriting them. It replaces only a wrapper carrying the installer ownership marker, and skips copying an identical wrapper.

### Uninstall

To remove the Python tool environment and uv-managed entry point:

```bash
uv tool uninstall worktree-manager
```

That command does **not** remove the copied wrapper or any `source`/`PATH` line you added to shell configuration; remove those separately if desired. By default, the wrapper remains at `${XDG_DATA_HOME:-$HOME/.local/share}/worktree-manager/wt.zsh`; remove it manually if no other installation needs it. The development `uv.lock` makes project development reproducible, but it is not a promise that `uv tool install` will resolve an identical global environment.

## Usage

Run these from the primary checkout, a linked worktree, or a subdirectory of either:

```bash
uv run wt new feature/example
uv run wt new fix/example --base origin/main
uv run wt pr 382
uv run wt pr 382 --remote upstream
uv run wt ls
uv run wt ls --all
uv run wt ls --herdr
uv run wt ls --all --herdr
uv run wt herdr open
uv run wt herdr open --all
uv run wt rm /absolute/path/to/a/linked-worktree
uv run wt rm --all
uv run wt cd --help
uv run wt new --help
uv run wt pr --help
uv run wt ls --help
uv run wt herdr open --help
uv run wt rm --help

# After putting the development `wt` executable on PATH and sourcing shell/wt.zsh:
wt cd
wt cd --all
```

If you're invoking the development CLI from a different project, point uv at this source project with `uv run --project /path/to/worktree-manager wt new feature/example`; Git discovery uses the shell's current directory.

`wt new` prints the branch, effective base and commit ID for new branches, and the new path. It doesn't switch directories, change the primary checkout, or set an upstream for a new branch. It reuses an existing local branch without resetting it; omit `--base` to reuse a branch. If the branch is already checked out, the command shows that path instead.

`wt pr <number>` fetches `refs/pull/<number>/head` from the configured remote named by `--remote` (default: `origin`), then creates branch `review/pr-<number>` at `<worktrees-dir>/<repository>/pr-<number>`. The remote option is a configured Git remote name, not a URL or path. The review branch has no upstream, and the merge ref is not used. Existing review branches or destinations are rejected before fetching; PR review refresh is intentionally outside the MVP. If a review checkout was removed but its branch remains, reuse it with `wt new review/pr-<number>`.

Fetched PR commits are retained under `refs/wt/pr/<hex-encoded-remote-name>/<number>`. Encoding the complete remote name keeps namespaces distinct without placing remote-name punctuation in a ref path. A successful retry replaces that private ref; failed fetches are never satisfied from an older value. These private refs share the repository and remain until removed manually or by a future lifecycle command.

`wt ls` lists the current repository from its primary checkout, any linked worktree, or a subdirectory. `wt ls --all` ignores the current directory and lists every project discovered directly under `WT_CODE_DIR`, including projects without linked worktrees and worktrees registered outside the managed directory. Regular listing is read-only, never invokes Herdr and never consults the network. It reports branches or detached commit IDs, primary versus linked checkouts, paths, dirty state, and special `locked`, `prunable`, `missing`, or `unknown` states. `unknown` means status could not be verified and must not be treated as clean. A `clean` result only describes observable local file status: it does not mean a worktree is safe to delete or that its commits are published.

`wt ls --herdr` adds `herdr=open`, `herdr=available`, or `herdr=unknown` for each accessible Git-registered checkout, including the primary checkout. It calls `herdr worktree list --cwd <primary>` once per listed Git repository and inherits the caller's current Herdr context. `open` means Herdr reported a nonempty workspace ID; `available` means Herdr registered the exact canonical path with no open workspace; `unknown` is fail-closed and covers omitted paths, inaccessible checkouts, a missing or unresponsive Herdr executable, failed commands, invalid JSON, malformed IDs or paths, and contradictory duplicate records. A Herdr failure leaves the Git listing useful and emits one diagnostic per affected repository on stderr. This integration was tested against Herdr 0.9.3.

`wt herdr open` uses `fzf` to select only an accessible linked worktree that the current Herdr session reports as available. It uses the same current-repository, outside-directory fallback and `--all` discovery scope as `wt cd`; primary checkouts can appear in `wt ls --herdr` but are not offered for this command. After selection, `wt` re-reads the scoped Git registry, revalidates the exact canonical checkout path and asks Herdr for fresh availability before running `herdr worktree open --cwd <primary> --path <exact-path>`. Cancellation, an open-state transition, unknown state, path replacement, selector failure or backend failure exits without requesting an open. A confirmation is printed only after Herdr exits successfully.

The Herdr commands do not create, remove or modify Git worktrees, branches, refs or indexes, and they do not infer identity from branch names, labels or subprocess working-directory output. They do not pass session, remote-machine or trust overrides to Herdr. Another caller can still race after the final availability check, so Herdr remains the authority for the actual open operation.

`wt cd` uses `fzf` to select an accessible checkout from the current repository. From outside Git it falls back to all projects, and `wt cd --all` always uses the global inventory. The selector includes primary, managed, manual and external registered checkouts, but omits missing or unverifiable paths. Cancellation is silent and returns status 1; a missing `fzf` is an error for interactive commands such as `wt cd` and `wt herdr open`, not for regular listing or creation. Selector defaults that could change NUL framing are ignored only in the child `fzf` process.

The external Python command reserves stdout for one selected absolute path plus a newline. It cannot change its parent process. After `shell/wt.zsh` is sourced, the public Zsh `wt` function delegates through `command wt`, validates the returned directory, and uses `builtin cd -- "$target"` without `eval`. All commands other than an actual `wt cd` selection are delegated directly, including `wt cd --help`.

`wt rm [<path>] [--all]` removes only an exact registered linked-worktree root. Without a path it uses the same current-repository versus global scope as `wt cd`, but offers linked worktrees only. `--all` forces global discovery. Cancelling `fzf` makes no changes. The primary checkout, the worktree containing the actual current directory, locked, prunable, missing or inaccessible entries, dirty worktrees, every worktree containing ignored files, and every detached-HEAD worktree are rejected. Entries marked `assume-unchanged` or `skip-worktree` also need manual inspection: Git status may hide local edits to those files. Stale, locked or inaccessible registrations require manual Git inspection rather than automatic pruning or forced deletion.

Before confirmation, the command prints the absolute path, branch, verified local state, and warnings based only on local tracking references. Ahead, divergent, missing-upstream and uncheckable states are called out; the command never contacts a remote and never claims publication was verified. Interactive selection and removal require a TTY, and confirmation defaults to No. A negative answer, missing TTY, failed check or cancelled selection leaves directories, registrations and refs unchanged.

After confirmation, `wt rm` re-reads the scoped Git registry and rechecks identity, branch, HEAD, path, local changes, ignored files and publication warnings. If a relevant fact changed, it refuses removal. It then runs `git worktree remove -- <path>` without `--force`; Git performs the deletion and remains the final safety check. The local branch is preserved: `wt rm` never deletes branches, prunes registrations, recursively deletes directories, edits configuration or cleans refs. Concurrent changes can still occur after the final checks begin, so this reduces risk but cannot make filesystem deletion atomic with every external process.

### Walkthrough: create a feature and review a PR

Start in the primary checkout of a project directly under `WT_CODE_DIR`. These steps assume that the Zsh wrapper is active, `fzf` is installed, and the project's `origin` has a GitHub PR you can fetch. Replace `382` with that PR number.

```zsh
wt new feature/example           # Create a feature worktree without switching branches here.
wt ls                            # Find the primary and linked checkouts.
wt cd                            # Select feature/example.
wt pr 382                        # Create a separate worktree for the PR head.
wt cd                            # Select review/pr-382 to inspect the PR.
wt cd                            # Select the primary checkout before removing the review.
wt rm                            # Select review/pr-382 and confirm only if it is safe to remove.
git branch --list review/pr-382  # The review branch still exists.
```

The feature worktree is still available. Git removes only the selected, clean review worktree, not the branch.

## Configuration

Defaults: `WT_CODE_DIR=~/code`, `WT_WORKTREES_DIR=$WT_CODE_DIR/worktrees`. Override either via environment variables. Worktrees are placed under `<worktrees-dir>/<repository>/<branch-or-pr-name>`. Git is the source of truth; no project registry is required.

Managed creation requires the primary checkout to be a direct child of `WT_CODE_DIR`. A branch such as `feature/example` uses the directory name `feature-example`; existing directories and collisions are rejected. Unset Git checkout overrides such as `GIT_DIR` and `GIT_WORK_TREE` so the command can safely resolve the repository from the current directory.

New branches default to the primary checkout's upstream, even when `wt new` runs from a linked worktree. Without an upstream, the primary branch is used locally. If the primary checkout is detached, pass an explicit `--base <ref>`. Local branches, tags and commit IDs are resolved locally. A remote base fetches the selected branch before use; if that fetch fails, the command does not use a stale tracking ref. Remote bases use the standard `refs/remotes/` tracking namespace.

Removal preserves branches and refuses unsafe operations as described above. Worktrees share Git objects, refs, configuration and stash; external services, ports and caches are not automatically isolated. Tests must use temporary repositories rather than real work projects.

## License

Worktree Manager is available under the [MIT License](LICENSE).
