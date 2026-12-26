#!/usr/bin/env bash
# install.sh — install workagent via uv (or pipx if uv missing)
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

NO_COMPONENT_TAGS=""
ONLINE=""
for arg in "$@"; do
  case "$arg" in
    --no-component-tags | --production | --clean) NO_COMPONENT_TAGS=1 ;;
    --online) ONLINE=1 ;;
    -h | --help)
      echo "Usage: ./install.sh [--no-component-tags|--production|--clean] [--online]"
      echo "  Default: web UI build keeps devtools data-component tags."
      echo "  Opt-out: skip the componentTagger so web/dist has no extra attributes."
      echo "  uv installs offline from cache first (no network wait);"
      echo "  pass --online to skip the offline attempt (or it retries online on miss)."
      exit 0
      ;;
    *) echo "warning: unknown argument '$arg' (ignored)" ;;
  esac
done

# Version from pyproject.toml (single source of truth; also passed to cli-hub).
VERSION="$(python3 -c "import tomllib, pathlib, sys
try:
    print(tomllib.loads(pathlib.Path(sys.argv[1]).read_text())['project']['version'])
except Exception:
    print('')
" "$DIR/pyproject.toml")"
if [ -z "$VERSION" ]; then
  echo "error: could not read version from pyproject.toml"
  exit 1
fi
echo "==> Installing workagent ${VERSION}..."

# Ensure gitsmith is installed on PATH (workagent shells out to `gitsmith wt`).
if ! command -v gitsmith &>/dev/null; then
  echo "==> gitsmith not found on PATH; attempting to install..."
  if [ -d "$DIR/../gitsmith" ] && command -v uv &>/dev/null; then
    uv tool install --force --editable "$DIR/../gitsmith" \
      || echo "warning: could not install gitsmith from $DIR/../gitsmith — install it manually: uv tool install git+https://github.com/ynsr/gitsmith.git"
  elif [ -d "$DIR/../gitsmith" ] && command -v pipx &>/dev/null; then
    pipx install --force --editable "$DIR/../gitsmith" \
      || echo "warning: could not install gitsmith from $DIR/../gitsmith — install it manually: pipx install git+https://github.com/ynsr/gitsmith.git"
  elif command -v uv &>/dev/null; then
    uv tool install --force "git+https://github.com/ynsr/gitsmith.git" \
      || echo "warning: could not install gitsmith — workagent start/review need it: uv tool install git+https://github.com/ynsr/gitsmith.git"
  elif command -v pipx &>/dev/null; then
    pipx install --force "git+https://github.com/ynsr/gitsmith.git" \
      || echo "warning: could not install gitsmith — workagent start/review need it: pipx install git+https://github.com/ynsr/gitsmith.git"
  else
    echo "warning: gitsmith not on PATH."
    echo "         workagent start/review need it: uv tool install git+https://github.com/ynsr/gitsmith.git"
  fi
fi

# Install workagent itself (canonical backend: uv preferred, pipx fallback),
# including the optional `web` extra so `workagent serve` works out of the box.
if command -v uv &>/dev/null; then
  echo "==> Installing via uv (with web extra)..."
  if [ -n "$ONLINE" ]; then
    uv tool install --force --from "$DIR[web]" workagent
  else
    uv tool install --force --offline --from "$DIR[web]" workagent \
      || uv tool install --force --from "$DIR[web]" workagent
  fi
elif command -v pipx &>/dev/null; then
  echo "==> uv not found; installing via pipx (with web extra)..."
  pipx install --force "$DIR[web]" --system-site-packages 2>/dev/null \
    || pipx install --force "$DIR[web]"
else
  echo "error: need uv (https://docs.astral.sh/uv/) or pipx (https://pipx.pypa.io)"
  exit 1
fi

# Build the web UI (served by `workagent serve` from <repo>/web/dist).
# Component tags (data-component) stay on by default for devtools inspection;
# pass --no-component-tags (aliases: --production, --clean) to strip them.
if [ -n "$NO_COMPONENT_TAGS" ]; then
  export WORKAGENT_NO_COMPONENT_TAGS=1
fi
if [ -d "$DIR/web" ]; then
  if command -v npm &>/dev/null; then
    echo "==> Building web UI..."
    if (cd "$DIR/web" && npm ci --include=dev --no-fund --no-audit && npm run build); then
      echo "  -> web UI built."
    else
      # Build failed: refuse to install when the bundle is stale or missing
      # (silently serving an old dist/ is how UI changes go missing).
      # A fresh dist/ with an unrelated build failure only warns.
      WEB_DIST="$(python3 - "$DIR" <<'EOF'
import sys
from pathlib import Path
root = Path(sys.argv[1])
src_dir = root / "web" / "src"
dist_index = root / "web" / "dist" / "index.html"
if not src_dir.is_dir():
    print("ok")
elif not dist_index.exists():
    print("missing")
else:
    newest = max((p.stat().st_mtime for p in src_dir.rglob("*") if p.is_file()), default=0.0)
    print("ok" if dist_index.stat().st_mtime >= newest else "stale")
EOF
)"
      if [ "$WEB_DIST" != "ok" ]; then
        echo "error: web UI build failed and web/dist is $WEB_DIST — fix the errors ('cd web && npm run build') and re-run ./install.sh."
        exit 1
      fi
      echo "warning: web UI build failed, but the existing web/dist is newer than web/src — continuing with the current bundle."
    fi
  else
    echo "warning: npm not found — web UI not built; install Node.js and run 'cd web && npm ci && npm run build' to enable 'workagent serve'."
  fi
fi

# Symlink compact harness skills from docs/skills/ into harness skill dirs.
if [ -d "$DIR/docs/skills" ]; then
  SEEN_SKILL_DIRS=""
  for target in "${HOME}/.agents/skills" "${HOME}/.gemini/skills"; do
    mkdir -p "$target"
    real_target="$(readlink -f "$target" 2>/dev/null || echo "$target")"
    case " $SEEN_SKILL_DIRS " in *" $real_target "*) continue ;; esac
    SEEN_SKILL_DIRS="$SEEN_SKILL_DIRS $real_target"
    for skill_dir in "$DIR"/docs/skills/workagent-*; do
      [ -f "$skill_dir/SKILL.md" ] || continue
      name="$(basename "$skill_dir")"
      dest="$target/$name"
      if [ -L "$dest" ] || [ ! -e "$dest" ]; then
        ln -sfn "$skill_dir" "$dest"
      else
        echo "warning: skipping skill symlink $dest (existing non-symlink)"
      fi
    done
  done
  echo "  -> harness skills symlinked."
fi

# Write install receipt (source hash) so `workagent doctor` can detect stale
# installs. Keep the hashing identical to src/workagent/doctor.py.
python3 -c "
import hashlib, json, datetime
from pathlib import Path
pkg = Path('$DIR') / 'src' / 'workagent'
d = hashlib.sha256()
for f in sorted(pkg.rglob('*.py')):
    if '.venv' in f.parts:
        continue
    d.update(f.relative_to(pkg).as_posix().encode())
    d.update(f.read_bytes())
receipt = Path.home() / '.local' / 'share' / 'workagent' / 'install-receipt.json'
receipt.parent.mkdir(parents=True, exist_ok=True)
receipt.write_text(json.dumps({'source_hash': d.hexdigest()[:12], 'installed_at': datetime.datetime.now().astimezone().isoformat(timespec='seconds'), 'source_dir': '$DIR'}, indent=2))
print('  -> install receipt:', d.hexdigest()[:12])
"

# Restart the user service when it is already running, so the daemon picks
# up the just-installed code (stale daemons 405 on routes added since start).
# When invoked via `workagent install` (WORKAGENT_DEFER_SERVICE_RESTART=1),
# defer the restart until the in-flight run row is finalized.
if command -v workagent &>/dev/null && command -v systemctl &>/dev/null; then
  if systemctl --user is-active --quiet workagent 2>/dev/null; then
    if [ "${WORKAGENT_DEFER_SERVICE_RESTART:-}" = "1" ]; then
      echo "==> Deferring workagent service restart (WORKAGENT_DEFER_SERVICE_RESTART=1)..."
      if [ -n "${WORKAGENT_DEFER_RESTART_FILE:-}" ]; then
        echo "restart" > "$WORKAGENT_DEFER_RESTART_FILE"
      fi
    else
      echo "==> Restarting workagent service..."
      workagent service restart || echo "warning: service restart failed — run 'workagent service restart' manually."
    fi
  fi
fi

# Verify installation (and the receipt self-check).
echo "==> Verifying..."
if command -v workagent &>/dev/null; then
  workagent --version
  workagent doctor || echo "  ! doctor reports stale/missing receipt (see above)."
else
  echo "  ✗ workagent not found in PATH after install."
  echo "    Ensure ~/.local/bin is in your PATH, then re-login or:"
  echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

if command -v cli-hub &>/dev/null; then
  REPO="$(git -C "$DIR" remote get-url origin 2>/dev/null || true)"
  cli-hub register workagent \
    --version "$VERSION" \
    --description "Launch AI agent harnesses in gitsmith worktrees from issue/PR links" \
    --group "git" \
    --source-path "$DIR" \
    ${REPO:+--repo "$REPO"} \
    --config-path "${HOME}/.config/workagent" \
    --uninstall "$DIR/uninstall.sh" \
    --reinstall "$DIR/install.sh" \
    --yes || true
fi

echo "==> Done. Run: workagent --help"
