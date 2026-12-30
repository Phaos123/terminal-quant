#!/bin/bash
# Recrée le venv avec le Python de CE Mac (à lancer après une migration ou si l'app ne démarre plus).
# Versions exactes d'abord ; si elles n'existent pas pour ce Python (plus ancien, par exemple), versions compatibles.
installer_paquets() {
  venv/bin/python -m pip install -r requirements-lock.txt && return 0
  echo "⚠️ Versions exactes non disponibles pour ce Python : installation de versions compatibles."
  venv/bin/python -m pip install -r requirements.txt
}

main() {
  local PROJET PY c
  PROJET="$(cd "$(dirname "$0")/.." && pwd)"
  cd "$PROJET" || return 1
  PY=""
  for c in "$HOME/.homebrew/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
           "$(command -v python3 2>/dev/null)" /usr/bin/python3; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null && { PY="$c"; break; }
  done
  [ -n "$PY" ] || { echo "❌ Aucun Python 3.9+ trouvé (installez-le depuis python.org)."; return 1; }
  echo "Python utilisé : $PY ($("$PY" --version 2>&1))"
  # venv_ancien encore présent : réparation précédente interrompue. C'est lui le dernier environnement complet, pas venv.
  rm -rf venv_ancien_a_supprimer
  if [ -d venv_ancien ]; then rm -rf venv
  elif [ -d venv ]; then mv venv venv_ancien || return 1
  fi
  if "$PY" -m venv venv && venv/bin/python -m pip install --upgrade pip && installer_paquets; then
    # Renommé d'abord : une suppression interrompue ne doit pas passer pour une réparation interrompue
    [ -d venv_ancien ] && mv venv_ancien venv_ancien_a_supprimer && rm -rf venv_ancien_a_supprimer
    echo "✅ Réparé. Ouvrez « Terminal Quant »."
    open "$PROJET/Terminal Quant.app"
  else
    rm -rf venv; [ -d venv_ancien ] && mv venv_ancien venv
    echo "❌ Échec (connexion internet ?). Relancez ce script."
    return 1
  fi
}
main
read -n 1 -s -r -p "Appuyez sur une touche pour fermer"; echo
