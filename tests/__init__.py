# -*- coding: utf-8 -*-
"""Tests hors réseau : les indices de marché sont simulés partout et les cours de 2022 absents, car toute génération de
rapport les demande. Les sources macro sont muettes. Le vrai journal
des transactions n'est jamais lu : un rapport généré par un test téléchargerait sinon les cours de ses titres. Les vraies cibles non
plus : elles ajouteraient des alertes."""
from dashboard import config

config.TRANSACTIONS_CSV = config.ROOT_DIR / "transactions_absentes_des_tests.csv"
config.CIBLES_FILE = config.ROOT_DIR / "cibles_absentes_des_tests.json"
config.THESES_FILE = config.ROOT_DIR / "theses_absentes_des_tests.json"
config.MACRO_CACHE_FILE = config.ROOT_DIR / "macro_absent_des_tests.json"
config.AVIS_DEPOT_DIR = config.ROOT_DIR / "absent_des_tests" / "avis_ia"
config.PREVISIONS_FILE = config.ROOT_DIR / "previsions_absentes_des_tests.json"

try:
    import pandas as pd

    from dashboard import macro, marches, risk_module
except ImportError:  # hors du venv : les tests concernés le signalent eux-mêmes
    pass
else:
    def _cours_simules(symbole: str) -> pd.Series:
        jours = pd.bdate_range(end="2026-12-24", periods=60)
        return pd.Series([100.0 + i for i in range(60)], index=jours)

    marches.cours_indice = _cours_simules

    def _aucun_cours(ticker, debut, fin):
        raise risk_module.CoursIntrouvable(f"{ticker} : aucun téléchargement pendant les tests")

    risk_module.cours_entre = _aucun_cours  # rejeu de 2022

    def _aucune_source(adresse):
        raise OSError(f"{adresse} : aucun téléchargement pendant les tests")

    macro.lire_adresse = macro.cours_yahoo = _aucune_source
