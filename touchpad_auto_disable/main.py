"""Ponto de entrada unificado: GUI (padrão) ou daemon (--daemon)."""
from __future__ import annotations

import argparse
import logging
import sys

from .config import APP_NAME, APP_VERSION
from .logging_setup import setup_logging

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="touchpad-auto-disable",
        description="Desativa automaticamente o touchpad quando um mouse USB/Bluetooth é conectado.",
    )
    parser.add_argument("--daemon", action="store_true", help="Executa sem interface gráfica (serviço systemd --user).")
    parser.add_argument("--minimized", action="store_true", help="Inicia a interface minimizada na bandeja do sistema.")
    parser.add_argument("--debug", action="store_true", help="Ativa log detalhado (DEBUG).")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(debug=args.debug)

    if args.daemon:
        from .daemon import run_daemon

        return run_daemon()

    try:
        from .gui import run_gui
    except ImportError as exc:
        log.error("PyQt6 não está disponível: %s", exc)
        print(
            "ERRO: PyQt6 não está instalado. Instale 'python3-pyqt6' (Debian/Ubuntu/Fedora) "
            "ou 'python-pyqt6' (Arch), ou execute ./install.sh.",
            file=sys.stderr,
        )
        return 1
    try:
        return run_gui(force_minimized=args.minimized)
    except Exception as exc:  # pragma: no cover - proteção de último nível
        log.exception("Erro fatal na interface gráfica")
        print(f"ERRO: {exc}. Consulte o log em ~/.local/share/{'touchpad-auto-disable'}/app.log", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
