#!/bin/bash
# Lance toutes les vérifications du projet : tests, linter (Ruff), types (mypy), failles connues (pip-audit).
# Usage : bash outils/verifier.sh        Code de sortie : 0 si tout est bon, 1 sinon.
# Une seule fois auparavant : venv/bin/python -m pip install -r requirements-dev.txt

PROJET="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJET" || exit 1
PY="$PROJET/venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "❌ venv absent ou cassé : lancez « outils/Réparer (nouveau Mac).command »."
  exit 1
fi

SORTIES="$(mktemp -d)" || exit 1
trap 'rm -rf "$SORTIES"' EXIT

tests() { "$PY" -m unittest discover -s tests -t .; }
linter() { "$PY" -m ruff check .; }
types() { "$PY" -m mypy; }
# Envoie seulement les noms et versions des paquets (aucune donnée du portefeuille) ; demande internet.
failles() { "$PY" -m pip_audit -r requirements-lock.txt --no-deps --disable-pip --progress-spinner off; }

CONTROLES=(tests linter types failles)
PIDS=()
for c in "${CONTROLES[@]}"; do  # en parallèle : aucun contrôle ne dépend d'un autre
  "$c" > "$SORTIES/$c" 2>&1 &
  PIDS+=($!)
done

ECHEC=0
for i in "${!CONTROLES[@]}"; do
  c="${CONTROLES[$i]}"
  if wait "${PIDS[$i]}"; then
    echo "✅ $c : $(grep -E '^(Ran |All checks|Success|No known)' "$SORTIES/$c" | tail -1)"
    grep -q 'skipped=' "$SORTIES/$c" && echo "   ⚠️ certains tests ont été ignorés"
  else
    ECHEC=1
    echo "❌ $c"
    sed 's/^/   /' "$SORTIES/$c"
  fi
done
exit $ECHEC
