#!/bin/bash
# Génère un rapport sans ouvrir l'app (même chose que le bouton « Actualiser le rapport »).
PROJET="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJET"
if [ ! -x venv/bin/python3 ]; then echo "❌ venv cassé : lancez « Réparer (nouveau Mac).command »."
else venv/bin/python3 generateur_rapport.py; fi
read -n 1 -s -r -p "Appuyez sur une touche pour fermer"; echo
