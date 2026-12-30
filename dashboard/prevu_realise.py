# -*- coding: utf-8 -*-
"""
« Prévu et réalisé » : ce que les anciens rapports annonçaient, comparé à ce qui s'est passé.

1. Fourchette Monte Carlo d'un ancien rapport (scénario central, 8 cas sur 10) et performance réelle depuis. Celle-ci
   enchaîne les rapports : à chaque intervalle, effet des cours sur les titres gardés / valeur de départ. Un versement,
   un achat ou une vente ne compte donc pas comme un gain ou une perte.
2. Même performance réelle sur une semaine et sur un mois (`performances`, carte « Performance » de l'accueil).
3. VaR : nombre de jours plus mauvais que la VaR calculée avec les seuls jours précédents, comparé au nombre attendu.

Seuls les 10 derniers rapports sont conservés : l'essentiel de chacun (positions, fourchette) est gardé dans
rapports/suivi_previsions.json, complété à l'ouverture et à chaque génération.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date
from itertools import accumulate
from pathlib import Path

import numpy as np

from dashboard import config
from dashboard import data_loader as dl
from dashboard.comparaison import effets_cours
from dashboard.io_utils import ecrire_atomique

log = logging.getLogger("dashboard.prevu_realise")

# Jours de bourse où la fourchette est gardée ; interpolée entre deux
JOURS_GARDES = (1, 2, 3, 4, 5, 7, 10, 13, 16, 21, 30, 42, 63, 126, 252)
HORIZON_JOURS = 21     # un mois de bourse
JOURS_MIN = 5          # avant, trop tôt pour conclure
VAR_NIVEAU = 0.05      # la VaR à 95 % doit être dépassée 5 % des jours
VAR_FENETRE = 120      # jours précédents utilisés pour chaque VaR
VAR_JOURS_MIN = 60     # jours contrôlés au minimum
CLES = ("p10", "p50", "p90")
# Carte « Performance » : durée visée en jours, puis écart accepté ; au-delà, ce n'est plus une semaine ou un mois
PERIODES = {"semaine": (7, 5, 10), "mois": (30, 26, 35)}


# --- Suivi : l'essentiel de chaque rapport ------------------------------------
def _fourchette(data: dict) -> dict | None:
    """Fourchette du scénario de référence, en % de la valeur de départ."""
    mc = data.get("monte_carlo")
    if not isinstance(mc, dict):
        return None
    scenario = next((s for s in mc.get("scenarios") or [] if s.get("id") == mc.get("scenario_reference")), None)
    depart = dl._num((mc.get("parametres") or {}).get("valeur_initiale"))
    if scenario is None or not depart or depart <= 0:
        return None
    n = min((len(scenario.get(c) or []) for c in CLES), default=0)
    jours = [j for j in JOURS_GARDES if j <= n]
    valeurs = {c: [dl._num(scenario[c][j - 1]) for j in jours] for c in CLES}
    pct = {c: [round((v / depart - 1) * 100, 2) for v in serie if v is not None] for c, serie in valeurs.items()}
    return {"jours": jours, **pct} if jours and all(len(serie) == len(jours) for serie in pct.values()) else None


def resumer_rapport(data: dict, fichier: str) -> dict | None:
    """`jour` : date du dernier cours, qui peut précéder celle du rapport (généré la nuit ou le week-end)."""
    moment, valeur = dl.moment_rapport(data, fichier), dl._num((data.get("metriques_globales") or {}).get("valeur_totale"))
    if not moment or not valeur or valeur <= 0:
        return None
    positions = [p for p in data["positions"] if isinstance(p, dict)]
    dates = [p["date_cours"] for p in positions if isinstance(p.get("date_cours"), str)]
    return {"moment": moment, "jour": max(dates, default=moment)[:10], "valeur_totale": valeur,
            "positions": {p["ticker"]: [dl._num(p.get("quantite")), dl._num(p.get("valeur"))]
                          for p in dl.agreger_positions(positions) if not dl._est_cash(p)},
            "fourchette": _fourchette(data)}


def mettre_a_jour_suivi(base_dir: str | Path | None = None) -> dict[str, dict]:
    """Ajoute au suivi les rapports qui n'y sont pas encore. Ceux dont le fichier a disparu y restent."""
    dossier = (Path(base_dir) if base_dir else config.ROOT_DIR) / "rapports"
    chemin = dossier / config.SUIVI_PREVISIONS_FILE.name
    suivi, reecriture = dl._lire_historique(chemin)
    modifie = False
    for f in dossier.glob("data_dashboard_*.json"):
        if f.name in suivi:
            continue
        try:
            resume = resumer_rapport(dl.charger_rapport(f)[0], f.name)
        except dl.RapportError as exc:
            log.warning("Rapport ignoré dans le suivi des prévisions (%s) : %s", f.name, exc)
            continue
        if resume:
            suivi[f.name] = resume
            modifie = True
    if modifie and reecriture:
        try:
            ecrire_atomique(chemin, json.dumps(suivi, separators=(",", ":"), ensure_ascii=False))
        except OSError as exc:
            log.warning("Suivi des prévisions non enregistré : %s", exc)
    return suivi


# --- Fourchette et performance réelle -----------------------------------------
def _jours_bourse(debut: str, fin: str) -> int:
    return int(np.busday_count(debut, fin))  # jours fériés comptés : écart d'un jour au plus par mois


def _borne(fourchette: dict, cle: str, jour: int) -> float:
    return round(float(np.interp(jour, [0, *fourchette["jours"]], [0.0, *fourchette[cle]])), 2)


def performance_enchainee(rapports: list[dict]) -> list[dict] | None:
    """Performance réelle depuis le premier rapport, en %, au dernier rapport de chaque jour de cours.
    None si un cours manque : rien n'est supposé."""
    depart, niveau = rapports[0]["jour"], 1.0
    points = {0: {"jour": 0, "date": depart, "pct": 0.0}}
    for avant, apres in zip(rapports, rapports[1:]):
        effets = effets_cours(avant["positions"], apres["positions"])
        if effets is None:
            return None
        niveau *= 1 + sum(effets.values()) / avant["valeur_totale"]
        jour = _jours_bourse(depart, apres["jour"])
        points[jour] = {"jour": jour, "date": apres["jour"], "pct": round((niveau - 1) * 100, 2)}
    return [points[j] for j in sorted(points)]


def comparer_fourchette(suivi: dict[str, dict], historique: list[dict], moment: str | None) -> dict | None:
    """Rapport de référence : le plus récent d'au moins un mois de bourse, à défaut le plus ancien. None sans rapport d'un
    jour de cours antérieur. Les rapports exclus ne servent ni de référence ni d'étape."""
    if not moment:
        return None
    exclus = {r["fichier"] for r in historique if r["exclu"]}
    rapports = sorted((r for nom, r in suivi.items() if nom not in exclus and r["moment"] <= moment), key=lambda r: r["moment"])
    if not rapports or rapports[-1]["moment"] != moment:
        return None  # rapport affiché exclu ou hors suivi
    # La nuit, Yahoo peut rendre des cours plus anciens que ceux du rapport précédent : le calendrier ne recule pas
    jours = list(accumulate((r["jour"] for r in rapports), max))
    rapports = [{**r, "jour": j} for r, j in zip(rapports, jours)]
    candidats = [(i, _jours_bourse(r["jour"], rapports[-1]["jour"])) for i, r in enumerate(rapports) if r.get("fourchette")]
    candidats = [(i, n) for i, n in candidats if 1 <= n <= JOURS_GARDES[-1]]
    if not candidats:
        return None
    anciens = [c for c in candidats if c[1] >= HORIZON_JOURS]
    rang, ecoules = anciens[-1] if anciens else candidats[0]
    reference, realise = rapports[rang], performance_enchainee(rapports[rang:])
    if realise is None:
        return None
    f, atteint = reference["fourchette"], realise[-1]["pct"]
    horizon = min(max(HORIZON_JOURS, ecoules), f["jours"][-1])
    if ecoules > horizon:
        return None
    bas, median, haut = (_borne(f, c, ecoules) for c in CLES)
    return {"reference": reference["moment"], "date_depart": reference["jour"], "jours_ecoules": ecoules, "horizon_jours": horizon,
            "fourchette": [{"jour": j, **{c: _borne(f, c, j) for c in CLES}} for j in range(horizon + 1)],
            "realise": realise, "realise_pct": atteint, "ecart_median_points": round(atteint - median, 2),
            "position": "sous" if atteint < bas else ("dessus" if atteint > haut else "dans"), "trop_tot": ecoules < JOURS_MIN}


def _performance_periode(rapports: list[dict], vise: int, mini: int, maxi: int) -> dict | None:
    """Depuis le rapport le plus proche de `vise` jours : à distance égale, le plus ancien ; le dernier de sa journée."""
    fin = date.fromisoformat(rapports[-1]["moment"][:10])
    ecarts = [(i, (fin - date.fromisoformat(r["moment"][:10])).days) for i, r in enumerate(rapports)]
    candidats = [(i, n) for i, n in ecarts if mini <= n <= maxi]
    if not candidats:
        return None
    rang, jours = min(candidats, key=lambda c: (abs(c[1] - vise), -c[1], -c[0]))
    etapes = rapports[rang:]
    effets = [effets_cours(a["positions"], b["positions"]) for a, b in zip(etapes, etapes[1:])]
    if any(e is None for e in effets):
        return None
    niveau = math.prod(1 + sum(e.values()) / a["valeur_totale"] for e, a in zip(effets, etapes) if e is not None)
    return {"pct": round((niveau - 1) * 100, 2), "eur": round(sum(sum(e.values()) for e in effets if e is not None), 2),
            "depuis": etapes[0]["moment"], "jours": jours, "estimee": False}


def performances(data: dict, historique: list[dict], base_dir: str | Path | None = None) -> dict[str, dict | None]:
    """Performance sur une semaine et sur un mois : effet des cours, enchaîné de rapport en rapport ; achats, ventes et versements n'y
    comptent pas. Tant que le suivi ne remonte pas à un mois, celle du mois est `estimee` : lignes actuelles appliquées au passé, comme
    « Face au MSCI World ». None si rien ne permet de la calculer."""
    moment, exclus = dl.moment_rapport(data), {r["fichier"] for r in historique if r["exclu"]}
    rapports = sorted((r for nom, r in mettre_a_jour_suivi(base_dir).items() if moment and nom not in exclus and r["moment"] <= moment),
                      key=lambda r: r["moment"])
    connu = bool(rapports) and rapports[-1]["moment"] == moment  # sinon : rapport affiché exclu ou hors suivi
    resultat = {nom: _performance_periode(rapports, *bornes) if connu else None for nom, bornes in PERIODES.items()}
    ecart = dl.ecart_indice(data)
    if resultat["mois"] is None and ecart:
        courbe = data["courbe_nav"]
        fin, debut = courbe["valeurs"][-1], courbe["valeurs"][courbe["dates"].index(ecart["depuis"])]
        jours = (date.fromisoformat(courbe["dates"][-1]) - date.fromisoformat(ecart["depuis"])).days
        resultat["mois"] = {"pct": ecart["portefeuille_pct"], "eur": round(fin - debut, 2) if dl._num(fin) is not None else None,
                            "depuis": ecart["depuis"], "jours": jours, "estimee": True}
    return resultat


# --- Contrôle de la VaR ---------------------------------------------------------
def _binomiale(n: int, p: float) -> list[float]:
    """Probabilités cumulées d'observer au plus k dépassements sur n jours."""
    cumul, resultat = 0.0, []
    for k in range(n + 1):
        cumul += math.comb(n, k) * p ** k * (1 - p) ** (n - k)
        resultat.append(cumul)
    return resultat


def controler_var(data: dict) -> dict | None:
    """Jours où la perte a dépassé la VaR 95 % calculée sur les VAR_FENETRE jours précédents. La courbe est celle du rapport :
    poids actuels appliqués au passé. `verdict` : nombre compatible avec 5 % des jours (intervalle à 90 %), ou non."""
    valeurs = [dl._num(v) for v in (data.get("courbe_nav") or {}).get("valeurs") or []]
    if len(valeurs) < VAR_FENETRE + VAR_JOURS_MIN + 1 or any(v is None or v <= 0 for v in valeurs):
        return None
    v = np.array(valeurs, dtype=float)
    r = v[1:] / v[:-1] - 1
    jours = len(r) - VAR_FENETRE
    depassements = sum(bool(r[i] < np.percentile(r[i - VAR_FENETRE:i], VAR_NIVEAU * 100)) for i in range(VAR_FENETRE, len(r)))
    cumul = _binomiale(jours, VAR_NIVEAU)
    verdict = "coherente"
    if depassements and 1 - cumul[depassements - 1] < 0.05:
        verdict = "sous_estimee"  # nettement plus de mauvais jours que prévu
    elif cumul[depassements] < 0.05:
        verdict = "surestimee"
    return {"jours": jours, "fenetre": VAR_FENETRE, "depassements": depassements, "attendus": round(jours * VAR_NIVEAU, 1), "verdict": verdict}


def prevu_realise(data: dict, historique: list[dict], base_dir: str | Path | None = None) -> dict:
    return {"fourchette": comparer_fourchette(mettre_a_jour_suivi(base_dir), historique, dl.moment_rapport(data)),
            "var": controler_var(data)}
