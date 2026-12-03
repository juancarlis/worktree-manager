#!/usr/bin/env bash
set -euo pipefail

readonly TOOL_NAME="worktree-manager"
readonly ENTRYPOINT_NAME="wt"
readonly WRAPPER_MARKER="# worktree-manager: managed-zsh-wrapper-v1"

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

warn() {
  printf 'Warning: %s\n' "$*" >&2
}

shell_quote() {
  local value=${1//\'/\'\\\'\'}
  printf "'%s'" "$value"
}

usage() {
  printf 'Usage: %s [--update]\n\n' "${0##*/}"
  printf 'Install from this source checkout.\n'
  printf '  --update  Fast-forward the checkout from its configured upstream first.\n'
  printf '  --help    Show this help.\n'
}

update_requested=false
case $# in
  0)
    ;;
  1)
    case $1 in
      --update)
        update_requested=true
        ;;
      --help|-h)
        usage
        exit 0
        ;;
      *)
        printf 'Error: Unknown argument: %s\n\n' "$1" >&2
        usage >&2
        exit 2
        ;;
    esac
    ;;
  *)
    printf 'Error: Expected no arguments or exactly one of --update, --help.\n\n' >&2
    usage >&2
    exit 2
    ;;
esac

has_managed_wrapper_marker() {
  local path=$1 first_line=""
  [[ -f "$path" && ! -L "$path" ]] || return 1
  IFS= read -r first_line < "$path" || true
  [[ "$first_line" == "$WRAPPER_MARKER" ]]
}

is_registered_tool_environment() {
  local environment=$1 receipt="$1/uv-receipt.toml"
  local executable="$1/bin/$ENTRYPOINT_NAME"

  [[ -d "$environment" && ! -L "$environment" ]] || return 1
  [[ -f "$environment/pyvenv.cfg" && ! -L "$environment/pyvenv.cfg" ]] || return 1
  [[ -f "$receipt" && ! -L "$receipt" ]] || return 1
  [[ -f "$executable" && ! -L "$executable" && -x "$executable" ]] || return 1
  grep -Fq 'name = "worktree-manager"' "$receipt" || return 1
  grep -Fq 'name = "wt"' "$receipt" || return 1
}

check_directory_chain() {
  local current=$1
  while [[ "$current" != "/" ]]; do
    if [[ -L "$current" ]]; then
      fail "Refusing wrapper location because a path component is a symlink: $current"
    fi
    if [[ -e "$current" && ! -d "$current" ]]; then
      fail "Refusing wrapper location because a path component is not a directory: $current"
    fi
    current=${current%/*}
    [[ -n "$current" ]] || current="/"
  done
}

check_wrapper_source() {
  [[ -f "$wrapper_source" && ! -L "$wrapper_source" ]] ||
    fail "Wrapper source is missing or unsafe: $wrapper_source"
}

check_update_git_environment() {
  local variable
  local guarded_variables=(
    GIT_DIR
    GIT_WORK_TREE
    GIT_INDEX_FILE
    GIT_COMMON_DIR
    GIT_OBJECT_DIRECTORY
    GIT_ALTERNATE_OBJECT_DIRECTORIES
    GIT_IMPLICIT_WORK_TREE
    GIT_NAMESPACE
    GIT_SHALLOW_FILE
    GIT_REPLACE_REF_BASE
    GIT_QUARANTINE_PATH
    GIT_CONFIG
    GIT_CONFIG_SYSTEM
    GIT_CONFIG_COUNT
    GIT_CONFIG_PARAMETERS
  )
  for variable in "${guarded_variables[@]}"; do
    if [[ -n "${!variable:-}" ]]; then
      fail "Refusing --update while $variable is set because it can redirect Git context or configuration."
    fi
  done
}

update_branch_ref=""
update_upstream_ref=""
check_update_checkout() {
  local expected_branch_ref=${1:-}
  local expected_upstream_ref=${2:-}
  local checkout_root branch_ref upstream_ref status_output index_entries

  checkout_root=$(git -C "$source_dir" rev-parse --show-toplevel 2>/dev/null) ||
    fail "--update requires the installer source to be a Git checkout root."
  checkout_root=$(readlink -f -- "$checkout_root") ||
    fail "Could not resolve Git checkout root: $checkout_root"
  [[ "$checkout_root" == "$source_dir" ]] ||
    fail "--update requires the installer source to be the exact Git checkout root: $source_dir"

  branch_ref=$(git -C "$source_dir" symbolic-ref --quiet HEAD 2>/dev/null) ||
    fail "--update requires an attached branch."
  upstream_ref=$(
    git -C "$source_dir" rev-parse --symbolic-full-name '@{upstream}' 2>/dev/null
  ) || fail "--update requires the attached branch to have a configured upstream."
  [[ "$upstream_ref" == refs/remotes/* ]] ||
    fail "--update requires the attached branch to track a configured remote branch."

  index_entries=$(git -C "$source_dir" ls-files -v) ||
    fail "Could not verify Git index flags for the update checkout."
  if LC_ALL=C grep -Eq '^[a-zS] ' <<< "$index_entries"; then
    fail "--update refuses assume-unchanged or skip-worktree index entries because they can hide local edits."
  fi

  status_output=$(git -C "$source_dir" --no-optional-locks status --porcelain=v1 --untracked-files=all) ||
    fail "Could not verify that the update checkout is clean."
  [[ -z "$status_output" ]] ||
    fail "--update requires a clean checkout, including no untracked files."

  if [[ -n "$expected_branch_ref" ]]; then
    [[ "$branch_ref" == "$expected_branch_ref" ]] ||
      fail "The attached branch changed while updating; refusing to install."
    [[ "$upstream_ref" == "$expected_upstream_ref" ]] ||
      fail "The configured upstream changed while updating; refusing to install."
  else
    update_branch_ref=$branch_ref
    update_upstream_ref=$upstream_ref
  fi
}

command -v uv >/dev/null 2>&1 || fail "uv is required. Install uv separately and retry."
command -v git >/dev/null 2>&1 || fail "Git is required. Install Git separately and retry."
command -v fzf >/dev/null 2>&1 || warn "fzf was not found; non-interactive wt commands will still work."
command -v zsh >/dev/null 2>&1 || warn "Zsh was not found; the CLI will work, but shell navigation needs Zsh."

script_path=${BASH_SOURCE[0]}
if [[ "$script_path" != */* && ! -f "$script_path" ]]; then
  script_path=$(command -v -- "$script_path") || fail "Could not resolve installer location."
fi
script_path=$(readlink -f -- "$script_path") || fail "Could not resolve installer location."
source_dir=${script_path%/*}
wrapper_source="$source_dir/shell/wt.zsh"
check_wrapper_source

uv_tool_dir_raw=$(uv tool dir)
uv_bin_dir_raw=$(uv tool dir --bin)
[[ "$uv_tool_dir_raw" == /* ]] || fail "uv tool dir returned a non-absolute path: $uv_tool_dir_raw"
[[ "$uv_bin_dir_raw" == /* ]] || fail "uv tool dir --bin returned a non-absolute path: $uv_bin_dir_raw"
uv_tool_dir=$(readlink -m -- "$uv_tool_dir_raw")
uv_bin_dir=$(readlink -m -- "$uv_bin_dir_raw")
expected_environment="$uv_tool_dir/$TOOL_NAME"
expected_executable="$expected_environment/bin/$ENTRYPOINT_NAME"
entrypoint="$uv_bin_dir/$ENTRYPOINT_NAME"

if [[ -n "${XDG_DATA_HOME:-}" ]]; then
  data_home=$XDG_DATA_HOME
else
  [[ -n "${HOME:-}" ]] || fail "HOME is required when XDG_DATA_HOME is not set."
  data_home="$HOME/.local/share"
fi
[[ "$data_home" == /* ]] || fail "The wrapper data directory must be absolute: $data_home"
wrapper_dir_raw="$data_home/$TOOL_NAME"
check_directory_chain "$wrapper_dir_raw"
wrapper_dir=$(readlink -m -- "$wrapper_dir_raw")
wrapper_destination="$wrapper_dir/wt.zsh"

case "$wrapper_dir/" in
  "$expected_environment/"*)
    fail "Refusing to place the wrapper inside the uv tool environment: $wrapper_dir"
    ;;
esac

check_directory_chain "$wrapper_dir"

if [[ -e "$expected_environment" || -L "$expected_environment" ]]; then
  is_registered_tool_environment "$expected_environment" ||
    fail "Refusing to reuse $expected_environment because it is not a safely registered uv tool environment."
fi

if [[ -e "$entrypoint" || -L "$entrypoint" ]]; then
  [[ -L "$entrypoint" ]] || fail "Refusing to overwrite existing executable: $entrypoint"
  is_registered_tool_environment "$expected_environment" ||
    fail "Refusing unrecognized executable symlink: $entrypoint"
  actual_target=$(readlink -f -- "$entrypoint") || fail "Refusing dangling executable symlink: $entrypoint"
  expected_target=$(readlink -f -- "$expected_executable") ||
    fail "Refusing executable with an invalid uv tool target: $entrypoint"
  [[ "$actual_target" == "$expected_target" ]] ||
    fail "Refusing executable symlink owned by another target: $entrypoint"
fi

if [[ -e "$wrapper_destination" || -L "$wrapper_destination" ]]; then
  has_managed_wrapper_marker "$wrapper_destination" ||
    fail "Refusing to overwrite unrecognized wrapper: $wrapper_destination"
fi

if $update_requested; then
  check_update_git_environment
  check_update_checkout

  branch_config="branch.${update_branch_ref#refs/heads/}"
  upstream_remote=$(git -C "$source_dir" config --get "$branch_config.remote") ||
    fail "Could not determine the configured upstream remote."
  upstream_branch=$(git -C "$source_dir" config --get-all "$branch_config.merge") ||
    fail "Could not determine the configured upstream branch."
  [[ "$upstream_branch" == refs/heads/* ]] &&
    git check-ref-format "$upstream_branch" &&
    git -C "$source_dir" remote get-url -- "$upstream_remote" >/dev/null ||
    fail "--update requires exactly one branch on a configured remote."

  if ! git -C "$source_dir" fetch --no-tags --no-prune --no-prune-tags --no-recurse-submodules \
    --no-write-fetch-head --refmap= -- "$upstream_remote" "+$upstream_branch:$update_upstream_ref"; then
    fail "Could not fetch the configured upstream; nothing was installed."
  fi
  fetched_head=$(git -C "$source_dir" rev-parse --verify "$update_upstream_ref^{commit}") ||
    fail "Could not verify the fetched upstream tip."

  # Unlike pull, merge exposes the guard against overwriting ignored files.
  check_update_checkout "$update_branch_ref" "$update_upstream_ref"
  if ! git -C "$source_dir" merge --ff-only --no-autostash --no-overwrite-ignore -- "$fetched_head"; then
    fail "Could not fast-forward from the configured upstream; nothing was installed."
  fi

  check_update_checkout "$update_branch_ref" "$update_upstream_ref"
  check_wrapper_source
  if [[ -e "$wrapper_destination" || -L "$wrapper_destination" ]]; then
    has_managed_wrapper_marker "$wrapper_destination" ||
      fail "Refusing to overwrite unrecognized wrapper after updating: $wrapper_destination"
  fi

  updated_head=$(git -C "$source_dir" rev-parse --verify 'HEAD^{commit}') ||
    fail "Could not verify the updated checkout HEAD."
  upstream_head=$(git -C "$source_dir" rev-parse --verify '@{upstream}^{commit}') ||
    fail "Could not verify the configured upstream tip."
  [[ "$updated_head" == "$fetched_head" && "$updated_head" == "$upstream_head" ]] ||
    fail "The checkout is not exactly at its configured upstream tip; refusing to install."
fi

uv tool install --python 3.13 --reinstall "$source_dir"

check_directory_chain "$wrapper_dir_raw"
mkdir -p -- "$wrapper_dir"
check_directory_chain "$wrapper_dir"
if [[ -e "$wrapper_destination" || -L "$wrapper_destination" ]]; then
  has_managed_wrapper_marker "$wrapper_destination" ||
    fail "Refusing to replace wrapper changed during installation: $wrapper_destination"
fi

if [[ -f "$wrapper_destination" && ! -L "$wrapper_destination" ]] &&
  cmp -s -- "$wrapper_source" "$wrapper_destination"; then
  printf 'Wrapper already up to date: %s\n' "$wrapper_destination"
else
  staged_wrapper=$(mktemp -- "$wrapper_dir/.wt.zsh.tmp.XXXXXX")
  cleanup_staged_wrapper() {
    if [[ -n "${staged_wrapper:-}" && -e "$staged_wrapper" ]]; then
      rm -f -- "$staged_wrapper"
    fi
  }
  trap cleanup_staged_wrapper EXIT
  cp -- "$wrapper_source" "$staged_wrapper"
  chmod 0644 "$staged_wrapper"

  if [[ -e "$wrapper_destination" || -L "$wrapper_destination" ]]; then
    has_managed_wrapper_marker "$wrapper_destination" ||
      fail "Refusing to replace wrapper changed during staging: $wrapper_destination"
    mv -fT -- "$staged_wrapper" "$wrapper_destination"
  else
    # Publishing a hard link creates the final file without replacing anything
    # that appeared after the check or leaving an empty placeholder on failure.
    ln -T -- "$staged_wrapper" "$wrapper_destination" ||
      fail "Could not create wrapper without overwriting its path: $wrapper_destination"
  fi

  cleanup_staged_wrapper
  trap - EXIT
  printf 'Installed Zsh wrapper: %s\n' "$wrapper_destination"
fi

printf '\nInstallation complete. Add the uv executable directory to PATH if needed:\n  export PATH='
shell_quote "$uv_bin_dir"
printf ':$PATH\n\nFor Zsh navigation, add this line to your shell configuration or source it now:\n  source '
shell_quote "$wrapper_destination"
printf '\n\nThe installer did not edit or source any shell configuration.\n'
