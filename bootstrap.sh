#!/usr/bin/env bash
set -euo pipefail

readonly REPOSITORY_URL="https://github.com/juancarlis/worktree-manager.git"
readonly DEFAULT_REF="refs/heads/main"
readonly FETCHED_REF="refs/bootstrap/source"

bootstrap_temp_dir=""

usage() {
  cat <<'EOF'
Usage: bootstrap.sh [--tag NAME]

Download worktree-manager and run its installer.
  --tag NAME  Install the exact refs/tags/NAME reference instead of main.
  --help      Show this help.
EOF
}

usage_error() {
  printf 'Error: %s\n\n' "$1" >&2
  usage >&2
}

safe_git() (
  unset GIT_DIR
  unset GIT_WORK_TREE
  unset GIT_INDEX_FILE
  unset GIT_COMMON_DIR
  unset GIT_OBJECT_DIRECTORY
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES
  unset GIT_IMPLICIT_WORK_TREE
  unset GIT_NAMESPACE
  unset GIT_SHALLOW_FILE
  unset GIT_REPLACE_REF_BASE
  unset GIT_QUARANTINE_PATH
  unset GIT_CONFIG
  unset GIT_CONFIG_SYSTEM
  unset GIT_CONFIG_COUNT
  unset GIT_CONFIG_PARAMETERS
  unset GIT_EXEC_PATH
  unset GIT_TEMPLATE_DIR
  export GIT_ATTR_NOSYSTEM=1
  command git -c core.hooksPath=/dev/null -c core.fsmonitor=false \
    -c core.attributesFile=/dev/null "$@"
)

cleanup() {
  local status=$?
  trap - EXIT HUP INT TERM
  if [[ -n "$bootstrap_temp_dir" && "$bootstrap_temp_dir" != "/" ]]; then
    if ! command rm -rf -- "$bootstrap_temp_dir"; then
      printf 'Warning: Could not remove temporary directory: %s\n' "$bootstrap_temp_dir" >&2
    fi
  fi
  exit "$status"
}

main() {
  local requested_ref=$DEFAULT_REF
  local tag_name=""
  local checkout_dir commit status

  case $# in
    0)
      ;;
    1)
      case $1 in
        --help|-h)
          usage
          return 0
          ;;
        --tag)
          usage_error "--tag requires a tag name."
          return 2
          ;;
        *)
          usage_error "Unknown argument: $1"
          return 2
          ;;
      esac
      ;;
    2)
      if [[ $1 != "--tag" ]]; then
        usage_error "Expected --tag NAME."
        return 2
      fi
      tag_name=$2
      if [[ -z "$tag_name" ]]; then
        usage_error "--tag requires a nonempty tag name."
        return 2
      fi
      requested_ref="refs/tags/$tag_name"
      ;;
    *)
      usage_error "Expected no arguments or --tag NAME."
      return 2
      ;;
  esac

  command -v git >/dev/null 2>&1 || {
    printf 'Error: Git is required. Install Git separately and retry.\n' >&2
    return 1
  }
  command -v uv >/dev/null 2>&1 || {
    printf 'Error: uv is required. Install uv separately and retry.\n' >&2
    return 1
  }

  if [[ -n "$tag_name" ]] && ! safe_git check-ref-format "$requested_ref" >/dev/null; then
    usage_error "Invalid tag name: $tag_name"
    return 2
  fi

  bootstrap_temp_dir=$(mktemp -d) || {
    printf 'Error: Could not create a temporary directory.\n' >&2
    return 1
  }
  if [[ -z "$bootstrap_temp_dir" || "$bootstrap_temp_dir" == "/" ]]; then
    printf 'Error: Refusing unsafe temporary directory path.\n' >&2
    return 1
  fi
  trap cleanup EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM

  checkout_dir="$bootstrap_temp_dir/worktree-manager"
  if ! safe_git init --quiet --template= "$checkout_dir"; then
    printf 'Error: Could not initialize the temporary Git repository.\n' >&2
    return 1
  fi

  if safe_git -C "$checkout_dir" fetch --quiet --depth=1 --no-tags \
    --no-recurse-submodules --no-write-fetch-head --refmap= -- \
    "$REPOSITORY_URL" "+$requested_ref:$FETCHED_REF"; then
    :
  else
    status=$?
    printf 'Error: Could not download %s from %s.\n' "$requested_ref" "$REPOSITORY_URL" >&2
    return "$status"
  fi

  if commit=$(safe_git -C "$checkout_dir" rev-parse --verify "$FETCHED_REF^{commit}"); then
    :
  else
    status=$?
    printf 'Error: Downloaded reference is not a commit: %s\n' "$requested_ref" >&2
    return "$status"
  fi

  if ! safe_git -C "$checkout_dir" checkout --quiet --detach "$commit"; then
    printf 'Error: Could not check out the downloaded commit.\n' >&2
    return 1
  fi

  if [[ ! -f "$checkout_dir/install.sh" || -L "$checkout_dir/install.sh" || ! -x "$checkout_dir/install.sh" ]]; then
    printf 'Error: Downloaded install.sh is missing or unsafe.\n' >&2
    return 1
  fi

  if "$checkout_dir/install.sh"; then
    return 0
  else
    status=$?
    return "$status"
  fi
}

main "$@"
