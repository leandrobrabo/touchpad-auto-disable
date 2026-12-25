#!/usr/bin/env bash
# Desinstalador do Touchpad Auto Disable (remove arquivos do usuário; mantém config e log).
set -euo pipefail

APP_ID="touchpad-auto-disable"
APP_ROOT="$HOME/.local/share/$APP_ID"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
SYSTEMD_DIR="$HOME/.config/systemd/user"
AUTOSTART="$HOME/.config/autostart/$APP_ID.desktop"

if [ "$(id -u)" -eq 0 ]; then
    echo "ERRO: execute ./uninstall.sh como seu usuário normal." >&2
    exit 1
fi

echo "==> Parando e desabilitando serviço..."
if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user disable --now "$APP_ID.service" >/dev/null 2>&1 || true
    systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

echo "==> Removendo arquivos instalados..."
rm -f "$SYSTEMD_DIR/$APP_ID.service"
rm -f "$DESKTOP_DIR/$APP_ID.desktop"
rm -f "$ICON_DIR/$APP_ID.svg"
rm -f "$BIN_DIR/$APP_ID"
rm -f "$AUTOSTART"
rm -rf "$APP_ROOT/app"
rmdir "$APP_ROOT" 2>/dev/null || true

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true

cat <<EOF
$APP_ID desinstalado.

Preservados (remova manualmente se desejar):
  ~/.config/$APP_ID/config.json
  ~/.local/share/$APP_ID/app.log
EOF
