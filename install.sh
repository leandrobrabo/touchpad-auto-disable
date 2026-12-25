#!/usr/bin/env bash
# Instalador do Touchpad Auto Disable para uso por usuário (sem sudo no script).
# Uso: ./install.sh [--no-deps] [--no-service] [--uninstall] [--help]
set -euo pipefail

APP_ID="touchpad-auto-disable"
APP_NAME="Touchpad Auto Disable"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$HOME/.local/share/$APP_ID"
APP_DIR="$APP_ROOT/app"
BIN_DIR="$HOME/.local/bin"
WRAPPER="$BIN_DIR/$APP_ID"
DESKTOP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
SYSTEMD_DIR="$HOME/.config/systemd/user"
SERVICE_NAME="$APP_ID.service"
PYTHON_BIN="${PYTHON_BIN:-python3}"

NO_DEPS=0
NO_SERVICE=0
DO_UNINSTALL=0

usage() {
    cat <<EOF
$APP_NAME — instalador

Uso: ./install.sh [opções]

  --no-deps       Não instala pacotes do sistema (útil se já tiver as dependências).
  --no-service    Instala os arquivos, mas não habilita/inicia o serviço systemd --user.
  --uninstall     Remove a instalação do usuário (mantém config.json e app.log).
  -h, --help      Mostra esta ajuda.

O script deve ser executado como seu usuário normal; ele usa sudo apenas para
instalar os pacotes do sistema. Variável opcional: PYTHON_BIN (padrão: python3).
EOF
}

for arg in "$@"; do
    case "$arg" in
        --no-deps) NO_DEPS=1 ;;
        --no-service) NO_SERVICE=1 ;;
        --uninstall) DO_UNINSTALL=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Opção desconhecida: $arg" >&2; usage; exit 2 ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    echo "ERRO: execute ./install.sh como seu usuário normal (não use sudo no script inteiro)." >&2
    echo "O script chama sudo apenas para instalar os pacotes do sistema." >&2
    exit 1
fi

if [ "$DO_UNINSTALL" -eq 1 ]; then
    exec "$SRC_DIR/uninstall.sh"
fi

SUDO=""
if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi

install_deps() {
    echo "==> Instalando dependências do sistema..."
    if command -v apt-get >/dev/null 2>&1; then
        $SUDO apt-get update
        $SUDO apt-get install -y python3-pyqt6 python3-pyudev xinput libnotify-bin
    elif command -v dnf >/dev/null 2>&1; then
        $SUDO dnf install -y python3-pyqt6 python3-pyudev xinput libnotify
    elif command -v pacman >/dev/null 2>&1; then
        $SUDO pacman -S --needed --noconfirm python-pyqt6 python-pyudev xinput libnotify
    elif command -v zypper >/dev/null 2>&1; then
        $SUDO zypper --non-interactive install python3-PyQt6 python3-pyudev xinput-tools libnotify-tools
    else
        echo "AVISO: gerenciador de pacotes não reconhecido. Instale manualmente:" >&2
        echo "  PyQt6, pyudev, xinput e notify-send (libnotify)." >&2
        return 0
    fi
}

if [ "$NO_DEPS" -eq 0 ]; then
    install_deps
else
    echo "==> --no-deps: pulando instalação de pacotes do sistema."
fi

echo "==> Verificando dependências Python..."
if ! "$PYTHON_BIN" -c 'import PyQt6, pyudev' >/dev/null 2>&1; then
    cat >&2 <<EOF
ERRO: $PYTHON_BIN não conseguiu importar PyQt6 e pyudev.

Instale os pacotes do sistema:
  Debian/Ubuntu : sudo apt install python3-pyqt6 python3-pyudev xinput libnotify-bin
  Fedora        : sudo dnf install python3-pyqt6 python3-pyudev xinput libnotify
  Arch          : sudo pacman -S python-pyqt6 python-pyudev xinput libnotify

Em distribuições antigas sem python3-pyqt6, instale PyQt6 via pip/venv e rode:
  PYTHON_BIN=/caminho/do/venv/bin/python ./install.sh --no-deps
EOF
    exit 1
fi
if ! command -v xinput >/dev/null 2>&1; then
    echo "AVISO: 'xinput' não encontrado. No X11 o controle falhará; no GNOME Wayland será usado gsettings." >&2
fi
if ! command -v notify-send >/dev/null 2>&1; then
    echo "AVISO: 'notify-send' não encontrado; as notificações desktop ficarão limitadas à bandeja." >&2
fi

echo "==> Parando serviço existente (se houver)..."
systemctl --user stop "$SERVICE_NAME" >/dev/null 2>&1 || true

echo "==> Copiando arquivos para $APP_DIR..."
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR"
cp -R "$SRC_DIR/touchpad_auto_disable" "$SRC_DIR/assets" "$APP_DIR/"
cp "$SRC_DIR/README.md" "$SRC_DIR/LICENSE" "$APP_DIR/" 2>/dev/null || true
find "$APP_DIR" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true

echo "==> Criando executável em $WRAPPER..."
mkdir -p "$BIN_DIR"
PYTHON_ABS="$(command -v "$PYTHON_BIN")"
cat > "$WRAPPER" <<EOF
#!/bin/sh
# Gerado por install.sh — inicia o Touchpad Auto Disable.
APP_DIR="$APP_DIR"
export PYTHONPATH="\$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PYTHON_ABS" -m touchpad_auto_disable "\$@"
EOF
chmod 755 "$WRAPPER"

echo "==> Instalando ícone e atalho no menu de aplicativos..."
mkdir -p "$ICON_DIR" "$DESKTOP_DIR"
cp "$SRC_DIR/assets/$APP_ID.svg" "$ICON_DIR/$APP_ID.svg"
sed "s|^Exec=.*|Exec=\"$WRAPPER\"|" "$SRC_DIR/assets/$APP_ID.desktop" > "$DESKTOP_DIR/$APP_ID.desktop"
chmod 644 "$ICON_DIR/$APP_ID.svg" "$DESKTOP_DIR/$APP_ID.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true

echo "==> Instalando serviço systemd de usuário..."
mkdir -p "$SYSTEMD_DIR"
cp "$SRC_DIR/assets/$APP_ID.service" "$SYSTEMD_DIR/$SERVICE_NAME"
chmod 644 "$SYSTEMD_DIR/$SERVICE_NAME"

SERVICE_STATUS="não habilitado (--no-service)"
if [ "$NO_SERVICE" -eq 0 ]; then
    if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user daemon-reload
        # Leva variáveis gráficas da sessão atual para o ambiente do systemd --user.
        for var in DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE DBUS_SESSION_BUS_ADDRESS; do
            if [ -n "${!var:-}" ]; then
                systemctl --user import-environment "$var" >/dev/null 2>&1 || true
            fi
        done
        if systemctl --user enable --now "$SERVICE_NAME"; then
            SERVICE_STATUS="habilitado e iniciado"
        else
            SERVICE_STATUS="instalado, mas falhou ao iniciar (veja: journalctl --user -u $SERVICE_NAME)"
            echo "AVISO: não foi possível iniciar o serviço agora." >&2
        fi
    else
        SERVICE_STATUS="instalado, mas systemd --user indisponível neste ambiente"
        echo "AVISO: systemd --user indisponível; o serviço foi copiado mas não foi habilitado." >&2
    fi
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) PATH_OK=1 ;;
    *) PATH_OK=0 ;;
esac

cat <<EOF

============================================================
 $APP_NAME instalado com sucesso!
============================================================
  Executável : $WRAPPER
  Aplicativo : menu de aplicativos → "$APP_NAME"
  Código     : $APP_DIR
  Serviço    : $SERVICE_STATUS
  Config     : ~/.config/$APP_ID/config.json
  Log        : ~/.local/share/$APP_ID/app.log

Comandos úteis:
  $APP_ID                 # abre a interface gráfica
  $APP_ID --daemon        # executa o daemon em primeiro plano
  systemctl --user status $SERVICE_NAME
  systemctl --user restart $SERVICE_NAME
  journalctl --user -u $SERVICE_NAME -f

A GUI conecta-se automaticamente ao daemon em execução. Se o serviço não
estiver ativo, ela funciona em modo integrado. Para iniciar a GUI minimizada
na bandeja, marque "Iniciar com o sistema" nas configurações.
EOF
if [ "$PATH_OK" -eq 0 ]; then
    echo
    echo "NOTA: $BIN_DIR não está no seu PATH. Adicione ao ~/.bashrc/~/.zshrc:"
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
