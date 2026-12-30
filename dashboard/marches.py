# -*- coding: utf-8 -*-
"""
Indices de marché de l'accueil (config.INDICES_MARCHE) : dernier cours Yahoo, variation sur 1 jour et sur 1 mois.

Lus à la génération du rapport et écrits dans son JSON : l'interface ne télécharge rien. Un indice indisponible reste
« — » et ne bloque jamais le rapport.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime

import pandas as pd

from dashboard import config
from dashboard import risk_module as rm

log = logging.getLogger("dashboard.marches")

DELAI_MAX_S = 30  # pour l'ensemble des indices : au-delà, le rapport se fait sans les retardataires


def cours_indice(symbole: str) -> pd.Series:
    """Clôtures des 3 derniers mois, dans la devise de cotation. Seul accès au réseau de ce module."""
    import yfinance as yf  # import différé, comme dans risk_module
    data = yf.Ticker(symbole).history(period="3mo", auto_adjust=False)
    if data.empty or "Close" not in data:
        raise ValueError("aucun cours")
    return rm.jours_ouvres(rm._normaliser_index(data["Close"].dropna()))


def _variation(depart: float | None, arrivee: float, en_points: bool) -> float | None:
    if depart is None or (not en_points and depart <= 0):
        return None
    return round(arrivee - depart if en_points else (arrivee / depart - 1) * 100, 2)


def resumer(serie: pd.Series, en_points: bool) -> dict:
    """Dernier cours, et variations depuis le cours précédent et depuis le dernier cours connu un mois plus tôt.
    En points pour un taux ou le VIX (déjà des pourcentages), en % sinon."""
    serie = serie.dropna()
    if serie.empty:
        raise ValueError("aucun cours")
    dernier, jour = float(serie.iloc[-1]), serie.index[-1]
    avant = serie[serie.index <= jour - pd.DateOffset(months=1)]
    return {"valeur": round(dernier, 4), "date": f"{jour:%Y-%m-%d}",
            "var_1j": _variation(float(serie.iloc[-2]) if len(serie) > 1 else None, dernier, en_points),
            "var_1m": _variation(float(avant.iloc[-1]) if len(avant) else None, dernier, en_points)}


def releve() -> dict:
    """Tous les indices, dans l'ordre de config.INDICES_MARCHE."""
    executeur = ThreadPoolExecutor(max_workers=len(config.INDICES_MARCHE))
    taches = [executeur.submit(cours_indice, i["symbole"]) for i in config.INDICES_MARCHE]
    wait(taches, timeout=DELAI_MAX_S)
    executeur.shutdown(wait=False, cancel_futures=True)
    indices = []
    for indice, tache in zip(config.INDICES_MARCHE, taches):
        resume: dict = {"valeur": None, "date": None, "var_1j": None, "var_1m": None}
        try:
            resume = resumer(tache.result(timeout=0), indice["en_points"])
        except Exception as exc:  # noqa: BLE001 - un indice manquant ne doit jamais bloquer le rapport
            log.warning("Indice %s indisponible : %s", indice["nom"], exc or type(exc).__name__)
        indices.append({**indice, **resume})
    return {"recupere_le": datetime.now().isoformat(timespec="seconds"), "indices": indices}
