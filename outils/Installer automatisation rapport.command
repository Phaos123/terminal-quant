#!/bin/bash
# Installe la génération automatique du rapport Quant : du lundi au vendredi à 18 h 30 (heure du Mac),
# avec rattrapage à l'ouverture de session si le rapport de 18 h 30 a été manqué.
# La tâche se lance aussi le week-end, mais le script ne fait alors rien, sauf si le rapport du vendredi manque.
# « hebdo » reste dans les noms (script, tâche) : les changer laisserait l'ancienne tâche active à côté de la nouvelle.
# À placer dans le dossier outils/ du projet, à côté de auto_rapport_hebdo.sh.
# Lancement depuis le Terminal :  bash "outils/Installer automatisation rapport.command"

PROJET="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$PROJET/outils/auto_rapport_hebdo.sh"
LABEL="com.terminalquant.rapport-hebdo"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAINE="gui/$(id -u)"

if [ ! -f "$SCRIPT" ]; then
  echo "❌ auto_rapport_hebdo.sh introuvable dans $PROJET/outils/"
  exit 1
fi
if [ ! -f "$PROJET/generateur_rapport.py" ]; then
  echo "❌ generateur_rapport.py introuvable dans $PROJET : ce fichier doit être dans le dossier outils/ du projet."
  exit 1
fi

chmod +x "$SCRIPT"
xattr -d com.apple.quarantine "$SCRIPT" 2>/dev/null
mkdir -p "$HOME/Library/LaunchAgents" "$PROJET/logs"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$SCRIPT</string>
    <string>--si-manquant</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>18</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$PROJET/logs/launchd_rapport.log</string>
  <key>StandardErrorPath</key>
  <string>$PROJET/logs/launchd_rapport.log</string>
</dict>
</plist>
EOF

if ! /usr/bin/plutil -lint "$PLIST" >/dev/null; then
  echo "❌ Le fichier de planification est invalide : $PLIST"
  exit 1
fi

# (Ré)installation propre
launchctl bootout "$DOMAINE/$LABEL" 2>/dev/null
if ! launchctl bootstrap "$DOMAINE" "$PLIST"; then
  echo "❌ macOS a refusé l'installation. Réessayez, ou redémarrez le Mac puis relancez ce fichier."
  exit 1
fi

echo ""
echo "✅ Automatisation installée : rapport généré du lundi au vendredi à 18 h 30."
echo "   • Mac en veille à 18 h 30 → le rapport se génère au réveil."
echo "   • Mac éteint ou session fermée → le rapport se génère à la prochaine ouverture de session."
echo "   • Journal : $PROJET/logs/auto_rapport.log"
echo ""
echo "État de la planification :"
launchctl print "$DOMAINE/$LABEL" 2>/dev/null | grep -E "state|path =" | head -3
echo ""
echo "Pour tester tout de suite (génère un vrai rapport) :  bash \"$SCRIPT\""
echo "Tu peux fermer cette fenêtre."
