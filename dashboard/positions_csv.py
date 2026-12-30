# -*- coding: utf-8 -*-
"""Lecture, validation et sauvegarde sécurisée de positions.csv (sans dépendance à webview)."""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import math
from collections import Counter
from decimal import Decimal
from pathlib import Path

from dashboard import config
from dashboard.io_utils import ecrire_atomique, sauvegarder_copie

log = logging.getLogger("dashboard.csv")


class PositionsIllisibles(Exception):
    """positions.csv existe mais ne peut pas être lu : à ne jamais confondre avec un fichier vide."""


def lire_texte(chemin: Path | str | None = None) -> str:
    """Contenu du fichier ("" s'il n'existe pas). Lève PositionsIllisibles s'il existe mais est illisible."""
    chemin = Path(chemin) if chemin else Path(config.POSITIONS_CSV)
    try:
        return chemin.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError as exc:
        log.error("Lecture de %s impossible : %s", chemin.name, exc)
        raise PositionsIllisibles(
            f"{chemin.name} n'est pas encodé en UTF-8 (fichier réenregistré par Excel ?). Réenregistrez-le au format "
            "« CSV UTF-8 » ou reprenez une copie du dossier sauvegardes/.") from exc
    except OSError as exc:
        log.error("Lecture de %s impossible : %s", chemin.name, exc)
        raise PositionsIllisibles(f"Lecture de {chemin.name} impossible : {exc}") from exc


def version(texte: str) -> str:
    """Empreinte du contenu (indépendante des fins de ligne), pour détecter une modification faite hors de l'app."""
    return hashlib.sha256(texte.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()


def lire_lignes(chemin: Path | str | None = None) -> list[dict]:
    """Lignes du CSV (toutes colonnes conservées), lignes vides ignorées."""
    return analyser(lire_texte(chemin))


def lire_lignes_et_version(chemin: Path | str | None = None) -> tuple[list[dict], str]:
    """Lignes et version du contenu lu, à repasser à `sauvegarder_lignes`."""
    texte = lire_texte(chemin)
    return analyser(texte), version(texte)


def analyser(texte: str, nom: str = "positions.csv") -> list[dict]:
    """Lignes d'un CSV avec en-têtes ; `nom` : fichier cité dans l'erreur."""
    if not texte:
        return []
    entete = texte.lstrip().split("\n", 1)[0]
    if ";" in entete and "," not in entete:
        raise PositionsIllisibles(f"{nom} : colonnes séparées par des points-virgules, comme le font Excel et Numbers en français. Le "
                                  'séparateur doit être une virgule, et un nombre décimal s\'écrire 12.5 ou "12,5".')
    lignes = []
    lecteur = csv.DictReader(io.StringIO(texte), skipinitialspace=True)
    for row in lecteur:
        if None in row:  # plus de valeurs que d'en-têtes : les colonnes sont décalées
            raise PositionsIllisibles(
                f"{nom}, ligne {lecteur.line_num} du fichier ({next(iter(row.values())) or '?'}) : trop de colonnes. "
                'Un nombre à virgule doit s\'écrire 12.5 ou "12,5" (avec les guillemets).')
        propre = {k: (v or "").strip() for k, v in row.items()}
        if any(propre.values()):
            lignes.append(propre)
    return lignes


def entetes_de(texte: str) -> list[str]:
    if not texte:
        return []
    premiere = next(csv.reader(io.StringIO(texte), skipinitialspace=True), [])
    return [c.strip() for c in premiere if c.strip()]


def nombre_positif(brut: str) -> str | None:
    """Nombre >= 0 normalisé en texte décimal (« 1 234,50 » -> « 1234.5 »), sans aucun arrondi ; None si invalide."""
    texte = brut.replace(",", ".").replace(" ", "")
    try:
        v = float(texte)
    except ValueError:
        return None
    if not math.isfinite(v) or v < 0:
        return None
    exact = format(Decimal(texte), "f")
    return exact.rstrip("0").rstrip(".") if "." in exact else exact


def lire_positions(colonnes_requises, crypto: bool) -> list[dict]:
    """Lignes de positions.csv destinées à un rapport (crypto ou non), avec les mêmes règles que l'éditeur.
    Lève PositionsIllisibles si l'une d'elles est invalide : un total incomplet ne doit pas passer pour juste."""
    chemin = Path(config.POSITIONS_CSV)
    entetes = entetes_de(lire_texte(chemin))
    if not entetes:
        raise PositionsIllisibles(f"{chemin.name} est absent ou vide. Ajoutez vos lignes dans la page Positions, puis réessayez.")
    lues = lire_lignes(chemin)  # avant les colonnes : un mauvais séparateur les ferait toutes paraître manquantes
    manquantes = set(colonnes_requises) - set(entetes)
    if manquantes:
        raise PositionsIllisibles(f"colonnes manquantes dans {chemin.name} : {sorted(manquantes)}")
    toutes = [(i, l, config.est_crypto(l.get("type"), l.get("secteur"))) for i, l in enumerate(lues, 1)]
    retenues = [(i, l) for i, l, est_crypto in toutes if est_crypto == crypto]
    if not crypto and len(retenues) < len(toutes):
        log.info("Crypto exclue du rapport (hors stratégie) : %s", ", ".join(l["ticker"] for _, l, c in toutes if c))
    lignes, erreurs = valider_lignes([l for _, l in retenues], [i for i, _ in retenues])
    if erreurs:
        raise PositionsIllisibles(f"{chemin.name} : " + " ".join(erreurs[:4]) + (" …" if len(erreurs) > 4 else ""))
    for ligne in lignes:
        ligne["nom"] = ligne.get("nom") or ligne["ticker"]
    return lignes


def valider_lignes(rows, numeros: list[int] | None = None) -> tuple[list[dict], list[str]]:
    """Normalise les lignes (espaces, virgule décimale) et retourne (lignes, erreurs).
    `numeros` : numéros à citer dans les erreurs, si `rows` n'est qu'une partie du fichier."""
    if not isinstance(rows, list):
        return [], ["Format de données invalide."]
    normalisees, erreurs = [], []
    for i, r in zip(numeros or range(1, len(rows) + 1), rows):
        if not isinstance(r, dict):
            erreurs.append(f"Ligne {i} : format invalide.")
            continue
        ligne = {str(k): ("" if v is None else str(v)).strip() for k, v in r.items()}
        ligne["ticker"] = ligne.get("ticker", "").upper()  # « rms.pa » serait une autre ligne que « RMS.PA »
        if not ligne["ticker"]:
            erreurs.append(f"Ligne {i} : ticker manquant.")
        qte = nombre_positif(ligne.get("quantite", ""))
        if qte is None:
            erreurs.append(f"Ligne {i} ({ligne.get('ticker') or '?'}) : quantité numérique positive requise.")
        else:
            ligne["quantite"] = qte
        if ligne.get("prix_achat", ""):
            px = nombre_positif(ligne["prix_achat"])
            if px is None:
                erreurs.append(f"Ligne {i} ({ligne.get('ticker') or '?'}) : prix d'achat invalide.")
            else:
                ligne["prix_achat"] = px
                # Sans cours, seule la quantité donne la valeur : un autre prix fausserait le total sans le dire
                if (px != "1" and ligne.get("ticker", "").upper() != "CASH"
                        and config.est_liquidites(ligne.get("ticker"), ligne.get("type"))):
                    erreurs.append(f"Ligne {i} ({ligne.get('ticker') or '?'}) : pour des liquidités, saisissez le solde en "
                                   "quantité et 1 en prix d'achat (pour un fonds monétaire coté, choisissez le type « etf »).")
        normalisees.append(ligne)
    return normalisees, erreurs


def differe_du_rapport(positions_rapport: list[dict]) -> bool:
    """Vrai si les lignes hors crypto de positions.csv ne sont plus celles du rapport : ses chiffres sont dépassés.
    « À vérifier » n'entre pas dans les calculs. Un fichier illisible ou invalide est signalé ailleurs : faux ici."""
    def cle(p: dict) -> tuple:
        cash = config.est_liquidites(p.get("ticker"), p.get("type"))  # le rapport les nomme toutes « CASH »
        nombres = []
        for champ in ("quantite", "prix_achat"):
            texte = nombre_positif(str(p.get(champ) if p.get(champ) is not None else ""))
            nombres.append(None if texte is None else float(texte))
        return ("CASH" if cash else p.get("ticker"), p.get("nom") or p.get("ticker"), p.get("type") or "",
                p.get("secteur") or config.NON_CLASSE, p.get("zone_geo") or config.NON_CLASSE, *nombres)

    try:
        lignes, erreurs = valider_lignes(lire_lignes())
    except PositionsIllisibles:
        return False
    if erreurs:
        return False
    actuelles = Counter(cle(l) for l in lignes if not config.est_crypto(l.get("type"), l.get("secteur")))
    return actuelles != Counter(cle(p) for p in positions_rapport)


def sauvegarder_lignes(rows, chemin: Path | str | None = None, dossier_sauvegardes: Path | str | None = None,
                       version_attendue: str | None = None) -> dict:
    """Valide puis écrit les lignes (sauvegarde préalable obligatoire + écriture atomique).
    Avec `version_attendue`, refuse d'écrire (`conflit`) si le fichier a changé depuis sa lecture.
    Les colonnes inconnues déjà présentes dans le fichier sont conservées."""
    chemin = Path(chemin) if chemin else Path(config.POSITIONS_CSV)
    dossier = Path(dossier_sauvegardes) if dossier_sauvegardes else Path(config.BACKUPS_DIR)
    lignes, erreurs = valider_lignes(rows)
    if erreurs:
        return {"success": False, "error": " ".join(erreurs[:4]) + (" …" if len(erreurs) > 4 else ""),
                "errors": erreurs, "lignes_invalides": [i for i, r in enumerate(rows) if valider_lignes([r])[1]]
                if isinstance(rows, list) else []}

    try:
        actuel = lire_texte(chemin)
    except PositionsIllisibles as exc:  # ne jamais écraser un fichier que l'on n'a pas su lire
        return {"success": False, "error": str(exc)}
    if version_attendue is not None and version(actuel) != version_attendue:
        return {"success": False, "conflit": True,
                "error": f"{chemin.name} a été modifié en dehors de l'application."}

    return ecrire_lignes(chemin, dossier, config.POSITIONS_FIELDS, lignes, actuel)


def ecrire_lignes(chemin: Path, dossier: Path, colonnes: list[str], lignes: list[dict], actuel: str) -> dict:
    """Écrit des lignes déjà validées : copie préalable obligatoire dans `dossier`, puis écriture atomique.
    `actuel` : contenu présent sur le disque ; ses colonnes inconnues sont conservées."""
    champs = list(colonnes)
    for c in entetes_de(actuel) + sorted({k for l in lignes for k in l}):
        if c not in champs:
            champs.append(c)

    sortie = io.StringIO()
    ecrivain = csv.DictWriter(sortie, fieldnames=champs, lineterminator="\n")
    ecrivain.writeheader()
    for l in lignes:
        ecrivain.writerow({k: l.get(k, "") for k in champs})
    contenu = sortie.getvalue()

    if chemin.exists() and actuel.replace("\r\n", "\n") == contenu:
        return {"success": True, "unchanged": True, "version": version(actuel)}
    try:
        sauvegarder_copie(chemin, dossier, config.NB_SAUVEGARDES_MAX)
    except OSError as exc:
        log.error("Sauvegarde préalable de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Sauvegarde préalable impossible, rien n'a été modifié : {exc}"}
    try:
        ecrire_atomique(chemin, contenu)
    except OSError as exc:
        log.error("Écriture de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Écriture impossible : {exc}"}
    return {"success": True, "version": version(contenu)}
