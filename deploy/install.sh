#!/usr/bin/env bash
# Install Auto Deals MA as a systemd *user* service (no root needed). Re-running it is safe.
#   deploy/install.sh          install, enable and (re)start auto-deals.service
#   deploy/install.sh --print  only print the rendered unit
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
unit="auto-deals.service"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
uv="${UV:-$(command -v uv || echo "$HOME/.local/bin/uv")}"
uv="$(realpath -s "$uv")"  # tidy the path without resolving symlinks (uv self-update keeps the link)

render() {
  sed -e "s|@REPO@|$repo|g" -e "s|@UV@|$uv|g" -e '/^# Template:/d' "$here/$unit"
}

if [ "${1:-}" = "--print" ]; then
  render
  exit 0
fi

mkdir -p "$unit_dir"
render > "$unit_dir/$unit"
chmod 0644 "$unit_dir/$unit"
systemctl --user daemon-reload
systemctl --user enable "$unit"
# restart (not just start) so a changed unit or code takes effect on re-install
systemctl --user restart "$unit"

sleep 3
systemctl --user --no-pager status "$unit" | head -n 12 || true

if [ ! -d "$repo/browser-profile" ]; then
  echo
  echo "Note: no Facebook session yet - Facebook scrapes are skipped until you run:"
  echo "  cd $repo && uv run autodeals login-facebook"
fi
echo
echo "Auto Deals MA: http://127.0.0.1:8766"
echo "Logs:   journalctl --user -u auto-deals -f"
echo "Status: cd $repo && uv run autodeals status"
