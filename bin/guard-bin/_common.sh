#!/usr/bin/env bash
# Shared recursion-guard, real-binary resolution, and timeout runner for guard-bin wrappers.

guard_is_guard_path() {
  local target="$1"
  local self_dir="$2"
  local tdir=""
  tdir="$(cd "$(dirname "$target")" 2>/dev/null && pwd)" || return 1
  [ "$tdir" = "$self_dir" ] && return 0
  [ "$(basename "$tdir")" = "guard-bin" ] && return 0
  return 1
}

guard_init_and_resolve() {
  local tool="$1"
  local env_name="$2"
  local self_dir="$3"
  local depth="${HERDR_GUARD_DEPTH:-0}"

  case "$depth" in
    ''|*[!0-9]*) depth=0 ;;
  esac
  if [ "$depth" -ge 3 ]; then
    echo "[herdr-guard] recursion depth limit reached ($depth) for $tool; check $env_name / PATH" >&2
    return 126
  fi
  export HERDR_GUARD_DEPTH=$((depth + 1))

  local override=""
  eval "override=\${$env_name:-}"
  if [ -n "$override" ] && [ -x "$override" ] && [ -f "$override" ]; then
    if ! guard_is_guard_path "$override" "$self_dir"; then
      GUARD_REAL_BIN="$override"
      return 0
    fi
  fi

  local old_ifs="$IFS"
  IFS=':'
  local dir=""
  for dir in $PATH; do
    [ -z "$dir" ] && continue
    local cand="$dir/$tool"
    if [ -x "$cand" ] && [ -f "$cand" ]; then
      if ! guard_is_guard_path "$cand" "$self_dir"; then
        IFS="$old_ifs"
        GUARD_REAL_BIN="$cand"
        return 0
      fi
    fi
  done
  IFS="$old_ifs"

  local fallback=""
  for fallback in "/opt/homebrew/bin/$tool" "/usr/local/bin/$tool" "/usr/bin/$tool" "/bin/$tool"; do
    if [ -x "$fallback" ] && [ -f "$fallback" ]; then
      GUARD_REAL_BIN="$fallback"
      return 0
    fi
  done

  echo "[herdr-guard] could not find real $tool binary outside guard-bin" >&2
  return 127
}

guard_exec_with_timeout() {
  local self_dir="$1"
  local real_bin="$2"
  shift 2

  local timeout_sec="${HERDR_GUARD_TIMEOUT:-60}"
  case "$timeout_sec" in
    0|0.0|"" )
      exec "$real_bin" "$@"
      ;;
  esac

  local ht_timeout="$self_dir/../ht-timeout"
  if [ -x "$ht_timeout" ]; then
    exec "$ht_timeout" "$timeout_sec" "$real_bin" "$@"
  fi
  local sys_timeout=""
  sys_timeout="$(command -v timeout 2>/dev/null || true)"
  if [ -n "$sys_timeout" ]; then
    exec "$sys_timeout" "$timeout_sec" "$real_bin" "$@"
  fi
  exec "$real_bin" "$@"
}
