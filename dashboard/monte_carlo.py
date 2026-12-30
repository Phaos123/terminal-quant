# -*- coding: utf-8 -*-
"""
Simulation de Monte Carlo du portefeuille : bootstrap par blocs, scénarios de rendement imposés aux placements.

Principes
---------
* Le RISQUE vient de l'historique : on rééchantillonne par blocs de jours consécutifs le
  rendement quotidien des placements (poids actuels, hors liquidités). Les blocs conservent les corrélations
  entre lignes (elles sont déjà dans la série agrégée) et l'enchaînement des périodes calmes
  et agitées (clustering de volatilité), ce que ne fait pas un tirage gaussien indépendant.
* Le RENDEMENT n'est PAS tiré du passé : la moyenne historique est retirée (série démoyennée),
  puis chaque scénario ajoute une dérive annuelle IMPOSÉE (hypothèse, pas une prévision).
* Les LIQUIDITÉS sont une poche à part : elles suivent leur propre taux, sans tirage, donc sans volatilité. Aucun
  rééquilibrage entre les deux poches. Le rendement total d'un scénario est la moyenne des deux taux, pondérée par leur part.
* Les scénarios partagent les mêmes chocs (nombres aléatoires communs) : ils ne diffèrent que
  par la dérive. Un scénario « régime agité » rééchantillonne uniquement les blocs les plus
  volatils de l'historique (corrélations et volatilité de crise), avec la dérive centrale.
* Entièrement vectorisé : 10 000 trajectoires x 252 jours en moins d'une seconde, ~40 Mo.
* Graine fixe : mêmes données => mêmes résultats.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

JOURS_PAR_AN = 252
CHANCES_JOURS_MIN = 120  # cours nécessaires pour estimer la chance de toucher un seuil


def serie_portefeuille(df_rendements, poids: dict, couverture_min: float = 0.6):
    """Rendement quotidien du portefeuille (poids constants) sur l'historique de risque.

    df_rendements : DataFrame (colonnes = tickers, NaN avant le début de l'historique d'une ligne).
    poids         : {ticker: poids en fraction de la valeur totale}, cash exclu (somme <= 1).
    Les poids disponibles chaque jour sont renormalisés sur le poids investi total, de sorte qu'un
    ETF récent n'impose pas de raccourcir l'historique de tout le portefeuille. Les jours où moins de
    `couverture_min` du poids investi est observable sont écartés.
    Retourne (pandas.Series des rendements, couverture moyenne en %).
    """
    import pandas as pd

    colonnes = [c for c in df_rendements.columns if poids.get(c, 0) > 0]
    if not colonnes:
        return pd.Series(dtype=float), 0.0
    w = np.array([poids[c] for c in colonnes], dtype=float)
    r = df_rendements[colonnes].to_numpy(dtype=float)
    dispo = np.isfinite(r)
    poids_dispo = (dispo * w).sum(axis=1)
    total = w.sum()
    garde = poids_dispo >= couverture_min * total
    r0 = np.where(dispo, r, 0.0)
    rendement = (r0 * w).sum(axis=1) / np.where(poids_dispo > 0, poids_dispo, 1.0) * total
    serie = pd.Series(rendement[garde], index=df_rendements.index[garde])
    couverture = float((poids_dispo[garde] / total).mean() * 100.0) if garde.any() else 0.0
    return serie, couverture


def _blocs(r0: np.ndarray, starts: np.ndarray, taille_bloc: int, jours: int) -> np.ndarray:
    """Assemble les trajectoires de chocs à partir des indices de départ des blocs (circulaire)."""
    t = len(r0)
    idx = (starts[:, :, None] + np.arange(taille_bloc)) % t
    return r0[idx.reshape(starts.shape[0], -1)[:, :jours]]


def _statistiques(chemins: np.ndarray, v0: float, seuil_drawdown: float) -> dict:
    final = chemins[:, -1]
    pire5 = np.sort(final)[: max(1, int(len(final) * 0.05))]
    pics = np.maximum.accumulate(np.concatenate([np.full((len(chemins), 1), v0), chemins], axis=1), axis=1)[:, 1:]
    dd = (chemins / pics - 1.0).min(axis=1) * 100.0
    return {
        "valeur_finale_moyenne": round(float(final.mean()), 2),
        "probabilites": {
            "perte_1an_pct": round(float((final < v0).mean() * 100), 1),
            "perte_sup_10_pct": round(float((final < 0.9 * v0).mean() * 100), 1),
            "perte_sup_20_pct": round(float((final < 0.8 * v0).mean() * 100), 1),
            "perte_moyenne_5_pires_pct": round(float((pire5.mean() / v0 - 1) * 100), 1),
        },
        "drawdown": {
            "median_pct": round(float(np.median(dd)), 1),
            "pires_5_pct": round(float(np.percentile(dd, 5)), 1),
            "seuil_pct": round(seuil_drawdown * 100, 1),
            "proba_sup_seuil_pct": round(float((dd <= -seuil_drawdown * 100).mean() * 100), 1),
        },
    }


def _tirer_chocs(r: np.ndarray, jours: int, n_simulations: int, taille_bloc: int, graine: int,
                 quantile_regime_agite: float) -> tuple[np.ndarray, np.ndarray]:
    """Chocs quotidiens sans dérive : (tirés de tout l'historique, tirés des seules périodes agitées)."""
    t = len(r)
    if t < max(3 * taille_bloc, 60):
        raise ValueError(f"historique trop court ({t} jours) pour un rééchantillonnage par blocs de {taille_bloc} jours")
    r0 = r - r.mean()  # supprime la dérive passée : le rendement est une hypothèse, pas un acquis
    n_blocs = math.ceil(jours / taille_bloc)
    rng = np.random.default_rng(graine)
    chocs_normal = _blocs(r0, rng.integers(0, t, (n_simulations, n_blocs)), taille_bloc, jours)

    # Régime agité : seuls les blocs dont la volatilité réalisée est dans le quartile supérieur
    glisse = (np.arange(t)[:, None] + np.arange(taille_bloc)) % t
    vol_blocs = r0[glisse].std(axis=1)
    eligibles = np.flatnonzero(vol_blocs >= np.quantile(vol_blocs, quantile_regime_agite))
    starts_agite = eligibles[rng.integers(0, len(eligibles), (n_simulations, n_blocs))]
    chocs_agite = _blocs(r0, starts_agite, taille_bloc, jours)
    # Le sous-ensemble de blocs agités a sa propre moyenne (bruit d'échantillonnage important) : on la retire
    # pour que ce scénario ait exactement la dérive imposée, et que seule la VOLATILITÉ change.
    return chocs_normal, chocs_agite - r0[glisse[eligibles]].mean()


def simuler(rendements: Iterable[float], valeur_initiale: float, scenarios: list[dict],
            jours: int = 252, n_simulations: int = 10_000, taille_bloc: int = 20, graine: int = 42,
            quantile_regime_agite: float = 0.75, seuil_drawdown: float = 0.15,
            part_investie: float = 1.0, rendement_liquidites: float = 0.0) -> dict:
    """Retourne un dictionnaire prêt à être écrit dans le JSON du dashboard.

    rendements : rendements quotidiens des PLACEMENTS seuls ; inutilisés si part_investie vaut 0.
    scenarios : [{"id", "nom", "rendement_annuel"}] avec rendement_annuel en fraction (0.05 = 5 %), imposé aux placements.
    part_investie : fraction de la valeur initiale hors liquidités ; le reste suit rendement_liquidites (fraction par an).
    Lève ValueError si l'historique est trop court ou les paramètres invalides.
    """
    r = np.asarray(list(rendements), dtype=float)
    r = r[np.isfinite(r)]
    if valeur_initiale is None or not math.isfinite(valeur_initiale) or valeur_initiale <= 0:
        raise ValueError("valeur initiale invalide")
    if not scenarios:
        raise ValueError("aucun scénario de rendement défini")
    if taille_bloc < 1 or jours < 1 or n_simulations < 100:
        raise ValueError("paramètres de simulation invalides")
    if not (math.isfinite(part_investie) and -1e-9 <= part_investie <= 1 + 1e-9):
        raise ValueError("part investie invalide")
    if not math.isfinite(rendement_liquidites) or rendement_liquidites <= -1:
        raise ValueError("rendement des liquidités invalide")
    part = min(max(float(part_investie), 0.0), 1.0)
    t = len(r)
    if part == 0:  # rien n'est investi : aucun tirage, une seule trajectoire, connue d'avance
        chocs_normal = chocs_agite = np.zeros((1, jours))
        volatilite = 0.0
    else:
        chocs_normal, chocs_agite = _tirer_chocs(r, jours, n_simulations, taille_bloc, graine, quantile_regime_agite)
        volatilite = part * float(r.std(ddof=1)) * math.sqrt(JOURS_PAR_AN) * 100
    liquidites = valeur_initiale * (1 - part) * (1.0 + rendement_liquidites) ** (np.arange(1, jours + 1) / JOURS_PAR_AN)

    central = next((s for s in scenarios if s.get("id") == "central"), scenarios[len(scenarios) // 2])
    plan = [(s, chocs_normal, "normal") for s in scenarios]
    plan.append(({"id": "agite", "nom": "Régime agité", "rendement_annuel": central["rendement_annuel"]},
                 chocs_agite, "agite"))

    resultats = []
    for s, chocs, regime in plan:
        a = float(s["rendement_annuel"])
        if not math.isfinite(a) or a <= -1:
            raise ValueError(f"rendement annuel invalide pour le scénario {s.get('id')}")
        derive = (1.0 + a) ** (1.0 / JOURS_PAR_AN) - 1.0
        chemins = valeur_initiale * part * np.cumprod(1.0 + chocs + derive, axis=1) + liquidites
        p10, p50, p90 = np.percentile(chemins, [10, 50, 90], axis=0)
        resultats.append({
            "id": s["id"], "nom": s["nom"], "regime": regime,
            "rendement_annuel_pct": round(a * 100, 2),  # imposé aux placements
            "rendement_total_pct": round((part * a + (1 - part) * rendement_liquidites) * 100, 2),
            "p10": np.round(p10, 0).tolist(), "p50": np.round(p50, 0).tolist(), "p90": np.round(p90, 0).tolist(),
            **_statistiques(chemins, valeur_initiale, seuil_drawdown),
        })

    ref = next(x for x in resultats if x["id"] == central["id"])
    return {
        "jours": list(range(1, jours + 1)),
        "p10": ref["p10"], "p50": ref["p50"], "p90": ref["p90"],  # compatibilité : scénario central
        "scenario_reference": ref["id"],
        "methode": "bootstrap par blocs sur rendements démoyennés + dérive imposée aux placements ; liquidités à part",
        "parametres": {
            "n_simulations": n_simulations, "horizon_jours": jours, "taille_bloc_jours": taille_bloc,
            "observations_historique": t, "graine": graine, "valeur_initiale": round(float(valeur_initiale), 2),
            "part_investie_pct": round(part * 100, 1), "rendement_liquidites_pct": round(rendement_liquidites * 100, 2),
            "volatilite_historique_ann_pct": round(volatilite, 2),  # portefeuille entier, liquidités comprises
            "quantile_regime_agite": quantile_regime_agite,
        },
        "scenarios": resultats,
    }


def chances_de_toucher(cours: Iterable[float | None], seuil: float, a_la_hausse: bool, horizons: Iterable[int], n_simulations: int = 10_000,
                       taille_bloc: int = 20, graine: int = 42) -> dict[int, float] | None:
    """Part des trajectoires (en %) où un cours de clôture atteint `seuil` avant chaque horizon, en jours de bourse.

    Mêmes tirages par blocs que pour le portefeuille, sur les cours d'une seule ligne et sans tendance : ni hausse ni baisse
    n'est supposée. None si l'historique est trop court pour en dire quoi que ce soit."""
    serie = np.array([c for c in cours if c is not None and math.isfinite(c) and c > 0], dtype=float)
    if len(serie) < CHANCES_JOURS_MIN or not horizons or not seuil > 0:
        return None
    r = serie[1:] / serie[:-1] - 1.0
    jours = max(horizons)
    starts = np.random.default_rng(graine).integers(0, len(r), (n_simulations, math.ceil(jours / taille_bloc)))
    chemins = serie[-1] * np.cumprod(1.0 + _blocs(r - r.mean(), starts, taille_bloc, jours), axis=1)
    touche = np.logical_or.accumulate(chemins >= seuil if a_la_hausse else chemins <= seuil, axis=1).mean(axis=0) * 100
    return {h: round(float(touche[h - 1]), 1) for h in horizons}


def generer_monte_carlo(rendements, valeur_initiale: float, config_module, couverture_pct: float | None = None,
                        periode_historique: str | None = None, part_investie: float = 1.0) -> dict:
    """Façade pour le générateur : lit les paramètres dans config.py (avec valeurs par défaut)."""
    def g(nom: str, defaut: Any) -> Any:
        return getattr(config_module, nom, defaut)

    resultat = simuler(
        rendements, valeur_initiale,
        scenarios=g("MC_SCENARIOS", [
            {"id": "prudent", "nom": "Prudent", "rendement_annuel": 0.00},
            {"id": "central", "nom": "Central", "rendement_annuel": 0.05},
            {"id": "favorable", "nom": "Favorable", "rendement_annuel": 0.08},
        ]),
        jours=g("MC_HORIZON_JOURS", 252), n_simulations=g("MC_N_SIMULATIONS", 10_000),
        taille_bloc=g("MC_TAILLE_BLOC", 20), graine=g("MC_GRAINE", 42),
        quantile_regime_agite=g("MC_QUANTILE_REGIME_AGITE", 0.75), seuil_drawdown=g("MC_SEUIL_DRAWDOWN", 0.15),
        part_investie=part_investie, rendement_liquidites=g("RENDEMENT_LIQUIDITES_PCT", 0.0) / 100,
    )
    if couverture_pct is not None:
        resultat["parametres"]["couverture_poids_moyenne_pct"] = round(couverture_pct, 1)
    if periode_historique:
        resultat["parametres"]["periode_historique"] = periode_historique
    return resultat
