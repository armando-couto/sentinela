#!/usr/bin/env bash
# Remove o agente do launchd. Não apaga os dados coletados.
set -euo pipefail

LABEL="com.sentinela.coletor"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Coletor removido."
