#!/usr/bin/env bash
# The daily run uses a released copy of the code, never this folder, so half-finished edits can't touch it.
#   deploy/release.sh             test this folder, then switch to it
#   deploy/release.sh rollback    go back to the version before
#   deploy/release.sh status
#   deploy/release.sh schedule    run it every morning, and check on it every evening
#   deploy/release.sh unschedule
set -euo pipefail
home=${APPLIER_HOME:-$(cd "$(dirname "$0")/.." && pwd)}
source=$(cd "$(dirname "$0")/.." && pwd)
base=${APPLIER_RELEASES:-"$HOME/Library/Application Support/job-applier"}
agents="$HOME/Library/LaunchAgents"
mkdir -p "$base/releases" "$base/venvs"

point() {   # swap a link in one step, so there's never a moment without it
  python3 -c 'import os,sys; t=sys.argv[2]+".new"; os.path.lexists(t) and os.unlink(t); os.symlink(sys.argv[1],t); os.replace(t,sys.argv[2])' "$1" "$base/$2"
}
start_clean() {   # start it the way the scheduler does, with almost no environment
  local version=$1; shift
  env -i HOME="$HOME" USER="$USER" PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" ${PLAYWRIGHT_BROWSERS_PATH:+PLAYWRIGHT_BROWSERS_PATH="$PLAYWRIGHT_BROWSERS_PATH"} "$@" "$base/releases/$version/start" selftest
}

case ${1:-release} in
release)
  version=$(cd "$source" && find applier requirements.txt -type f -not -path '*__pycache__*' | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-12)
  target="$base/releases/$version"
  if [ "$(readlink "$base/current" 2>/dev/null || true)" = "releases/$version" ]; then echo "$version is already live"; exit 0; fi

  venv="$base/venvs/$(shasum -a 256 "$source/requirements.txt" | cut -c1-12)"
  if [ ! -e "$venv/ok" ]; then
    rm -rf "$venv"; "${PYTHON:-python3.12}" -m venv "$venv"
    "$venv/bin/pip" install -q --disable-pip-version-check --require-hashes -r "$source/requirements.txt"
    "$venv/bin/playwright" install chromium >/dev/null
    touch "$venv/ok"
  fi

  if [ ! -d "$target" ]; then
    part=$(mktemp -d "$base/releases/.part.XXXX")
    trap 'rm -rf "$part" "${trial:-}"' EXIT
    (cd "$source" && tar -cf - --exclude __pycache__ applier tests pyproject.toml) | tar -xf - -C "$part"
    cat > "$part/start" <<START
#!/bin/sh
export APPLIER_HOME="\${APPLIER_HOME:-$home}" APPLIER_VERSION="$version" PYTHONPATH="$target" PYTHONDONTWRITEBYTECODE=1
exec "$venv/bin/python" -P -m applier.cli "\$@"
START
    chmod +x "$part/start"
    echo "testing $version"
    (cd "$part" && PYTHONDONTWRITEBYTECODE=1 "${TEST_PYTHON:-$source/.venv/bin/python}" -m pytest -q -n 3 -p no:cacheprovider 2>&1 | tail -15) || { echo "tests failed, so nothing changed"; exit 1; }
    rm -rf "$target"; mv "$part" "$target"
  fi

  # rehearse on a copy of the real history, so a bad migration never meets the original
  trial=$(mktemp -d); trap 'rm -rf "${part:-}" "$trial"' EXIT
  mkdir "$trial/data"; cp "$home/settings.toml" "$trial/"; ln -s "$home/private" "$trial/private"
  if [ -e "$home/data/applier.db" ]; then sqlite3 "$home/data/applier.db" ".backup '$trial/data/applier.db'"; fi
  if [ -e "$home/data/notes.json" ]; then cp "$home/data/notes.json" "$trial/data/"; fi
  start_clean "$version" APPLIER_HOME="$trial" || { echo "$version can't start with your files, so nothing changed"; rm -rf "$target"; exit 1; }

  "$target/start" backup >/dev/null
  old=$(readlink "$base/current" 2>/dev/null || true)
  if [ -n "$old" ]; then point "$old" previous; fi
  point "releases/$version" current
  echo "$version is live"
  # keep the five newest, and never remove the two in use
  ls -1t "$base/releases" | tail -n +6 | while read -r name; do
    case "releases/$name" in "$(readlink "$base/current")"|"$(readlink "$base/previous" 2>/dev/null || true)") ;; *) rm -rf "$base/releases/$name" ;; esac
  done
  ;;
rollback)
  previous=$(readlink "$base/previous") || { echo "there's no earlier version"; exit 1; }
  current=$(readlink "$base/current")
  start_clean "${previous#releases/}" APPLIER_HOME="$home"
  point "$previous" current; point "$current" previous
  echo "back on ${previous#releases/}"
  ;;
status)
  echo "live: $(readlink "$base/current" || echo nothing)"; echo "before: $(readlink "$base/previous" || echo nothing)"
  for job in run health; do launchctl print "gui/$(id -u)/local.job-applier.$job" >/dev/null 2>&1 && echo "$job: scheduled" || echo "$job: not scheduled"; done
  ;;
schedule)
  [ -e "$base/current/start" ] || { echo "release a version first"; exit 1; }
  mkdir -p "$agents" "$home/data"
  python=$(sed -n 's/^exec "\(.*\)" -P .*/\1/p' "$base/current/start")
  for job in run:10:"run --daily-after 10" health:18:"health --notify --wait"; do
    IFS=: read -r name hour words <<< "$job"
    file="$agents/local.job-applier.$name.plist"
    "$python" - "$file" "$name" "$hour" "$base/current/start" "$home" "$words" <<'PY'
import os, plistlib, sys
file, name, hour, start, home, words = sys.argv[1:]
log = f"{home}/data/{name}.log"
plistlib.dump({"Label": f"local.job-applier.{name}", "ProgramArguments": [start, *words.split()], "WorkingDirectory": home,
               "EnvironmentVariables": {"PATH": f"{os.environ['HOME']}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "USER": os.environ["USER"]},
               "StartCalendarInterval": {"Hour": int(hour), "Minute": 0}, "RunAtLoad": name == "run", "StandardOutPath": log, "StandardErrorPath": log}, open(file, "wb"))
PY
    launchctl bootout "gui/$(id -u)/local.job-applier.$name" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$file"
  done
  echo "runs every day at 10:00, or when the Mac is next on. Checked at 18:00"
  ;;
unschedule)
  for name in run health; do launchctl bootout "gui/$(id -u)/local.job-applier.$name" 2>/dev/null || true; rm -f "$agents/local.job-applier.$name.plist"; done
  echo "off"
  ;;
*) sed -n '2,8p' "$0"; exit 1 ;;
esac
