# -*- coding: utf-8 -*-
"""
« Depuis le dernier mercredi » : écart entre le rapport affiché et celui du mercredi précédent, hors rapports exclus.

La variation de valeur vient de l'index des rapports, qui survit à leur suppression ; les lignes et les alertes demandent
le fichier de ce rapport (None s'il n'existe plus : rien n'est supposé). La rotation des rapports le garde (`fichiers_a_garder`).
"""
from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from pathlib import Path

from dashboard import config
from dashboard import data_loader as dl
from dashboard.alertes import comparer_alertes

log = logging.getLogger("dashboard.comparaison")

MERCREDI = 2  # date.weekday()


def rapport_reference(moment: str | None, historique: list[dict]) -> dict | None:
    """Dernier rapport non exclu du mercredi précédant le rapport affiché : le mercredi, celui de la semaine d'avant. Sans rapport ce
    mercredi-là, le dernier qui le précède, jamais un plus récent : actualiser ne change donc pas la référence."""
    if not moment:
        return None
    jour = date.fromisoformat(moment[:10])
    limite = (jour - timedelta(days=(jour.weekday() - MERCREDI) % 7 or 7)).isoformat()
    return max((r for r in historique if not r["exclu"] and r["valeur_totale"] is not None and r["moment"] and r["moment"][:10] <= limite),
               key=lambda r: r["moment"], default=None)


def fichiers_a_garder(moment: str | None, historique: list[dict]) -> set[str]:
    """Rapports que la rotation ne doit pas supprimer : référence du jour et celle des jours suivants (la même, sauf le mercredi)."""
    if not moment:
        return set()
    lendemain = (date.fromisoformat(moment[:10]) + timedelta(days=1)).isoformat()
    return {r["fichier"] for m in (moment, lendemain) if (r := rapport_reference(m, historique))}


def _egaux(a: float | None, b: float | None) -> bool:
    return a == b if a is None or b is None else math.isclose(a, b, rel_tol=1e-9)


def comparer_lignes(avant: list[dict], apres: list[dict]) -> dict[str, list[dict]]:
    """Lignes ajoutées, retirées ou modifiées (quantité ou prix d'achat), lots agrégés et liquidités comprises.
    Une ligne de quantité nulle n'est pas détenue."""
    def detenues(positions: list[dict]) -> dict[str, dict]:
        return {p["ticker"]: p for p in dl.agreger_positions(positions) if dl._num(p.get("quantite")) != 0}

    def ligne(ticker: str) -> dict:
        p, a, b = apres_par.get(ticker) or avant_par[ticker], avant_par.get(ticker, {}), apres_par.get(ticker, {})
        return {"ticker": ticker, "nom": p.get("nom") or ticker, "liquidites": config.est_liquidites(ticker, p.get("type")),
                "quantite_avant": dl._num(a.get("quantite")), "quantite_apres": dl._num(b.get("quantite")),
                "prix_achat_avant": dl._num(a.get("prix_achat")), "prix_achat_apres": dl._num(b.get("prix_achat"))}

    avant_par, apres_par = detenues(avant), detenues(apres)
    communes = [ligne(t) for t in apres_par if t in avant_par]
    return {"ajoutees": [ligne(t) for t in apres_par if t not in avant_par],
            "retirees": [ligne(t) for t in avant_par if t not in apres_par],
            "modifiees": [l for l in communes if not (_egaux(l["quantite_avant"], l["quantite_apres"])
                                                      and _egaux(l["prix_achat_avant"], l["prix_achat_apres"]))]}


def effets_cours(avant: dict[str, list], apres: dict[str, list]) -> dict[str, float] | None:
    """Effet des cours en euros, par ticker détenu aux deux dates : titres gardés x variation du cours. Les deux arguments
    donnent [quantité, valeur] par ticker, hors liquidités. Un achat ou une vente n'y entre pas. None si un cours manque."""
    effets = {}
    for ticker, (q0, v0) in avant.items():
        q1, v1 = apres.get(ticker, (0, None))
        if q0 == 0 or q1 == 0:
            continue
        if q0 is None or v0 is None or q1 is None or v1 is None:
            return None
        p0, p1, rapport = v0 / q0, v1 / q1, q1 / q0
        # Division ou regroupement d'actions : la quantité change (au moins du simple au double) et le cours en sens inverse
        divise = (rapport >= 2 or rapport <= 0.5) and p0 > 0 and 0.8 <= p1 / p0 * rapport <= 1.25
        effets[ticker] = v1 - v0 if divise else min(q0, q1) * (p1 - p0)
    return effets


def contributions(avant: list[dict], apres: list[dict], variation: float | None) -> dict | None:
    """Ce qui explique la variation de valeur : effet des cours, ligne par ligne, puis le reste, c'est-à-dire les achats,
    ventes, versements, retraits et dividendes."""
    def par_ticker(positions: list[dict]) -> dict[str, list]:
        return {p["ticker"]: [dl._num(p.get("quantite")), dl._num(p.get("valeur"))]
                for p in dl.agreger_positions(positions) if not dl._est_cash(p)}

    effets = effets_cours(par_ticker(avant), par_ticker(apres))
    if effets is None or variation is None:
        return None
    noms = {p["ticker"]: p.get("nom") or p["ticker"] for p in dl.agreger_positions(apres)}
    total = sum(effets.values())
    return {"lignes": [{"ticker": t, "nom": noms[t], "effet": round(e, 2)}
                       for t, e in sorted(effets.items(), key=lambda x: -abs(x[1]))],
            "cours": round(total, 2), "mouvements": round(variation - total, 2)}


def comparer_au_precedent(data: dict, historique: list[dict], base_dir: str | Path | None = None) -> dict:
    """precedent = None sans rapport jusqu'au mercredi de référence ; lignes et alertes = None si son fichier n'est plus lisible."""
    moment = dl.moment_rapport(data)
    prec = rapport_reference(moment, historique)
    res: dict = {"precedent": None, "variation_eur": None, "variation_pct": None, "lignes": None, "alertes": None, "contributions": None,
                 "affiche_exclu": any(r["exclu"] and r["moment"] == moment for r in historique)}
    if prec is None:
        return res
    res["precedent"] = {"fichier": prec["fichier"], "moment": prec["moment"], "valeur_totale": prec["valeur_totale"]}
    valeur, avant = dl._num((data.get("metriques_globales") or {}).get("valeur_totale")), prec["valeur_totale"]
    if valeur is not None:
        res["variation_eur"] = round(valeur - avant, 2)
        res["variation_pct"] = round((valeur / avant - 1) * 100, 2) if avant > 0 else None
    chemin = (Path(base_dir) if base_dir else config.ROOT_DIR) / "rapports" / prec["fichier"]
    if not chemin.exists():
        return res
    try:
        ancien, _, _ = dl.charger_rapport(chemin)
    except dl.RapportError as exc:
        log.warning("Rapport de référence illisible, lignes et alertes non comparées (%s) : %s", chemin.name, exc)
        return res
    res["lignes"] = comparer_lignes(ancien["positions"], data.get("positions") or [])
    res["alertes"] = comparer_alertes(ancien, data)
    res["contributions"] = contributions(ancien["positions"], data.get("positions") or [], res["variation_eur"])
    return res
