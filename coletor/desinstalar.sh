#!/usr/bin/env bash
# Remove o agente do launchd. Não apaga os dados coletados.
set -euo pipefail

LABEL="com.sentinela.coletor"
# Tenta os dois dominios: gui/ (com sessao grafica) e user/ (SSH puro).
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootout "user/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Coletor removido."
