#!/usr/bin/env bash
set -euo pipefail

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="auto-deals.service"

systemctl --user disable --now "$unit" 2>/dev/null || true
rm -f "$unit_dir/$unit"
systemctl --user daemon-reload
systemctl --user reset-failed "$unit" 2>/dev/null || true
echo "Auto Deals MA service removed (your data and Facebook profile were not touched)."
