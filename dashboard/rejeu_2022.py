# -*- coding: utf-8 -*-
"""
Rejeu de 2022 : ce que les positions actuelles auraient fait du 31/12/2021 au 30/12/2022.

Conventions
-----------
* Poids actuels au départ, puis aucun rééquilibrage ni opération : l'effet d'une ligne est valeur actuelle x variation de 2022,
  et ces effets s'additionnent. Dividendes réinvestis (cours ajustés), liquidités constantes.
* Dates fixes : l'historique « 5y » glisse et ne contiendra bientôt plus 2022. Ces cours ont donc leur propre cache, permanent
  (un dividende versé depuis change le niveau des cours ajustés, pas leurs variations).
* Un ETF qui n'existait pas encore n'est remplacé que par un substitut validé par l'utilisateur (config.SUBSTITUTS_2022). Sans
  substitut, la ligne est exclue du calcul, signalée, et les pourcentages portent sur le reste.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

from dashboard import config
from dashboard import data_loader as dl
from dashboard import risk_module as rm
from dashboard.io_utils import ecrire_atomique

log = logging.getLogger("dashboard.rejeu_2022")

DEBUT, FIN = date(2021, 12, 31), date(2022, 12, 30)
MARGE_JOURS = 7       # place fermée le 31/12 ou le 30/12 : dernier cours connu, au plus vieux d'une semaine
JOURS_MIN = 230       # sur environ 257 jours de bourse : moins, l'année est trop incomplète pour être rejouée
TELECHARGEMENTS_PARALLELES = 6
NOM_CACHE = "cours_2022.json"


# --- Cours ----------------------------------------------------------------------
def _lire_cache() -> dict[str, pd.Series]:
    try:
        brut = json.loads((config.CACHE_DIR / NOM_CACHE).read_text(encoding="utf-8"))
        if (brut["debut"], brut["fin"]) != (DEBUT.isoformat(), FIN.isoformat()):
            return {}
        return {t: pd.Series(s["cours"], index=pd.to_datetime(s["dates"]), dtype=float) for t, s in brut["series"].items()}
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001 - cache abîmé : les cours sont téléchargés de nouveau
        log.warning("Cache des cours de 2022 ignoré : %s", exc)
        return {}


def _ecrire_cache(series: dict[str, pd.Series]) -> None:
    contenu = {"debut": DEBUT.isoformat(), "fin": FIN.isoformat(), "series": {
        t: {"dates": [f"{d:%Y-%m-%d}" for d in s.index], "cours": [round(float(v), 6) for v in s]} for t, s in sorted(series.items())}}
    try:
        ecrire_atomique(config.CACHE_DIR / NOM_CACHE, json.dumps(contenu, separators=(",", ":")))
    except OSError as exc:
        log.warning("Cours de 2022 non conservés : %s", exc)


def _annee_complete(serie: pd.Series) -> bool:
    debut, fin, marge = pd.Timestamp(DEBUT), pd.Timestamp(FIN), pd.Timedelta(days=MARGE_JOURS)
    return len(serie) >= JOURS_MIN and serie.iloc[0] > 0 and debut - marge <= serie.index[0] <= debut and serie.index[-1] >= fin - marge


def cours_de_2022(tickers: list[str]) -> dict[str, pd.Series]:
    """Cours de l'année, du cache ou téléchargés. Un ticker sans année complète est absent du résultat ; il sera redemandé au
    prochain rapport, car une panne de réseau ne se distingue pas d'un titre qui n'existait pas."""
    cache = _lire_cache()
    manquants = [t for t in dict.fromkeys(tickers) if t not in cache]

    def un(ticker: str) -> pd.Series | None:
        try:
            serie = rm.cours_entre(ticker, DEBUT - timedelta(days=MARGE_JOURS), FIN)
        except rm.DonneesIntrouvables as exc:
            log.info("Pas de cours en 2022 : %s", exc)
            return None
        # Départ : dernier cours connu au 31/12/2021
        serie = pd.concat([serie[serie.index <= pd.Timestamp(DEBUT)].tail(1), serie[serie.index > pd.Timestamp(DEBUT)]])
        return serie if _annee_complete(serie) else None

    if manquants:
        with ThreadPoolExecutor(max_workers=TELECHARGEMENTS_PARALLELES) as pool:
            nouveaux = {t: s for t, s in zip(manquants, pool.map(un, manquants)) if s is not None}
        if nouveaux:
            cache.update(nouveaux)
            _ecrire_cache(cache)
    return {t: cache[t] for t in tickers if t in cache}


# --- Calcul -----------------------------------------------------------------------
def _baisse_max(serie: pd.Series) -> dict:
    """Plus forte chute depuis un plus haut, départ compris."""
    chute = serie / serie.cummax() - 1
    creux = chute.idxmin()
    pic = serie[:creux].idxmax()
    return {"pct": round(float(chute[creux]) * 100, 2), "eur": round(float(serie[creux] - serie[pic]), 2),
            "pic": f"{pic:%Y-%m-%d}", "creux": f"{creux:%Y-%m-%d}"}


def rejouer(positions: list[dict], cours: dict[str, pd.Series]) -> dict | None:
    """None sans valeur. `effet_*` et `baisse_max` valent None si aucun placement n'a de cours en 2022."""
    detenues = [p for p in dl.agreger_positions(positions) if (dl._num(p.get("valeur")) or 0.0) > 0]
    total = sum(p["valeur"] for p in detenues)
    if total <= 0:
        return None
    placements = [p for p in detenues if not dl._est_cash(p)]
    liquidites = total - sum(p["valeur"] for p in placements)
    lignes: list[dict] = []
    valeurs: dict[str, pd.Series] = {}
    for p in placements:
        substitut = config.SUBSTITUTS_2022.get(p["ticker"]) if p["ticker"] not in cours else None
        serie = cours.get(substitut["ticker"] if substitut else p["ticker"])
        ligne = {"ticker": p["ticker"], "nom": p.get("nom") or p["ticker"], "valeur": round(p["valeur"], 2)}
        if serie is None:
            lignes.append({**ligne, "statut": "absent", "substitut": None, "variation_pct": None, "baisse_max_pct": None, "effet_eur": None})
            continue
        valeurs[p["ticker"]] = serie / float(serie.iloc[0]) * p["valeur"]
        effet = float(valeurs[p["ticker"]].iloc[-1]) - p["valeur"]
        lignes.append({**ligne, "statut": "substitut" if substitut else "reel", "substitut": substitut,
                       "variation_pct": round(effet / p["valeur"] * 100, 2), "baisse_max_pct": _baisse_max(valeurs[p["ticker"]])["pct"],
                       "effet_eur": round(effet, 2)})

    def part(statut: str, base: float) -> float | None:
        return round(sum(l["valeur"] for l in lignes if l["statut"] == statut) / base * 100, 1) if base > 0 else None

    investi = total - liquidites
    resultat = {"debut": DEBUT.isoformat(), "fin": FIN.isoformat(), "lignes": sorted(lignes, key=lambda l: (l["effet_eur"] is None, l["effet_eur"] or 0.0)),
                "part_substituts_pct": part("substitut", total), "part_substituts_placements_pct": part("substitut", investi),
                "part_exclue_pct": part("absent", total), "effet_eur": None, "effet_pct": None, "baisse_max": None}
    if placements and not valeurs:
        return resultat
    if valeurs:  # jours réunis de toutes les places ; un jour férié reprend le dernier cours
        tableau = pd.DataFrame(valeurs).sort_index().ffill()
        avant = tableau.index <= pd.Timestamp(DEBUT)
        portefeuille = pd.concat([tableau[avant].tail(1), tableau[~avant]]).sum(axis=1) + liquidites
    else:  # tout en liquidités
        portefeuille = pd.Series([liquidites] * 2, index=pd.to_datetime([DEBUT, FIN]))
    depart = float(portefeuille.iloc[0])
    effet_total = float(portefeuille.iloc[-1]) - depart
    return {**resultat, "effet_eur": round(effet_total, 2), "effet_pct": round(effet_total / depart * 100, 2), "baisse_max": _baisse_max(portefeuille)}


def analyser(positions: list[dict]) -> dict | None:
    """Section `rejeu_2022` du rapport."""
    tickers = [p["ticker"] for p in dl.agreger_positions(positions) if not dl._est_cash(p) and (dl._num(p.get("valeur")) or 0.0) > 0]
    cours = cours_de_2022([*tickers, *(config.SUBSTITUTS_2022[t]["ticker"] for t in tickers if t in config.SUBSTITUTS_2022)])
    return rejouer(positions, cours)
