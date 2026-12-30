# -*- coding: utf-8 -*-
"""
Notes personnelles par ligne : thèse, condition de sortie, date de révision (notes_positions.json, à la racine).

Indépendantes de positions.csv et des rapports : la note d'une ligne vendue reste dans le fichier. Mêmes protections que
positions.csv : copie dans sauvegardes/ avant chaque modification, écriture atomique, et refus d'écrire si le fichier est
illisible ou si la note a changé hors de l'application.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from dashboard import config
from dashboard.io_utils import ecrire_atomique, sauvegarder_copie

log = logging.getLogger("dashboard.notes")

CHAMPS = ("these", "condition_sortie", "date_revision")


class NotesIllisibles(Exception):
    """Le fichier existe mais ne peut pas être lu : à ne jamais confondre avec une absence de notes, ni écraser."""


def lire_notes(chemin: Path | str | None = None) -> dict[str, dict[str, str]]:
    """Notes par ticker ; {} si le fichier n'existe pas. Lève NotesIllisibles s'il existe mais est inutilisable."""
    chemin = Path(chemin) if chemin else Path(config.NOTES_FILE)
    try:
        notes = json.loads(chemin.read_text(encoding="utf-8-sig"))
        if not (isinstance(notes, dict) and all(isinstance(n, dict) and all(isinstance(v, str) for v in n.values())
                                                for n in notes.values())):
            raise ValueError("contenu inattendu")
        return notes
    except FileNotFoundError:
        return {}
    except OSError as exc:
        log.error("Lecture de %s impossible : %s", chemin.name, exc)
        raise NotesIllisibles(f"Lecture de {chemin.name} impossible : {exc}") from exc
    except ValueError as exc:  # JSON invalide, mauvais encodage ou structure inconnue
        log.error("%s illisible : %s", chemin.name, exc)
        raise NotesIllisibles(f"{chemin.name} est abîmé : il n'est ni lu ni modifié. Remplacez-le par une copie du dossier "
                              "sauvegardes/, puis rouvrez cette fiche.") from exc


def _valider(champs) -> tuple[dict[str, str], str | None]:
    """(champs nettoyés, erreur)."""
    if not isinstance(champs, dict):
        return {}, "format de note invalide."
    propres = {c: str(champs.get(c) or "").strip() for c in ("nom", *CHAMPS)}
    if propres["date_revision"]:
        try:
            propres["date_revision"] = datetime.strptime(propres["date_revision"], "%Y-%m-%d").date().isoformat()
        except ValueError:
            return {}, "date de révision invalide."
    return propres, None


def enregistrer_note(ticker: str, champs: dict, connue: dict | None = None, chemin: Path | str | None = None,
                     dossier_sauvegardes: Path | str | None = None) -> dict:
    """Écrit la note d'un ticker sans toucher aux autres ; une note entièrement vidée est retirée.

    `connue` : note affichée avant la saisie. Si le fichier en contient une autre, rien n'est écrit (`conflit`)."""
    chemin = Path(chemin) if chemin else Path(config.NOTES_FILE)
    dossier = Path(dossier_sauvegardes) if dossier_sauvegardes else Path(config.BACKUPS_DIR)
    ticker = str(ticker or "").strip()
    propres, erreur = _valider(champs)
    if erreur or not ticker:
        return {"success": False, "error": f"Non enregistré : {erreur or 'ticker manquant.'}"}
    try:
        notes = lire_notes(chemin)
    except NotesIllisibles as exc:
        return {"success": False, "error": f"Non enregistré : {exc}"}
    actuelle = notes.get(ticker)
    if (actuelle or None) != (connue or None):
        return {"success": False, "conflit": True, "notes": notes,
                "error": "Non enregistré : cette note a été modifiée en dehors de l'application."}

    if {c: (actuelle or {}).get(c, "") for c in CHAMPS} == {c: propres[c] for c in CHAMPS}:
        return {"success": True, "unchanged": True, "notes": notes}
    if any(propres[c] for c in CHAMPS):
        nom = propres.pop("nom") or (actuelle or {}).get("nom", "")  # pour reconnaître la ligne une fois vendue
        notes[ticker] = {**(actuelle or {}), "nom": nom, **propres,
                         "modifie_le": datetime.now().isoformat(timespec="seconds")}
    else:
        notes.pop(ticker, None)
    try:
        sauvegarder_copie(chemin, dossier, config.NB_SAUVEGARDES_MAX)
    except OSError as exc:
        log.error("Sauvegarde préalable de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Sauvegarde préalable impossible, rien n'a été modifié : {exc}"}
    try:
        ecrire_atomique(chemin, json.dumps(dict(sorted(notes.items())), indent=1, ensure_ascii=False))
    except (OSError, ValueError) as exc:  # ValueError : caractère impossible à encoder
        log.error("Écriture de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Écriture impossible, rien n'a été modifié : {exc}"}
    return {"success": True, "notes": notes}
