# -*- coding: utf-8 -*-
"""
Page Prévision : le document des thèses de l'utilisateur, les avis hebdomadaires d'une IA, et leur bilan.

Deux fichiers privés à la racine :
- theses.json : document des thèses, gardé tel quel (plan_execution, calendrier, positions), écrit seulement après un aperçu confirmé par l'utilisateur. Seule source des seuils : seuls les ordres au
  statut « acte » en sont ; une proposition non validée est montrée à part, sans distance ni déclenchement.
- previsions.json : avis collés chaque semaine, ou déposés par une tâche automatique dans rapports/avis_ia (`importer_depot`, mêmes contrôles). Un avis enregistré ne se modifie pas, sinon le bilan ne vaudrait rien.

L'IA donne des avis (thèse, probabilité de battre l'indice) ; tout ce qui se calcule (distance aux seuils, chance de les toucher, bilan) l'est ici.

Bilan : un avis est mesuré à son échéance, rendement de la ligne contre celui de l'indice entre les mêmes jours, cours ajustés des dividendes.
Le résultat est gardé dans rapports/suivi_avis.json : le rapport ne contient plus les cours d'une ligne vendue.
"""
from __future__ import annotations

import calendar
import json
import logging
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from dashboard import config
from dashboard import data_loader as dl
from dashboard import monte_carlo as mc
from dashboard.io_utils import ecrire_atomique, sauvegarder_copie

log = logging.getLogger("dashboard.previsions")

VERSION = 1
STATUTS_THESE = ("intacte", "fragilisee", "invalidee")
AGE_MAX_JOURS = 7          # avis plus ancien refusé : le résultat serait déjà en partie connu
HORIZONS = (7, 180)        # jours calendaires
HORIZON_CONSEILLE = 30
HORIZONS_SEUILS = {"1": 21, "3": 63, "6": 126}  # mois -> jours de bourse, pour la chance de toucher un seuil
PERIODES_MIN = 6           # échéances sans chevauchement avant de conclure ; les avis d'une même période se ressemblent
BRIER_PILE_OU_FACE = 0.25  # erreur de qui répond toujours 50 %
ECART_COURS_MAX = 7        # jours entre une date (avis ou échéance) et le cours utilisé
TAILLE_MAX = 1_000_000     # caractères
CHAMPS_PREVISION = ("version", "date", "rapport", "synthese", "lignes", "evenements")
CHAMPS_LIGNE = ("ticker", "these", "horizon_jours", "proba_battre_indice_pct", "raison", "invalidation")
MOIS = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre", "novembre", "decembre")
_RE_MOIS = re.compile(rf"(?:(\d{{1,2}})(?:er)?(?:\s*(?:-|–|au|et)\s*(\d{{1,2}}))?\s+)?({'|'.join(MOIS)})\s+(\d{{4}})")


class PrevisionsIllisibles(Exception):
    """Le fichier existe mais ne peut pas être lu : à ne jamais confondre avec un fichier absent, ni écraser."""


# --- Lecture ------------------------------------------------------------------
def _lire(chemin: Path) -> dict | None:
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8-sig"))
        if not isinstance(brut, dict):
            raise ValueError("contenu inattendu")
        return brut
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.error("%s illisible : %s", chemin.name, exc)
        raise PrevisionsIllisibles(f"{chemin.name} est illisible : il n'est ni affiché ni modifié. Remplacez-le par une copie du dossier "
                                   "sauvegardes/.") from exc


def lire_previsions() -> list[dict]:
    """Avis enregistrés, du plus ancien au plus récent."""
    brut = _lire(config.PREVISIONS_FILE)
    if brut is None:
        return []
    liste = brut.get("previsions")
    try:
        if not isinstance(liste, list):
            raise ValueError("contenu inattendu")
        previsions = []
        for p in liste:  # fichier modifié à la main : mêmes contrôles qu'à l'enregistrement, sauf l'âge
            propre, erreurs = _verifier_prevision(p, None)
            if erreurs:
                raise ValueError(erreurs[0])
            previsions.append({**p, **propre})
    except ValueError as exc:
        log.error("previsions.json inutilisable : %s", exc)
        raise PrevisionsIllisibles(f"previsions.json est abîmé ({exc}) : il n'est ni affiché ni modifié. Remplacez-le par une copie du "
                                   "dossier sauvegardes/.") from exc
    return sorted(previsions, key=lambda p: p["date"])


def extraire_json(texte) -> dict:
    """Objet JSON d'un texte collé : seul, dans un bloc de code, ou à la fin d'une analyse. ValueError sinon."""
    texte = texte.strip() if isinstance(texte, str) else ""
    if not texte:
        raise ValueError("Rien à lire : collez le JSON ou choisissez un fichier.")
    if len(texte) > TAILLE_MAX:
        raise ValueError("Texte trop long pour être une prévision ou un document de thèses.")
    blocs = re.findall(r"```(?:json)?\s*\n(.*?)```", texte, re.DOTALL | re.IGNORECASE)
    candidats = [texte.lstrip("\ufeff"), *reversed(blocs)]
    if "{" in texte and "}" in texte:
        candidats.append(texte[texte.index("{"):texte.rindex("}") + 1])
    detail = ""
    for candidat in candidats:
        try:
            brut = json.loads(candidat, parse_constant=_refuser_constante)
        except ValueError as exc:
            detail = f" (ligne {exc.lineno})" if isinstance(exc, json.JSONDecodeError) else ""
            continue
        if isinstance(brut, dict):
            return brut
    raise ValueError(f"Aucun JSON lisible dans ce texte{detail}. Collez le bloc entier, de la première à la dernière accolade.")


def _refuser_constante(nom: str):
    raise ValueError(f"valeur {nom} interdite")


def _texte(valeur) -> str | None:
    """Texte non vide ; « a_completer » compte comme absent."""
    texte = valeur.strip() if isinstance(valeur, str) else ""
    return texte if texte and texte != "a_completer" else None


def _jour(valeur) -> date | None:
    try:
        return date.fromisoformat(valeur) if isinstance(valeur, str) and len(valeur) == 10 else None
    except ValueError:
        return None


def periode(texte) -> tuple[date, date] | None:
    """Premier et dernier jour d'une date, même approximative : « 2027-02-02 », « ≈ 25-27 janvier 2027 », « ≈ début mai 2027 »."""
    brut = str(texte or "")
    iso = re.search(r"\d{4}-\d\d-\d\d", brut)
    if iso:
        jour = _jour(iso.group())
        return (jour, jour) if jour else None
    simple = _sans_accents(brut)
    m = _RE_MOIS.search(simple)
    if not m:
        return None
    mois, annee = MOIS.index(m[3]) + 1, int(m[4])
    dernier = calendar.monthrange(annee, mois)[1]
    if m[1]:
        debut, fin = int(m[1]), int(m[2] or m[1])
    else:
        avant = simple[:m.start()]
        debut, fin = (1, 10) if "debut" in avant else (11, 20) if re.search(r"\bmi\b", avant) else (21, dernier) if "fin" in avant else (1, dernier)
    if not 1 <= debut <= fin <= dernier:
        return None
    return date(annee, mois, debut), date(annee, mois, fin)


# --- Avis hebdomadaire : contrôles --------------------------------------------
def _ticker(valeur) -> str | None:
    """« rms.pa » et « RMS.PA » désignent la même ligne."""
    texte = _texte(valeur)
    return texte.upper() if texte else None


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.strip().lower()) if not unicodedata.combining(c))


def _lignes_du_rapport(data: dict) -> dict[str, dict]:
    return {p["ticker"]: p for p in dl.agreger_positions(data.get("positions") or [])
            if not dl._est_cash(p) and dl._num(p.get("quantite")) != 0}


def _verifier_ligne(brut, erreurs: list[str], rang: int) -> dict | None:
    if not isinstance(brut, dict) or not _texte(brut.get("ticker")):
        erreurs.append(f"Ligne {rang} : ticker manquant.")
        return None
    ticker, avant = brut["ticker"].strip().upper(), len(erreurs)
    proba, horizon = dl._num(brut.get("proba_battre_indice_pct")), dl._num(brut.get("horizon_jours"))
    these = _sans_accents(brut["these"]) if isinstance(brut.get("these"), str) else None  # « Fragilisée » est accepté
    if these not in STATUTS_THESE:
        erreurs.append(f"{ticker} : « these » doit valoir {', '.join(STATUTS_THESE)}.")
    if proba is None or not 1 <= proba <= 99:
        erreurs.append(f"{ticker} : « proba_battre_indice_pct » doit être un nombre de 1 à 99.")
    if horizon is None or horizon != int(horizon) or not HORIZONS[0] <= horizon <= HORIZONS[1]:
        erreurs.append(f"{ticker} : « horizon_jours » doit être un nombre entier de {HORIZONS[0]} à {HORIZONS[1]}.")
    if not _texte(brut.get("raison")):
        erreurs.append(f"{ticker} : « raison » manquante.")
    if len(erreurs) > avant or horizon is None:
        return None
    return {"ticker": ticker, "these": these, "horizon_jours": int(horizon), "proba_battre_indice_pct": proba,
            "raison": _texte(brut["raison"]), "invalidation": _texte(brut.get("invalidation"))}


def _verifier_prevision(brut, aujourdhui: date | None) -> tuple[dict, list[str]]:
    """(prévision nettoyée, erreurs). `aujourdhui` = None : avis déjà enregistré, son âge n'est plus contrôlé."""
    if not isinstance(brut, dict):
        return {}, ["Contenu inattendu."]
    erreurs: list[str] = []
    if brut.get("version") != VERSION:
        erreurs.append(f"« version » doit valoir {VERSION}.")
    jour = _jour(brut.get("date"))
    if jour is None:
        erreurs.append("« date » manquante ou invalide (AAAA-MM-JJ attendu).")
    elif aujourdhui and jour > aujourdhui:
        erreurs.append(f"La date ({jour:%d/%m/%Y}) est dans le futur.")
    elif aujourdhui and (aujourdhui - jour).days > AGE_MAX_JOURS:
        erreurs.append(f"Avis du {jour:%d/%m/%Y} : plus de {AGE_MAX_JOURS} jours. Son résultat est déjà en partie connu, il fausserait le bilan.")
    lignes = []
    if not isinstance(brut.get("lignes"), list) or not brut["lignes"]:
        erreurs.append("« lignes » est vide : aucun avis à enregistrer.")
    else:
        lignes = [l for l in (_verifier_ligne(x, erreurs, i) for i, x in enumerate(brut["lignes"], 1)) if l]
        tickers = [l["ticker"] for l in lignes]
        for t in sorted({t for t in tickers if tickers.count(t) > 1}):
            erreurs.append(f"{t} : deux avis dans la même prévision.")
    evenements = []
    if not isinstance(brut.get("evenements") or [], list):
        erreurs.append("« evenements » doit être une liste.")
    else:
        for i, e in enumerate(brut.get("evenements") or [], 1):
            if not isinstance(e, dict) or not _texte(e.get("nom")) or periode(e.get("date")) is None:
                erreurs.append(f"Événement {i} : « nom » et « date » lisible obligatoires.")
                continue
            cites = e.get("tickers")
            evenements.append({"date": e["date"].strip(), "nom": _texte(e["nom"]), "attendu": _texte(e.get("attendu")),
                               "tickers": [t.strip().upper() for t in cites if _texte(t)] if isinstance(cites, list) else []})
    return {"version": VERSION, "date": jour.isoformat() if jour else None, "rapport": _texte(brut.get("rapport")),
            "synthese": _texte(brut.get("synthese")), "lignes": lignes, "evenements": evenements}, erreurs


def _avertissements_prevision(brut: dict, prevision: dict, data: dict) -> list[str]:
    detenues, cites = _lignes_du_rapport(data), [l["ticker"] for l in prevision["lignes"]]
    ignores = sorted(set(brut) - set(CHAMPS_PREVISION)) + sorted(
        {c for l in brut["lignes"] if isinstance(l, dict) for c in l} - set(CHAMPS_LIGNE))
    avertissements = []
    if ignores:
        avertissements.append(f"Champs ignorés : {', '.join(ignores)}." + (" Les seuils viennent seulement du document des thèses."
                                                                         if "seuils" in ignores else ""))
    absents = [t for t in cites if detenues and t not in detenues]
    if absents:
        avertissements.append(f"Hors du rapport affiché : {', '.join(absents)}. Avis gardé, mais mesuré seulement si la ligne est détenue à l'échéance.")
    sans_avis = [t for t in detenues if t not in cites]
    if sans_avis:
        avertissements.append(f"Lignes sans avis : {', '.join(sans_avis)}.")
    return avertissements


# --- Document des thèses --------------------------------------------------------
def _liste(source, cle: str) -> list[dict]:
    valeur = source.get(cle) if isinstance(source, dict) else None
    return [x for x in valeur if isinstance(x, dict)] if isinstance(valeur, list) else []


def _seuil_lisible(ordre: dict) -> bool:
    seuil = dl._num(ordre.get("seuil_eur"))
    return bool(_texte(ordre.get("ticker"))) and ordre.get("sens") in ("vente", "achat") and seuil is not None and seuil > 0


def _verifier_theses(brut: dict) -> list[str]:
    erreurs = []
    if not _liste(brut, "positions"):
        erreurs.append("« positions » est vide : aucune thèse à lire.")
    for i, p in enumerate(_liste(brut, "positions"), 1):
        if not _texte(p.get("ticker")):
            erreurs.append(f"Position {i} : ticker manquant.")
    for i, o in enumerate(_liste(brut.get("plan_execution"), "ordres_a_seuil_actifs"), 1):
        if not _seuil_lisible(o):
            erreurs.append(f"Ordre {i} ({_texte(o.get('ticker')) or 'sans ticker'}) : ticker, « sens » (vente ou achat) et « seuil_eur » obligatoires.")
    return erreurs


def _ordres(theses: dict, detenues: dict[str, dict]) -> list[dict]:
    """Ordres actés, du plus proche de son seuil au plus lointain ; ceux dont le cours est inconnu à la fin."""
    ordres = []
    for o in _liste(theses.get("plan_execution"), "ordres_a_seuil_actifs"):
        if o.get("statut") != "acte" or not _seuil_lisible(o):
            continue
        ticker, seuil = o["ticker"].strip().upper(), float(o["seuil_eur"])
        p = detenues.get(ticker) or {}
        cours, detenue, prevue = dl._num(p.get("prix_actuel")), dl._num(p.get("quantite")), dl._num(o.get("quantite_detenue"))
        if cours is not None and cours <= 0:
            cours = None
        quantite = o.get("quantite")
        ordres.append({
            "ticker": ticker, "nom": p.get("nom") or ticker, "sens": o["sens"], "seuil": seuil, "cours": cours,
            "distance_pct": None if cours is None else round((seuil / cours - 1) * 100, 2),
            "declenche": None if cours is None else (cours >= seuil if o["sens"] == "vente" else cours <= seuil),
            "quantite": _texte(quantite) if isinstance(quantite, str) else dl._num(quantite), "acte_le": _texte(o.get("acte_le")),
            "destination": _texte(o.get("destination")), "contraintes": _texte(o.get("contraintes")),
            "ecart_quantite": None if detenue is None or prevue is None or abs(detenue - prevue) < 1e-9 else [prevue, detenue]})
    return sorted(ordres, key=lambda o: (o["cours"] is None, not o["declenche"], abs(o["distance_pct"] or 0)))


def _avec_chances(ordres: list[dict], data: dict) -> list[dict]:
    """Ajoute `chances` : {mois: % de trajectoires où une clôture touche le seuil}. None si le seuil est atteint ou les cours trop peu nombreux."""
    cours = (data.get("cours") or {}).get("valeurs") or {}
    for o in ordres:
        chances = None if o["declenche"] is not False else mc.chances_de_toucher(
            cours.get(o["ticker"]) or [], o["seuil"], o["seuil"] > o["cours"], list(HORIZONS_SEUILS.values()))
        o["chances"] = None if chances is None else {mois: chances[j] for mois, j in HORIZONS_SEUILS.items()}
    return ordres


def _propositions(theses: dict) -> list[dict]:
    resultat = []
    for p in _liste(theses.get("plan_execution"), "propositions_non_validees"):
        ticker = p.get("ticker")
        tickers = ticker if isinstance(ticker, list) else [ticker]
        resultat.append({"tickers": [t for t in map(_ticker, tickers) if t], **{c: _texte(p.get(c)) for c in ("vente", "rachat", "logique", "question")}})
    return resultat


def _calendrier(theses: dict, prevision: dict | None, aujourdhui: date) -> list[dict]:
    """Événements à venir du document et de la dernière prévision ; date illisible : à la fin, jamais écartée."""
    evenements = [{"date": _texte(e.get("date")), "nom": _texte(e.get("evenement")), "tickers": [t for t in [_ticker(e.get("ticker"))] if t],
                   "detail": _texte(e.get("note")), "fiabilite": _texte(e.get("fiabilite")), "source": "theses"}
                  for e in _liste(theses, "calendrier") if _texte(e.get("evenement"))]
    evenements += [{"date": e["date"], "nom": e["nom"], "tickers": e["tickers"], "detail": e["attendu"], "fiabilite": None, "source": "avis"}
                   for e in (prevision or {}).get("evenements") or []]
    lus = [(periode(e["date"]), e) for e in evenements]
    a_venir = [(p, e) for p, e in lus if p is None or p[1] >= aujourdhui]
    return [{**e, "jours": None if p is None else max(0, (p[0] - aujourdhui).days)}
            for p, e in sorted(a_venir, key=lambda x: x[0] or (date.max, date.max))]


def _avertissements_theses(theses: dict, detenues: dict[str, dict]) -> list[str]:
    avertissements = []
    decrites = {p["ticker"].strip().upper() for p in _liste(theses, "positions") if _texte(p.get("ticker"))}
    sans_these, sans_ligne = [t for t in detenues if t not in decrites], sorted(decrites - set(detenues))
    if sans_these:
        avertissements.append(f"Lignes sans thèse dans le document : {', '.join(sans_these)}.")
    if sans_ligne and detenues:
        avertissements.append(f"Décrites dans le document mais absentes du rapport : {', '.join(sans_ligne)}.")
    regles = theses.get("regles_generales")
    core = (regles.get("core") if isinstance(regles, dict) else None) or {}
    core = core.get("lignes") if isinstance(core, dict) else None
    if isinstance(core, list) and core and {str(t).strip().upper() for t in core} != set(config.CORE_TICKERS):
        avertissements.append(f"Core différent : {', '.join(sorted(map(str, core)))} dans le document, {', '.join(sorted(config.CORE_TICKERS))} dans "
                              "l'application (« core_tickers » de config_dashboard.json).")
    return avertissements


# --- Bilan ------------------------------------------------------------------------
def _echeance(prevision: dict, ligne: dict) -> date:
    return date.fromisoformat(prevision["date"]) + timedelta(days=ligne["horizon_jours"])


def _serie(dates, valeurs) -> dict[str, float]:
    if not isinstance(dates, list) or not isinstance(valeurs, list) or len(dates) != len(valeurs):
        return {}
    return {d: v for d, v in zip(dates, map(dl._num, valeurs)) if v is not None and v > 0}


def mesurer(prevision: dict, ligne: dict, data: dict) -> dict | None:
    """Rendements de la ligne et de l'indice, du dernier cours connu le jour de l'avis au premier cours à partir de l'échéance. None s'il en
    manque un, ou tant qu'aucun cours ne suit : celui du jour du rapport peut ne pas être une clôture."""
    cours, courbe = data.get("cours") or {}, data.get("courbe_nav") or {}
    a = _serie(cours.get("dates"), (cours.get("valeurs") or {}).get(ligne["ticker"]))
    b = _serie(courbe.get("dates"), (courbe.get("benchmark") or {}).get("valeurs"))
    communs = sorted(set(a) & set(b))
    depart = max((d for d in communs if d <= prevision["date"]), default=None)
    echeance = _echeance(prevision, ligne)
    fin = min((d for d in communs[:-1] if d >= echeance.isoformat()), default=None)
    if (depart is None or fin is None or (date.fromisoformat(prevision["date"]) - date.fromisoformat(depart)).days > ECART_COURS_MAX
            or (date.fromisoformat(fin) - echeance).days > ECART_COURS_MAX):
        return None
    pct_ligne, pct_indice = ((s[fin] / s[depart] - 1) * 100 for s in (a, b))
    return {"du": depart, "au": fin, "ligne_pct": round(pct_ligne, 2), "indice_pct": round(pct_indice, 2), "battu": pct_ligne > pct_indice}


def _resultats(previsions: list[dict], data: dict) -> dict[str, dict]:
    """Résultats déjà mesurés, complétés avec le rapport affiché. Un résultat gardé n'est jamais recalculé."""
    resultats, reecriture = dl._lire_historique(config.SUIVI_AVIS_FILE)
    nouveaux = {}
    for p in previsions:
        for l in p["lignes"]:
            cle = f"{p['date']}|{l['ticker']}"
            mesure = None if cle in resultats else mesurer(p, l, data)
            if mesure:
                nouveaux[cle] = mesure
    resultats.update(nouveaux)
    if nouveaux and reecriture:
        try:
            ecrire_atomique(config.SUIVI_AVIS_FILE, json.dumps(resultats, indent=1, ensure_ascii=False))
        except OSError as exc:
            log.warning("Suivi des avis non enregistré : %s", exc)
    return resultats


def _periodes(mesures: list[dict]) -> int:
    """Nombre d'échéances qui ne se chevauchent pas : des avis hebdomadaires à 30 jours partagent l'essentiel de leur période."""
    nombre, fin = 0, ""
    for m in sorted(mesures, key=lambda m: m["au"]):
        if m["date"] >= fin:
            nombre, fin = nombre + 1, m["au"]
    return nombre


def bilan(previsions: list[dict], resultats: dict[str, dict], dernier_cours: str | None, noms: dict[str, str]) -> dict:
    """Erreur moyenne des avis mesurés (score de Brier : 0 parfait, 0,25 en répondant toujours 50 %). `verdict` = None avant PERIODES_MIN
    échéances distinctes."""
    mesures, en_cours, non_mesurables, prochaine = [], 0, 0, None
    for p in previsions:
        for l in p["lignes"]:
            r, echeance = resultats.get(f"{p['date']}|{l['ticker']}"), _echeance(p, l)
            if r:
                mesures.append({"date": p["date"], "ticker": l["ticker"], "nom": noms.get(l["ticker"], l["ticker"]),
                                "proba": l["proba_battre_indice_pct"], **r})
            elif dernier_cours is None or (echeance + timedelta(days=ECART_COURS_MAX)).isoformat() >= dernier_cours:
                en_cours += 1
                prochaine = min(prochaine or echeance.isoformat(), echeance.isoformat())
            else:
                non_mesurables += 1
    tranches = [m for m in mesures if m["proba"] != 50]
    brier = sum((m["proba"] / 100 - m["battu"]) ** 2 for m in mesures) / len(mesures) if mesures else None
    periodes = _periodes(mesures)
    return {"mesures": len(mesures), "en_cours": en_cours, "non_mesurables": non_mesurables, "prochaine_echeance": prochaine,
            "brier": None if brier is None else round(brier, 3), "reference": BRIER_PILE_OU_FACE,
            "justes": sum((m["proba"] > 50) == m["battu"] for m in tranches), "tranches": len(tranches),
            "periodes": periodes, "periodes_min": PERIODES_MIN,
            "verdict": None if brier is None or periodes < PERIODES_MIN else ("mieux" if round(brier, 3) < BRIER_PILE_OU_FACE else "pas_mieux"),
            "detail": sorted(mesures, key=lambda m: (m["au"], m["date"], m["ticker"]), reverse=True)[:40]}


# --- État de la page ------------------------------------------------------------------
def _vue_lignes(theses: dict, prevision: dict | None, detenues: dict[str, dict]) -> list[dict]:
    fiches = {p["ticker"].strip().upper(): p for p in _liste(theses, "positions") if _texte(p.get("ticker"))}
    avis = {l["ticker"]: l for l in (prevision or {}).get("lignes") or []}
    tickers = sorted(detenues, key=lambda t: -(dl._num(detenues[t].get("valeur")) or 0)) + sorted(set(avis) - set(detenues))
    return [{"ticker": t, "nom": (detenues.get(t) or fiches.get(t) or {}).get("nom") or t, "detenue": t in detenues, "avis": avis.get(t),
             "fiche": {c: _texte(fiches[t].get(c)) for c in ("poche", "role", "horizon", "these", "discipline_sortie", "invalidation", "signal_alerte")}
             if t in fiches else None} for t in tickers]


def etat(data: dict, aujourdhui: date | None = None) -> dict:
    """Tout ce qu'affiche la page. `erreurs` : fichiers illisibles ; le reste de la page demeure utilisable."""
    aujourdhui, erreurs = aujourdhui or date.today(), []
    theses: dict | None = None
    previsions: list[dict] = []
    try:
        theses = _lire(config.THESES_FILE)
    except PrevisionsIllisibles as exc:
        erreurs.append(str(exc))
    try:
        previsions = lire_previsions()
    except PrevisionsIllisibles as exc:
        erreurs.append(str(exc))
    detenues, derniere = _lignes_du_rapport(data), previsions[-1] if previsions else None
    noms = {t: p.get("nom") or t for t, p in detenues.items()}
    dates = (data.get("courbe_nav") or {}).get("dates") or []
    document = theses.get("document") if theses else None
    return {
        "erreurs": erreurs,
        "theses": None if theses is None else {
            "version": _texte(document.get("version")) if isinstance(document, dict) else None,
            "ordres": _avec_chances(_ordres(theses, detenues), data), "propositions": _propositions(theses),
            "avertissements": _avertissements_theses(theses, detenues)},
        "prevision": None if derniere is None else {
            "date": derniere["date"], "synthese": derniere.get("synthese"), "age_jours": (aujourdhui - date.fromisoformat(derniere["date"])).days},
        "lignes": _vue_lignes(theses or {}, derniere, detenues), "calendrier": _calendrier(theses or {}, derniere, aujourdhui),
        "bilan": bilan(previsions, _resultats(previsions, data), dates[-1] if dates else None, noms)}


# --- Aperçu et enregistrement -----------------------------------------------------------
def examiner(texte, data: dict, aujourdhui: date | None = None) -> dict:
    """Reconnaît et contrôle un texte collé, sans rien écrire. `type` : « theses » ou « avis » ; `contenu` : ce qui serait enregistré."""
    try:
        brut = extraire_json(texte)
    except ValueError as exc:
        return {"success": False, "type": None, "erreurs": [str(exc)], "avertissements": [], "resume": None}
    if "positions" in brut or "plan_execution" in brut:
        erreurs = _verifier_theses(brut)
        document = brut.get("document")
        version = _texte(document.get("version")) if isinstance(document, dict) else None
        avertissements = [] if erreurs else _avertissements_theses(brut, _lignes_du_rapport(data))
        try:
            ancien = _lire(config.THESES_FILE)
        except PrevisionsIllisibles as exc:
            ancien = None
            erreurs.append(str(exc))
        ancienne = (ancien or {}).get("document")
        ancienne = _texte(ancienne.get("version")) if isinstance(ancienne, dict) else None
        if version and ancienne and version < ancienne:
            avertissements.insert(0, f"Version {version}, plus ancienne que celle enregistrée ({ancienne}).")
        resume = {"version": version, "remplace": ancien is not None, "positions": len(_liste(brut, "positions")),
                  "ordres": len(_ordres(brut, {})), "propositions": len(_propositions(brut)), "evenements": len(_liste(brut, "calendrier"))}
        return {"success": not erreurs, "type": "theses", "erreurs": erreurs, "avertissements": avertissements, "resume": resume, "contenu": brut}
    prevision, erreurs = _verifier_prevision(brut, aujourdhui or date.today())
    try:
        if prevision["date"] in {p["date"] for p in lire_previsions()}:
            erreurs.append(f"Un avis du {date.fromisoformat(prevision['date']):%d/%m/%Y} est déjà enregistré. Il ne se remplace pas, pour que le "
                           "bilan reste honnête.")
    except PrevisionsIllisibles as exc:
        erreurs.append(str(exc))
    avertissements = [] if erreurs else _avertissements_prevision(brut, prevision, data)
    return {"success": not erreurs, "type": "avis", "erreurs": erreurs, "avertissements": avertissements, "resume": prevision, "contenu": prevision}


def enregistrer(texte, data: dict, aujourdhui: date | None = None) -> dict:
    """Refait les contrôles, copie l'ancien fichier dans sauvegardes/, puis écrit."""
    examen = examiner(texte, data, aujourdhui)
    if not examen["success"]:
        return {"success": False, "error": " ".join(examen["erreurs"][:4])}
    if examen["type"] == "theses":
        chemin, contenu = config.THESES_FILE, examen["contenu"]
    else:
        prevision = {**examen["contenu"], "enregistree_le": datetime.now().isoformat(timespec="seconds")}
        chemin, contenu = config.PREVISIONS_FILE, {"previsions": sorted([*lire_previsions(), prevision], key=lambda p: p["date"])}
    try:
        sauvegarder_copie(chemin, config.BACKUPS_DIR, config.NB_SAUVEGARDES_MAX)
        ecrire_atomique(chemin, json.dumps(contenu, indent=1, ensure_ascii=False))
    except (OSError, ValueError) as exc:  # ValueError : caractère impossible à encoder
        log.error("Écriture de %s impossible : %s", chemin.name, exc)
        return {"success": False, "error": f"Écriture impossible, rien n'a été modifié : {exc}"}
    return {"success": True, "type": examen["type"]}


# --- Avis déposés par la tâche hebdomadaire ------------------------------------------------
def importer_depot(data: dict, aujourdhui: date | None = None) -> dict:
    """Enregistre les avis de rapports/avis_ia qui ne le sont pas encore, avec les mêmes contrôles qu'un avis collé. Seulement des
    avis : un document de thèses, donc des seuils, demande toujours l'accord de l'utilisateur. Les fichiers restent en place.

    L'âge est compté au jour du dépôt : un avis écrit à temps reste valable si l'application est ouverte plus tard.
    `importes` : dates enregistrées ; `erreur` : seulement pour le dépôt le plus récent, un ancien refus n'intéresse plus personne."""
    dossier, erreur = config.AVIS_DEPOT_DIR, None
    importes: list[str] = []
    try:
        if dossier.parent.is_dir():
            dossier.mkdir(exist_ok=True)
        fichiers = sorted(f for f in dossier.glob("avis_*.json") if f.is_file() and not f.is_symlink())
        connus = {p["date"] for p in lire_previsions()}
    except (OSError, PrevisionsIllisibles) as exc:  # previsions.json abîmé : déjà signalé par `etat`
        log.warning("Avis déposés non lus : %s", exc)
        return {"importes": importes, "erreur": erreur}
    for f in fichiers:
        erreur = None
        try:
            infos = f.stat()
            if infos.st_size > 4 * TAILLE_MAX:
                raise ValueError("Fichier trop long.")
            texte = f.read_text(encoding="utf-8-sig")
            brut = extraire_json(texte)
            if str(brut.get("date")) in connus:
                continue
            if "positions" in brut or "plan_execution" in brut:
                raise ValueError("C'est un document de thèses : il s'importe à la main.")
            res = enregistrer(texte, data, min(aujourdhui or date.today(), date.fromtimestamp(infos.st_mtime)))
            if not res["success"]:
                raise ValueError(res["error"])
        except (OSError, ValueError, PrevisionsIllisibles) as exc:  # ValueError : aussi un fichier qui n'est pas en UTF-8
            log.warning("Avis déposé refusé (%s) : %s", f.name, exc)
            detail = "fichier illisible." if isinstance(exc, (OSError, UnicodeDecodeError)) else str(exc)
            erreur = f"L'avis déposé ({f.name}) n'a pas été enregistré : {detail}"
            continue
        connus.add(brut["date"])
        importes.append(brut["date"])
        log.info("Avis déposé enregistré : %s", f.name)
    return {"importes": importes, "erreur": erreur}


# --- Consigne à donner à l'IA --------------------------------------------------------------
def consigne(data: dict, aujourdhui: date | None = None) -> str:
    """Texte à ajouter à la demande d'analyse hebdomadaire : même format que celui contrôlé ici. Aucun montant."""
    tickers = list(_lignes_du_rapport(data))
    exemple = {"version": VERSION, "date": (aujourdhui or date.today()).isoformat(), "rapport": "nom du rapport analysé",
               "synthese": "Une ou deux phrases.",
               "lignes": [{"ticker": tickers[0] if tickers else "TICKER.PA", "these": "intacte", "horizon_jours": HORIZON_CONSEILLE,
                           "proba_battre_indice_pct": 50, "raison": "Le fait de la semaine qui justifie cet avis.",
                           "invalidation": "Ce qui le ferait changer."}],
               "evenements": [{"date": "AAAA-MM-JJ", "nom": "Résultats annuels", "attendu": "Ce que le marché attend.",
                               "tickers": tickers[:1] or ["TICKER.PA"]}]}
    return "\n".join([
        "À la toute fin de l'analyse, ajoute un seul bloc de code JSON, que je colle dans mon application. Format exact :", "",
        "```json", json.dumps(exemple, indent=2, ensure_ascii=False), "```", "", "Règles :",
        f"- Une entrée par ligne du portefeuille : {', '.join(tickers) or 'toutes celles du rapport'}.",
        "- « date » : jour de l'analyse, AAAA-MM-JJ.",
        f"- « these » : {', '.join(STATUTS_THESE)}, d'après les critères d'invalidation et signaux d'alerte de mon document de thèses. "
        "Changer de statut demande un fait vérifiable, cité dans « raison ».",
        f"- « proba_battre_indice_pct » : probabilité, de 1 à 99, que la ligne fasse mieux que le {config.BENCHMARK_INDICE}, dividendes compris, sur "
        f"« horizon_jours » jours ({HORIZON_CONSEILLE}). Sans raison précise, ou pour un fonds qui suit cet indice, réponds 50 : c'est une bonne réponse. Ces avis seront comparés au réel.",
        "- « evenements » : dates des 30 prochains jours, vérifiées. Une date incertaine s'écrit « ≈ mi février 2027 ».",
        "- Aucun objectif de cours, aucun montant, aucun seuil d'ordre : ils viennent de mon document de thèses.",
        "- Ne mets que des nombres sans guillemets pour les champs chiffrés, et aucun commentaire dans le JSON.", ""])
