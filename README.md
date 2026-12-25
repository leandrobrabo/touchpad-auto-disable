# Touchpad Auto Disable

Aplicativo para Linux que **desativa automaticamente o touchpad quando um mouse USB ou Bluetooth é conectado** e o **reativa quando o último mouse é desconectado**. Funciona com interface gráfica moderna em PyQt6, ícone na bandeja, notificações desktop e um daemon leve baseado em eventos udev (sem polling).

![Interface clara](docs/screenshot-light.png)

> Captura gerada em ambiente de teste X11 com um mouse USB e um touchpad Synaptics.

## Recursos

- Detecção por eventos do kernel via **udev/pyudev** (`ID_INPUT_MOUSE=1`, `ID_INPUT_TOUCHPAD=1`), sem polling.
- Vários mouses simultâneos: o touchpad só é desativado enquanto houver **pelo menos um mouse ativo**.
- Touchpads nunca contam como mouse; trackpoints, touchscreens, mesas digitalizadoras e joysticks são ignorados.
- Controle automático do ambiente gráfico:
  - **X11:** `xinput disable <id>` / `xinput enable <id>`;
  - **GNOME Wayland (ou fallback no GNOME X11):** `gsettings set org.gnome.desktop.peripherals.touchpad send-events 'disabled-on-external-mouse'`.
- Interface com status em tempo real, lista de dispositivos (nome, tipo, status), switch de automação, botão **Forçar reativação do touchpad**, bandeja do sistema, notificações e tema claro/escuro seguindo o sistema.
- Configuração persistente em `~/.config/touchpad-auto-disable/config.json`.
- Daemon sem Qt + serviço **systemd --user**, com a GUI conectando-se a ele por socket Unix local.
- Log rotativo em `~/.local/share/touchpad-auto-disable/app.log`.
- Tratamento de erros com mensagens claras (xinput ausente, sessão sem suporte, permissão negada, servidor X inacessível).

## Requisitos

- Linux com udev/eudev e Python 3.10+.
- Dependências Python: **PyQt6** e **pyudev**.
- Dependências do sistema: **xinput** (X11), **gsettings** (GNOME) e **notify-send** (notificações; opcional, pacote `libnotify`/`libnotify-bin`).
- Sessão gráfica X11 ou GNOME Wayland. Veja [Limitações do Wayland](#limitações-do-wayland).

## Instalação

### Instalação automática (recomendada)

```bash
cd touchpad-auto-disable
chmod +x install.sh uninstall.sh run.py
./install.sh
```

O script:

1. instala os pacotes do sistema com `sudo` (apenas essa etapa usa sudo);
2. copia o aplicativo para `~/.local/share/touchpad-auto-disable/app`;
3. cria o executável `~/.local/bin/touchpad-auto-disable`;
4. instala o ícone e o atalho `.desktop` no menu de aplicativos;
5. instala e **habilita/inicia** o serviço `touchpad-auto-disable.service` em `systemd --user`.

Opções: `./install.sh --no-deps` (não instala pacotes), `./install.sh --no-service` (não habilita o serviço), `./install.sh --uninstall` / `./uninstall.sh` (remove a instalação, preservando configuração e log).

> Se `~/.local/bin` não estiver no `PATH`, adicione `export PATH="$HOME/.local/bin:$PATH"` ao seu `~/.bashrc`/`~/.zshrc`. O atalho do menu funciona independentemente disso.

### Ubuntu / Debian

```bash
sudo apt update
sudo apt install -y python3-pyqt6 python3-pyudev xinput libnotify-bin
./install.sh --no-deps
```

- Ubuntu 24.04+, Debian 12+ e derivados possuem `python3-pyqt6` nos repositórios.
- Em distribuições mais antigas sem `python3-pyqt6`, crie um ambiente virtual e aponte o instalador para ele:

```bash
sudo apt install -y python3-venv python3-pyudev xinput libnotify-bin
python3 -m venv ~/.local/share/touchpad-auto-disable/venv
~/.local/share/touchpad-auto-disable/venv/bin/pip install PyQt6 pyudev
PYTHON_BIN=~/.local/share/touchpad-auto-disable/venv/bin/python ./install.sh --no-deps
```

### Fedora

```bash
sudo dnf install -y python3-pyqt6 python3-pyudev xinput libnotify
./install.sh --no-deps
```

### Arch Linux / Manjaro / BigLinux

```bash
sudo pacman -S --needed python-pyqt6 python-pyudev xinput libnotify
./install.sh --no-deps
```

### Executar direto do repositório (sem instalar)

```bash
# X11: certifique-se de ter PyQt6, pyudev e xinput instalados
./run.py                 # interface gráfica
./run.py --minimized     # inicia na bandeja (se disponível)
./run.py --daemon        # daemon em primeiro plano
./run.py --debug         # log detalhado
./run.py --version
```

## Uso

### Interface gráfica

- **Status:** mostra em tempo real uma das mensagens:
  - `Mouse conectado — Touchpad desativado`
  - `Nenhum mouse — Touchpad ativo`
  - `Automação desativada`, `Mouse conectado — Touchpad reativado manualmente`, `Nenhum touchpad detectado` ou uma mensagem de erro.
- **Automação (switch):** liga/desliga a automação. Desligada, o touchpad permanece ativo; a preferência é persistida.
- **Dispositivos detectados:** nome, tipo (`Mouse USB`, `Mouse Bluetooth`, `Mouse externo`, `Touchpad`), barramento/caminho e status (`Ativo`, `Ignorado`, `Desativado`). Em cada mouse há o botão **Ignorar** / **Usar novamente**.
- **Forçar reativação do touchpad:** reativa o touchpad imediatamente mesmo com mouse conectado. O estado forçado vale até a próxima mudança de dispositivos (conectar/desconectar mouse ou touchpad) ou até a automação ser desligada e religada.
- **Atualizar:** reenumera os dispositivos (útil após suspensão/retomada).
- **Configurações (engrenagem):**
  - iniciar com o sistema (autostart via `~/.config/autostart/touchpad-auto-disable.desktop`);
  - notificações desktop on/off;
  - iniciar minimizado na bandeja;
  - atraso de detecção em ms (0–10000) para agrupar eventos udev;
  - lista de dispositivos ignorados (termos/trechos do nome ou caminho, sem diferenciar maiúsculas/minúsculas; curingas `*`, `?`, `[]` aceitos).
- **Bandeja do sistema:** clique simples/duplo abre o painel; menu com Abrir painel, Automação, Forçar reativação, Configurações e Sair.
- **Fechar a janela (X):** a GUI continua na bandeja. **Sair** encerra tudo: no modo daemon envia `shutdown` ao serviço e restaura o touchpad; no modo integrado encerra o motor e restaura o touchpad.
- **Tema:** claro/escuro detectado pelo Qt (portal/estilo do sistema) com fallback para `gsettings`/`GTK_THEME`; muda em tempo real quando o sistema muda de tema.

### Daemon e systemd --user

O daemon (`touchpad-auto-disable --daemon`) não importa PyQt6, consome apenas eventos udev e expõe um socket Unix em `$XDG_RUNTIME_DIR/touchpad-auto-disable/daemon.sock` (permissão `0600`).

```bash
systemctl --user status touchpad-auto-disable.service
systemctl --user restart touchpad-auto-disable.service
systemctl --user stop touchpad-auto-disable.service
journalctl --user -u touchpad-auto-disable.service -f
```

- A GUI detecta o daemon automaticamente e passa a usá-lo (status e eventos em tempo real via socket). Se o serviço não estiver ativo, a GUI executa o mesmo motor de forma integrada.
- Apenas uma instância controla o touchpad por vez (trava `flock` em `engine.lock`).
- O serviço é reiniciado automaticamente em caso de falha (`Restart=on-failure`), mas não após um `shutdown` solicitado pela GUI.
- Se o systemd não tiver `DISPLAY`/`WAYLAND_DISPLAY`, o daemon tenta descobrir a sessão X11/Wayland local automaticamente. O instalador também importa as variáveis da sessão atual.
- Alterações manuais no `config.json` podem ser aplicadas com `systemctl --user kill -s HUP touchpad-auto-disable.service` ou reiniciando o serviço.

### Configuração

Arquivo: `~/.config/touchpad-auto-disable/config.json`

```json
{
  "automation_enabled": true,
  "autostart": false,
  "start_minimized": false,
  "notifications": true,
  "detection_delay_ms": 350,
  "ignored_devices": [
    "Logitech",
    "HyperX*"
  ],
  "version": 1
}
```

| Campo | Descrição |
|---|---|
| `automation_enabled` | Liga/desliga a automação. |
| `autostart` | Inicia a GUI minimizada no login (arquivo XDG de autostart). |
| `start_minimized` | Abre a GUI apenas na bandeja. |
| `notifications` | Notificações desktop ao conectar/desconectar mouse. |
| `detection_delay_ms` | Atraso (ms) para agrupar eventos udev; `0` age imediatamente. |
| `ignored_devices` | Padrões de mouses que não devem desativar o touchpad. |

Arquivo inválido ou ausente: o aplicativo usa os padrões e registra um aviso no log, sem travar. A gravação é atômica (arquivo temporário + `os.replace`).

## Como funciona

```text
eventos udev (/dev/input/eventX)
        │  ID_INPUT_MOUSE=1 e não ID_INPUT_TOUCHPAD/TOUCHSCREEN/POINTINGSTICK...
        ▼
UdevDetector (detector.py) ── snapshot imutável ──► AutomationEngine (engine.py)
                                                          │ debounce (detection_delay_ms)
                                                          │ regras: mouses ativos? ignorados? forçado?
                                                          ▼
                                            TouchpadController (controller.py)
                                            ├─ X11: xinput disable/enable <id>
                                            └─ GNOME: gsettings send-events
                                                          │
                                   ┌──────────────────────┴──────────────────────┐
                                   ▼                                             ▼
                         GUI PyQt6 (gui.py)                            Daemon + systemd (daemon.py)
                         modo integrado ou cliente IPC                 notificações e socket local
```

### Estrutura de arquivos

```text
touchpad-auto-disable/
├── install.sh / uninstall.sh
├── run.py                       # launcher direto do repositório
├── requirements.txt / pyproject.toml
├── assets/
│   ├── touchpad-auto-disable.svg
│   ├── touchpad-auto-disable.desktop
│   └── touchpad-auto-disable.service
├── touchpad_auto_disable/
│   ├── main.py                  # entry point / CLI
│   ├── gui.py                   # janela, bandeja, diálogo, tema, ações
│   ├── theme.py                 # paletas, QSS e ícones desenhados
│   ├── engine.py                # regras de automação, debounce, notificações
│   ├── detector.py              # udev/pyudev: mouses e touchpads
│   ├── controller.py            # xinput, gsettings e detecção de sessão
│   ├── daemon.py                # daemon sem Qt + servidor Unix socket
│   ├── ipc.py                   # cliente, assinatura de eventos e trava
│   ├── config.py                # config.json, caminhos XDG, ignorados
│   ├── autostart.py             # .desktop de autostart
│   ├── notifications.py         # notify-send
│   └── logging_setup.py         # log rotativo
├── tests/                       # 56 testes automatizados (pytest)
└── README.md
```

## Limitações do Wayland

Não existe uma API universal no Wayland para um processo de usuário desligar/ligar o touchpad de forma independente do compositor. Por isso:

- **GNOME Wayland:** suportado via `gsettings`. No modo automático o app usa `send-events = 'disabled-on-external-mouse'`; ao forçar reativação ou ao usar mouses ignorados, usa `'enabled'`/`'disabled'` explicitamente.
- **Outros ambientes Wayland (KDE Plasma, Sway, Hyprland etc.):** a GUI mostra uma mensagem clara de indisponibilidade e orienta a usar X11 ou GNOME Wayland. O monitoramento udev continua funcionando, mas o controle do touchpad não é aplicado.
- **X11:** funciona em qualquer gerenciador de janelas com `xinput` (XFCE, KDE, GNOME, i3, etc.). No GNOME X11, se `xinput` faltar, o app tenta o fallback via `gsettings`.

## Tratamento de erros e log

- Log rotativo (512 KiB × 3 arquivos) em `~/.local/share/touchpad-auto-disable/app.log`.
- `xinput` ausente: mensagem com os pacotes a instalar; no GNOME tenta `gsettings` como fallback.
- `xinput` sem acesso ao X11: mensagem pedindo verificação de `DISPLAY`/`XAUTHORITY`.
- Permissão negada: mensagem específica na GUI e no log.
- Falha ao aplicar o estado: o status fica em erro (`Falha ao controlar o touchpad`) com o motivo e o touchpad aparece como `Estado desconhecido`.
- `pyudev` ausente ou monitor udev inacessível: a GUI mostra erro de inicialização; o daemon registra e sai com código diferente de zero.
- Notificações: `notify-send` quando disponível; na GUI integrada usa a bandeja como fallback. `TOUCHPAD_AUTO_DISABLE_NO_NOTIFY=1` desativa notificações (útil em testes).

## Testes

### Automatizados

```bash
python3 -m venv .venv
.venv/bin/pip install PyQt6 pyudev pytest
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest
```

Cobertura: classificação udev e eventos add/remove/change; parser real de `xinput list --long` (inclusive touchpad desativado como `[floating slave]`); ciclo de vida/idempotência/restauração do XInput e GSettings; detecção de sessão; regras do motor (múltiplos mouses, ignorados, debounce, automação desligada, reativação forçada, falhas de backend); IPC do daemon (status, eventos, comandos, trava, shutdown); autostart e notificações; GUI offscreen (status, linhas de dispositivo, configurações, modos integrado e daemon).

### Roteiro manual (hardware real)

1. **Instalação:** rode `./install.sh`; verifique `systemctl --user status touchpad-auto-disable.service` e abra o app pelo menu.
2. **Sem mouse:** desconecte todos os mouses; o status deve ser `Nenhum mouse — Touchpad ativo` e o touchpad deve mover o cursor.
3. **Mouse USB:** conecte um mouse USB. Em até ~0,5 s (delay padrão 350 ms) o status muda para `Mouse conectado — Touchpad desativado`, o touchpad para de mover o cursor e uma notificação aparece. Confira com `xinput list-props <id> | grep "Device Enabled"` → `0`.
4. **Mouse Bluetooth:** repita com um mouse Bluetooth; o tipo deve aparecer como `Mouse Bluetooth`.
5. **Dois mouses:** com dois conectados, desconecte um; o touchpad deve continuar desativado e a notificação deve informar que ainda há 1 mouse. Desconecte o último; o touchpad deve voltar a funcionar.
6. **Forçar reativação:** com um mouse conectado, clique em **Forçar reativação do touchpad**; o touchpad volta a funcionar e o botão fica desabilitado. Desconecte e reconecte o mouse: a automação volta a desativar o touchpad.
7. **Ignorar dispositivo:** clique em **Ignorar** no mouse; o touchpad deve ser reativado (se for o único) e o mouse aparece como `Ignorado`. Use **Usar novamente** para reverter.
8. **Automação:** desligue o switch; o touchpad fica ativo mesmo com mouse. Religue; o estado é reaplicado imediatamente. Reinicie a GUI e confirme a persistência.
9. **Bandeja e notificações:** feche a janela (X); a GUI continua na bandeja. Teste o menu contextual. Marque "Iniciar com o sistema" e "Iniciar minimizado", faça logout/login e confirme o início automático.
10. **Daemon:** com o serviço ativo, abra a GUI e veja o backend/status; desconecte o mouse e confirme a atualização em tempo real. Pare o serviço (`systemctl --user stop ...`) e reabra a GUI: ela deve funcionar em modo integrado. Com a GUI em modo daemon, clique em **Sair**: o serviço deve encerrar e o touchpad ser restaurado.
11. **Falha de backend:** rode `PATH=/usr/bin:/bin ./run.py` em um sistema sem `xinput` (ou teste em KDE Wayland) e confirme a mensagem clara no banner de erro e no log.
12. **Tema:** altere o tema claro/escuro do sistema; a janela deve acompanhar.

Dica para observar eventos durante os testes:

```bash
udevadm monitor --udev --subsystem-match=input
```

## Solução de problemas

- **“Controle do touchpad indisponível” no X11:** instale `xinput` e confirme `echo $DISPLAY`, `echo $XAUTHORITY` e `xinput list` no mesmo usuário/sessão.
- **Serviço systemd não controla o touchpad:** veja `journalctl --user -u touchpad-auto-disable.service -n 80`; garanta que o serviço roda na mesma sessão gráfica do usuário (não como root) e que `DISPLAY`/`XAUTHORITY` estão disponíveis. Reinicie o serviço após o login.
- **Wayland KDE/Sway/Hyprland:** use uma sessão X11 ou GNOME Wayland; veja [Limitações do Wayland](#limitações-do-wayland).
- **Touchpad não aparece:** confirme `ID_INPUT_TOUCHPAD=1` com `udevadm info /sys/class/input/eventX` e verifique se o touchpad está habilitado na BIOS/sessão.
- **Dois ícones/duas instâncias:** apenas uma GUI abre por vez; o daemon e a GUI compartilham a mesma trava de motor.

## Licença

MIT — veja [LICENSE](LICENSE).
