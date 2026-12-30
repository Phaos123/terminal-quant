# -*- coding: utf-8 -*-
"""
Une entrée par ticker, pour le tableau des positions et la fiche d'une ligne : lots réunis (avec leur détail), poids,
plus-value, lignes les plus corrélées, cours sur un an et MM50.

Calculé à l'ouverture à partir du rapport : un ancien rapport en profite aussi, sauf la courbe s'il ne contient pas les cours.
La part du risque n'est pas ici : elle dépend des poids du simulateur et n'a qu'une définition, simCompute (page-simulateur.js).
"""
from __future__ import annotations

from datetime import date, timedelta

from dashboard import config
from dashboard import data_loader as dl
from dashboard.alertes import lignes_detenues, paires_correlees

NB_CORRELEES = 3
JOURS_AFFICHES = 365


def _plus_value(lot: dict) -> float | None:
    """Valeur moins coût d'achat ; None si l'un manque. Un prix d'achat nul compte comme absent, comme dans le générateur."""
    valeur, quantite, prix = (dl._num(lot.get(c)) for c in ("valeur", "quantite", "prix_achat"))
    if valeur is None or quantite is None or prix is None or quantite <= 0 or prix <= 0:
        return None
    return valeur - quantite * prix


def _detail_lots(lots: list[dict], liquidites: bool) -> list[dict]:
    detail = []
    for lot in lots:
        gain = None if liquidites else _plus_value(lot)
        detail.append({"nom": lot.get("nom"), "quantite": dl._num(lot.get("quantite")), "valeur": dl._num(lot.get("valeur")),
                       "prix_achat": None if liquidites else dl._num(lot.get("prix_achat")) or None,
                       "plus_value": dl._arrondi(gain, 2),
                       "performance_pct": None if gain is None else dl._num(lot.get("performance_pct"))})
    return detail


def courbe_ligne(cours, ticker: str) -> dict | None:
    """Cours de la dernière année et MM50, jours sans cours retirés. La MM50 porte sur les 50 derniers cours connus, comme la
    surchauffe : None tant qu'il n'y en a pas assez. None sans cours (ancien rapport, liquidités)."""
    cours = cours if isinstance(cours, dict) else {}
    dates, valeurs = cours.get("dates") or [], (cours.get("valeurs") or {}).get(ticker) or []
    if len(dates) != len(valeurs):
        return None
    points = [(d, v) for d, v in ((d, dl._num(v)) for d, v in zip(dates, valeurs)) if v is not None]
    if len(points) < 2:
        return None
    debut = (date.fromisoformat(points[-1][0]) - timedelta(days=JOURS_AFFICHES)).isoformat()
    prix, n = [v for _, v in points], config.FENETRE_MM
    premier = next(i for i, (d, _) in enumerate(points) if d >= debut)
    return {"dates": [d for d, _ in points[premier:]], "cours": prix[premier:],
            "mm50": [round(sum(prix[i + 1 - n:i + 1]) / n, 4) if i + 1 >= n else None for i in range(premier, len(prix))]}


def construire_lignes(data: dict) -> list[dict]:
    """Lignes du rapport dans leur ordre, une par ticker : indicateurs de la position, et en plus liquidites, detail_lots,
    lots_sans_prix, plus_value, poids_pct, correlees et courbe.

    Plus-value et performance portent sur les lots dont le prix d'achat est connu ; lots_sans_prix compte les autres. Le prix
    d'achat moyen n'est donné que s'ils le sont tous."""
    positions = data.get("positions") or []
    total = dl._num((data.get("metriques_globales") or {}).get("valeur_totale"))
    detenues = lignes_detenues(positions)
    paires = paires_correlees(data.get("matrice_correlation"), detenues)
    lignes = []
    for p in dl.agreger_positions(positions):
        ticker = p["ticker"]
        lots = [l for l in positions if isinstance(l.get("ticker"), str) and l["ticker"].strip() == ticker]
        liquidites = config.est_liquidites(ticker, p.get("type"))
        detail = _detail_lots(lots, liquidites)
        gains = [l["plus_value"] for l in detail if l["plus_value"] is not None]
        valeur = dl._num(p.get("valeur"))
        voisines = sorted(((b if a == ticker else a, v) for a, b, v in paires if ticker in (a, b)), key=lambda x: -x[1])
        lignes.append({
            **p,
            "nom": "Liquidités" if liquidites and len(lots) > 1 else p.get("nom") or ticker,
            "liquidites": liquidites,
            "prix_achat": None if liquidites else dl._num(p.get("prix_achat")) or None,
            "performance_pct": dl._num(p.get("performance_pct")) if gains else None,  # liquidités : rien à mesurer
            "plus_value": round(sum(gains), 2) if gains else None,
            "lots_sans_prix": 0 if liquidites else sum(1 for l in detail if l["quantite"] and l["prix_achat"] is None),
            "detail_lots": detail,
            "poids_pct": valeur / total * 100 if valeur is not None and total and total > 0 else None,
            "correlees": [{"ticker": t, "nom": detenues[t].get("nom") or t, "valeur": v} for t, v in voisines[:NB_CORRELEES]],
            "courbe": courbe_ligne(data.get("cours"), ticker),
        })
    return lignes
