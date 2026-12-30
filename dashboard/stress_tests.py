# -*- coding: utf-8 -*-
"""
Scénarios de choc appliqués au rapport affiché : marché (transmis par le bêta de chaque ligne) et secteur bancaire.

Calculés à l'ouverture : un ancien rapport en profite aussi. Le scénario libre, saisi à l'écran, est calculé par
effetsDesChocs (js/scenarios.js) à partir des mêmes lignes et rend la même structure.

Conventions
-----------
* Effet d'une ligne = valeur x choc ; une ligne ne peut pas perdre plus de 100 %. Un effet négatif est une perte.
* Les liquidités ne bougent pas, mais comptent dans la valeur totale à laquelle la perte est rapportée.
* Bêta négatif : gardé tel quel, la ligne gagne quand le marché baisse. Le total sans ces gains est donné à part.
* Bêta inconnu : effet inconnu (None) et non nul ; la ligne sort du total, et la part couverte est indiquée.
* Choc de secteur : aucune contagion aux autres lignes, et le contenu des ETF n'est pas détaillé.
"""
from __future__ import annotations

from itertools import combinations
from typing import Callable

from dashboard import config
from dashboard import data_loader as dl


def lignes_exposees(data: dict) -> list[dict]:
    """Une entrée par ticker détenu, hors liquidités."""
    return [{"ticker": p["ticker"], "nom": p.get("nom") or p["ticker"], "valeur": dl._num(p.get("valeur")), "beta": dl._num(p.get("beta")),
             "secteur": p.get("secteur") or config.NON_CLASSE, "zone": p.get("zone_geo") or config.NON_CLASSE}
            for p in dl.agreger_positions(data.get("positions") or []) if not dl._est_cash(p) and dl._num(p.get("valeur")) != 0]


def appliquer(lignes: list[dict], total: float, choc_pct: Callable[[dict], float | None]) -> dict:
    """Effet d'un choc par ligne (en %, None si inconnu). `effet_eur` et `effet_pct` sont None si aucune ligne n'est couverte."""
    detail = []
    for ligne in lignes:
        choc = choc_pct(ligne)
        choc = None if choc is None else max(choc, -100.0)
        effet = None if choc is None or ligne["valeur"] is None else ligne["valeur"] * choc / 100
        detail.append({**ligne, "choc_pct": dl._arrondi(choc, 2), "effet_eur": effet})
    connus = [l for l in detail if l["effet_eur"] is not None]
    effet_total = sum(l["effet_eur"] for l in connus) if connus or not detail else None
    investi = sum(l["valeur"] or 0.0 for l in lignes)
    return {"effet_eur": dl._arrondi(effet_total, 2), "effet_pct": None if effet_total is None else round(effet_total / total * 100, 2),
            "part_couverte_pct": round(sum(l["valeur"] for l in connus) / investi * 100, 1) if investi > 0 else None,
            "non_couvertes": [l["ticker"] for l in detail if l["effet_eur"] is None],
            "lignes": [{**l, "effet_eur": dl._arrondi(l["effet_eur"], 2)}
                       for l in sorted(detail, key=lambda l: (l["effet_eur"] is None, l["effet_eur"] or 0.0))]}


def choc_marche(lignes: list[dict], total: float, choc: float = config.CHOC_MARCHE_PCT) -> dict:
    r = appliquer(lignes, total, lambda l: None if l["beta"] is None else l["beta"] * choc)
    gains = sum(l["effet_eur"] for l in r["lignes"] if l["effet_eur"] is not None and l["effet_eur"] * choc < 0)  # bêtas négatifs
    return {"choc_pct": choc, **r, "gains_beta_negatif_eur": round(gains, 2),
            "effet_sans_gains_pct": None if r["effet_eur"] is None else round((r["effet_eur"] - gains) / total * 100, 2)}


def choc_secteurs(lignes: list[dict], total: float, secteurs: list[str], choc: float = config.CHOC_BANQUE_PCT) -> dict:
    return {"choc_pct": choc, "secteurs": secteurs, **appliquer(lignes, total, lambda l: choc if l["secteur"] in secteurs else 0.0)}


def scenarios(data: dict) -> dict | None:
    """`banque` : un résultat par combinaison des secteurs en option, « Banque » seule en premier. None sans valeur totale."""
    total = dl._num((data.get("metriques_globales") or {}).get("valeur_totale"))
    if total is None or total <= 0:
        return None
    lignes, options = lignes_exposees(data), config.CHOC_BANQUE_OPTIONS
    return {"marche": choc_marche(lignes, total),
            "banque": [choc_secteurs(lignes, total, ["Banque", *ajout]) for n in range(len(options) + 1) for ajout in combinations(options, n)]}
