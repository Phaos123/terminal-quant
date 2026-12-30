#!/bin/bash
# Génère le rapport Quant sans ouvrir l'app (même chose que « Actualiser le rapport »).
# Lancé automatiquement par launchd chaque jour à 18 h 30 et à l'ouverture de session (voir « Installer automatisation
# rapport.command »), avec --si-manquant : ne fait rien si un rapport existe depuis le dernier 18 h 30 d'un jour de semaine.
# Le week-end, les cours ne bougent pas : le rapport du vendredi suffit, et n'est rattrapé que s'il manque.
# Peut aussi être lancé à la main : bash "outils/auto_rapport_hebdo.sh"

umask 077  # journaux et rapports lisibles par vous seul

PROJET="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJET" || exit 1

LOG="$PROJET/logs/auto_rapport.log"
PY="$PROJET/venv/bin/python3"
mkdir -p "$PROJET/logs"

# Sur Mac Apple Silicon, toujours en arm64 (comme Terminal Quant.app)
ARCH=()
[ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ] && ARCH=(/usr/bin/arch -arm64)

horodatage() { date "+%Y-%m-%d %H:%M:%S"; }
notifier() {
  /usr/bin/osascript -e "display notification \"$1\" with title \"Terminal Quant\" sound name \"Basso\"" >/dev/null 2>&1
}

# Vrai si un rapport existe depuis le dernier 18 h 30 passé (celui d'hier avant 18 h 30), samedi et dimanche ramenés au
# vendredi. Les noms de fichiers portent la date et l'heure : l'ordre alphabétique suffit.
rapport_a_jour() {
  local recul=0 jour seuil fichier nom
  [[ "$(date "+%H%M")" < "1830" ]] && recul=1
  case "$(date "-v-${recul}d" "+%u")" in
    6) recul=$((recul + 1)) ;;
    7) recul=$((recul + 2)) ;;
  esac
  jour="$(date "-v-${recul}d" "+%Y-%m-%d")"
  seuil="data_dashboard_${jour}_183000.json"
  for fichier in "$PROJET"/rapports/data_dashboard_*.json; do
    nom="${fichier##*/}"
    [ -f "$fichier" ] && [[ ! "$nom" < "$seuil" ]] && return 0
  done
  return 1
}

SI_MANQUANT=""
[ "$1" = "--si-manquant" ] && SI_MANQUANT=1
[ -n "$SI_MANQUANT" ] && rapport_a_jour && exit 0

# Garde le journal court
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 500000 ]; then
  tail -n 400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi

echo "=== $(horodatage) Génération automatique : début ===" >> "$LOG"

if [ ! -x "$PY" ]; then
  echo "$(horodatage) venv absent ou cassé" >> "$LOG"
  notifier "Rapport automatique impossible : environnement Python cassé. Lancez « Réparer (nouveau Mac) »."
  exit 1
fi

# Au réveil de veille, le réseau peut mettre un moment à revenir : on attend jusqu'à 2 minutes.
for _ in $(seq 1 12); do
  /usr/bin/curl -s -o /dev/null -m 5 https://query1.finance.yahoo.com && break
  sleep 10
done

# Deux essais (réseau capricieux, ou génération manuelle déjà en cours grâce au verrou du générateur)
for essai in 1 2; do
  if [ -n "$SI_MANQUANT" ] && rapport_a_jour; then  # généré entre-temps depuis l'app
    echo "=== $(horodatage) Rapport déjà généré : rien à faire ===" >> "$LOG"
    exit 0
  fi
  echo "$(horodatage) Essai $essai" >> "$LOG"
  if "${ARCH[@]}" "$PY" generateur_rapport.py >> "$LOG" 2>&1; then
    echo "=== $(horodatage) Génération automatique : terminée ===" >> "$LOG"
    exit 0   # le générateur envoie lui-même la notification de fin
  fi
  [ "$essai" -eq 1 ] && sleep 120
done

echo "=== $(horodatage) Génération automatique : ÉCHEC ===" >> "$LOG"
notifier "Échec du rapport automatique (voir logs/auto_rapport.log). Actualisez le rapport dans Terminal Quant."
exit 1
