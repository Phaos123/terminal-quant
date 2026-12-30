#!/bin/bash
# Retire la génération automatique quotidienne du rapport Quant.
# Lancement depuis le Terminal :  bash "outils/Désinstaller automatisation rapport.command"

LABEL="com.terminalquant.rapport-hebdo"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
rm -f "$PLIST"
echo "✅ Automatisation retirée. Le rapport ne sera plus généré automatiquement."
echo "   (auto_rapport_hebdo.sh reste dans outils/ ; tu peux le supprimer ou le garder pour un lancement manuel.)"
