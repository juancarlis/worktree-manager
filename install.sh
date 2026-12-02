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
[[ -f "$wrapper_source" && ! -L "$wrapper_source" ]] || fail "Wrapper source is missing or unsafe: $wrapper_source"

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
