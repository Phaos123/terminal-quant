# -*- coding: utf-8 -*-
"""Utilitaires d'écriture et de sérialisation de fichiers, et presse-papiers (stdlib uniquement)."""
from __future__ import annotations

import logging
import math
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

log = logging.getLogger("dashboard.io")


def json_propre(obj):
    """Convertit les scalaires numpy/pandas (sans importer numpy) et remplace NaN/inf par None."""
    if isinstance(obj, dict):
        return {str(k): json_propre(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_propre(v) for v in obj]
    if type(obj).__module__.startswith("numpy") and hasattr(obj, "item"):
        obj = obj.item()
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def ecrire_atomique(chemin: Path | str, contenu: str, encoding: str = "utf-8") -> None:
    """Écrit `contenu` dans un fichier temporaire du même dossier puis le substitue
    au fichier cible (os.replace est atomique) : un plantage ne laisse jamais un
    fichier à moitié écrit."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(chemin.parent), prefix=chemin.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(contenu)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, chemin)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sauvegarder_copie(chemin: Path, dossier: Path, maximum: int) -> None:
    """Copie horodatée de `chemin` avant sa modification ; les `maximum` dernières sont gardées. Lève OSError si la copie
    échoue ; le nettoyage des anciennes n'est pas bloquant."""
    if not chemin.exists():
        return
    dossier.mkdir(parents=True, exist_ok=True)
    while True:  # microsecondes : deux enregistrements rapprochés gardent chacun leur copie
        copie = dossier / f"{chemin.stem}_{datetime.now():%Y%m%d_%H%M%S_%f}{chemin.suffix}"
        if not copie.exists():
            break
    try:
        shutil.copy2(chemin, copie)
    except OSError:
        copie.unlink(missing_ok=True)
        raise
    try:
        for vieille in sorted(dossier.glob(f"{chemin.stem}_*{chemin.suffix}"))[:-maximum]:
            vieille.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Nettoyage des anciennes sauvegardes impossible : %s", exc)


def copier_presse_papiers(texte: str) -> None:
    """Copie `texte` dans le presse-papiers de macOS. Lève OSError ou subprocess.SubprocessError en cas d'échec."""
    # Une app lancée depuis le Finder n'a pas de langue définie : pbcopy lirait l'UTF-8 comme du Mac Roman (« é » abîmés)
    subprocess.run(["/usr/bin/pbcopy"], input=texte.encode("utf-8"), env={"LC_CTYPE": "UTF-8"}, check=True, timeout=10,
                   capture_output=True)
