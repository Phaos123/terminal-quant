# -*- coding: utf-8 -*-
"""
Cibles de l'utilisateur (cibles.json, à la racine) : poids et tolérance par ligne, liquidités, frais et montant minimal d'un ordre.

Aucune valeur par défaut : une cible absente est signalée, jamais supposée. Mêmes protections que notes_positions.json : copie dans
sauvegardes/ avant chaque modification, écriture atomique, refus d'écrire si le fichier est illisible ou a changé hors de l'application.

    {"lignes": {"TICKER": {"poids_pct": …, "tolerance_points": …}},
     "liquidites": {"cible_pct": …, "minimum_pct": …},
     "ordres": {"frais_fixe_eur": …, "frais_pct": …, "frais_minimum_eur": …, "montant_minimum_eur": …}}
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path

from dashboard import config
from dashboard import data_loader as dl
from dashboard.io_utils import ecrire_atomique, sauvegarder_copie

log = logging.getLogger("dashboard.cibles")

LIQUIDITES = {"cible_pct": "liquidités : cible", "minimum_pct": "liquidités : minimum"}
ORDRES = {"frais_fixe_eur": "frais fixes", "frais_pct": "frais en %", "frais_minimum_eur": "frais minimum",
          "montant_minimum_eur": "montant minimal d'un ordre"}


class CiblesIllisibles(Exception):
    """Le fichier existe mais ne peut pas être lu : à ne jamais confondre avec une absence de cibles, ni écraser."""


def fr(valeur: float, decimales: int = 2) -> str:
    """Virgule décimale, sans zéro inutile : « 7,5 »."""
    texte = f"{valeur:.{decimales}f}"
    return (texte.rstrip("0").rstrip(".") if "." in texte else texte).replace(".", ",")


# --- Lecture et contrôles ----------------------------------------------------
def lire(chemin: Path | str | None = None) -> dict | None:
    """Contenu du fichier, pas encore contrôlé ; None s'il n'existe pas. Lève CiblesIllisibles s'il est inutilisable."""
    chemin = Path(chemin) if chemin else Path(config.CIBLES_FILE)
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8-sig"))
        if not isinstance(brut, dict):
            raise ValueError("contenu inattendu")
        return brut
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.error("Lecture de %s impossible : %s", chemin.name, exc)
        raise CiblesIllisibles(f"Lecture de {chemin.name} impossible : {exc}") from exc
    except ValueError as exc:  # JSON invalide, mauvais encodage ou structure inconnue
        log.error("%s illisible : %s", chemin.name, exc)
        raise CiblesIllisibles(f"{chemin.name} est abîmé : il n'est ni lu ni modifié. Remplacez-le par une copie du dossier "
                               "sauvegardes/, ou supprimez-le pour ressaisir vos cibles.") from exc


def _champ(source, cle: str, nom: str, maximum: float | None, erreurs: list[str]) -> float | None:
    v = dl._num(source.get(cle)) if isinstance(source, dict) else None
    if v is None:
        erreurs.append(f"{nom} : nombre à renseigner.")
    elif v < 0 or (maximum is not None and v > maximum):
        erreurs.append(f"{nom} : {'entre 0 et 100' if maximum is not None else 'nombre positif ou nul'} attendu.")
        return None
    return v


def total_pct(cibles: dict) -> float:
    return round(sum(l["poids_pct"] for l in cibles["lignes"].values()) + cibles["liquidites"]["cible_pct"], 2)


def verifier(brut) -> tuple[dict | None, list[str]]:
    """(cibles normalisées, erreurs) ; None s'il y a une erreur. Le total des lignes et des liquidités doit faire 100 %."""
    erreurs: list[str] = []
    if not isinstance(brut, dict) or not isinstance(brut.get("lignes"), dict):
        return None, ["Format des cibles invalide."]
    lignes: dict[str, dict] = {}
    for ticker, valeurs in brut["lignes"].items():
        t = str(ticker).strip()
        if not t or config.est_liquidites(t, None):
            erreurs.append("Les liquidités ont leur propre cible : pas de ligne sans ticker ni de ligne CASH.")
        elif t in lignes:
            erreurs.append(f"{t} : ticker en double.")
        else:
            lignes[t] = {"poids_pct": _champ(valeurs, "poids_pct", f"{t}, cible", 100, erreurs),
                         "tolerance_points": _champ(valeurs, "tolerance_points", f"{t}, tolérance", 100, erreurs)}
    propres: dict[str, dict] = {"lignes": dict(sorted(lignes.items())),
               "liquidites": {c: _champ(brut.get("liquidites"), c, nom.capitalize(), 100, erreurs) for c, nom in LIQUIDITES.items()},
               "ordres": {c: _champ(brut.get("ordres"), c, nom.capitalize(), 100 if c == "frais_pct" else None, erreurs)
                          for c, nom in ORDRES.items()}}
    if erreurs:
        return None, erreurs
    liquidites, total = propres["liquidites"], total_pct(propres)
    if liquidites["minimum_pct"] > liquidites["cible_pct"]:
        erreurs.append(f"Liquidités : le minimum ({fr(liquidites['minimum_pct'])} %) dépasse la cible ({fr(liquidites['cible_pct'])} %).")
    if total != 100:
        erreurs.append(f"Le total des cibles fait {fr(total)} % au lieu de 100 % : "
                       f"{'il manque' if total < 100 else 'il y a'} {fr(abs(100 - total))} {'point' if abs(100 - total) < 2 else 'points'}"
                       f"{'' if total < 100 else ' de trop'}.")
    return (None, erreurs) if erreurs else (propres, [])


def controler_core(cibles: dict) -> str | None:
    """Avertissement, jamais bloquant, si la part Core visée sort de sa fourchette."""
    if not config.CORE_TICKERS:
        return None
    vise = round(sum(l["poids_pct"] for t, l in cibles["lignes"].items() if t in config.CORE_TICKERS), 2)
    if config.CORE_CIBLE_MIN <= vise <= config.CORE_CIBLE_MAX:
        return None
    return (f"Core incohérent : vos cibles donnent {fr(vise)} % de Core ({', '.join(sorted(config.CORE_TICKERS))}), hors de la "
            f"fourchette de {fr(config.CORE_CIBLE_MIN)} à {fr(config.CORE_CIBLE_MAX)} %.")


def actives() -> dict | None:
    """Cibles du fichier si elles sont valides, sinon None : la page Simulateur dit alors pourquoi."""
    try:
        brut = lire()
    except CiblesIllisibles:
        return None
    return None if brut is None else verifier(brut)[0]


def etat() -> dict:
    """Pour l'interface : `cibles` telles que dans le fichier (None sans fichier), `erreur` si le fichier est illisible, donc à ne
    pas modifier, `erreurs` de contenu et `avertissements`."""
    try:
        brut = lire()
    except CiblesIllisibles as exc:
        return {"cibles": None, "erreur": str(exc), "erreurs": [], "avertissements": []}
    propres, erreurs = verifier(brut) if brut is not None else (None, [])
    core = controler_core(propres) if propres else None
    return {"cibles": brut, "erreur": None, "erreurs": erreurs, "avertissements": [core] if core else []}


# --- Écriture ------------------------------------------------------------------
def enregistrer(cibles, connues: dict | None = None, chemin: Path | str | None = None,
                dossier_sauvegardes: Path | str | None = None) -> dict:
    """Remplace les cibles si elles sont valides. `connues` : contenu affiché avant la saisie (None sans fichier) ; si le fichier
    en contient un autre, rien n'est écrit (`conflit`)."""
    chemin = Path(chemin) if chemin else Path(config.CIBLES_FILE)
    dossier = Path(dossier_sauvegardes) if dossier_sauvegardes else Path(config.BACKUPS_DIR)
    propres, erreurs = verifier(cibles)
    if propres is None:
        return {"success": False, "error": " ".join(erreurs)}
    try:
        actuelles = lire(chemin)
    except CiblesIllisibles as exc:
        return {"success": False, "error": str(exc)}
    if actuelles != connues:
        return {"success": False, "conflit": True, "error": f"{chemin.name} a été modifié en dehors de l'application."}
    if actuelles == propres:
        return {"success": True, "unchanged": True}
    try:
        sauvegarder_copie(chemin, dossier, config.NB_SAUVEGARDES_MAX)
    except OSError as exc:
        log.error("Sauvegarde préalable de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Sauvegarde préalable impossible, rien n'a été modifié : {exc}"}
    try:
        ecrire_atomique(chemin, json.dumps(propres, indent=1, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError) as exc:
        log.error("Écriture de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Écriture impossible, rien n'a été modifié : {exc}"}
    return {"success": True}


# --- Écarts ----------------------------------------------------------------------
def ecarts(positions: list[dict], valeur_totale, cibles: dict, apport: float = 0.0) -> list[dict]:
    """Une entrée par ligne détenue ou visée, hors liquidités : valeur, poids, cible, tolérance, écart (poids - cible, en points) et
    hors_tolerance. Seule définition de l'écart, pour les alertes et le rééquilibrage.

    Un poids ou une cible inconnus donnent un écart None. `apport` : versement ajouté à la valeur totale, qui dilue les poids."""
    total = dl._num(valeur_totale)
    detenues = {p["ticker"]: p for p in dl.agreger_positions(positions) if not dl._est_cash(p)}
    lignes = []
    for ticker in [*detenues, *(t for t in cibles["lignes"] if t not in detenues)]:
        p, c = detenues.get(ticker, {}), cibles["lignes"].get(ticker, {})
        valeur = dl._num(p.get("valeur")) if p else 0.0
        cible, tolerance = c.get("poids_pct"), c.get("tolerance_points")
        if not p and not cible:
            continue  # ligne vendue dont la cible est restée à 0
        poids = valeur / (total + apport) * 100 if valeur is not None and total is not None and total > 0 else None
        ecart = round(poids - cible, 2) if poids is not None and cible is not None else None
        lignes.append({"ticker": ticker, "nom": p.get("nom") or ticker, "detenue": bool(p), "position": p, "valeur": valeur,
                       "poids_pct": poids, "cible_pct": cible, "tolerance_points": tolerance, "ecart_points": ecart,
                       "hors_tolerance": None if ecart is None or tolerance is None else abs(ecart) > tolerance})
    return lignes


def au_centime_superieur(montant: float) -> float:
    """Un minimum arrondi vers le bas pourrait être franchi d'un centime."""
    return math.ceil(montant * 100 - 1e-6) / 100
