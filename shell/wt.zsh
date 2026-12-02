# worktree-manager: managed-zsh-wrapper-v1
# Source this file from Zsh after the external `wt` executable is on PATH.
# `command wt` bypasses this function, so delegation cannot recurse.
function wt() {
  emulate -L zsh

  if (( $# == 0 )) || [[ "$1" != "cd" ]]; then
    command wt "$@"
    return $?
  fi

  local argument
  for argument in "${@:2}"; do
    if [[ "$argument" == "--help" ]]; then
      command wt "$@"
      return $?
    fi
  done

  local selected target
  selected="$(command wt "$@" && printf '.')"
  local core_status=$?
  if (( core_status != 0 )); then
    return $core_status
  fi

  # The sentinel prevents command substitution from stripping path newlines.
  selected="${selected%.}"
  target="${selected%$'\n'}"
  if [[ "$target" != /* || ! -d "$target" ]]; then
    print -u2 -r -- "Error: wt cd returned an invalid directory."
    return 1
  fi

  builtin cd -- "$target"
}
