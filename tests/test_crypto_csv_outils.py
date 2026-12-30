# -*- coding: utf-8 -*-
"""Tests hors réseau : positions_csv, squarify_lite, generateur_crypto, optimisations et correctifs."""
import json
import ssl
import sys
import tempfile
import time
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_crypto as gc
from dashboard import actualites as ac
from dashboard import config
from dashboard import dividendes as dv
from dashboard import positions_csv as pcsv
from dashboard import risk_module as rm
from dashboard.io_utils import json_propre
from dashboard.squarify_lite import squarify


class PositionsCsvTest(unittest.TestCase):
    def test_validation_normalise_virgule_et_rejette_negatif(self):
        lignes, erreurs = pcsv.valider_lignes([
            {"ticker": "GTT.PA", "nom": "Gaztransport", "quantite": "12,5", "prix_achat": "50,2"},
            {"ticker": "", "nom": "Bad", "quantite": "-3", "prix_achat": "abc"},
        ])
        self.assertEqual(lignes[0]["quantite"], "12.5")
        self.assertEqual(lignes[0]["prix_achat"], "50.2")
        self.assertEqual(len(erreurs), 3)

    def test_exemple_fourni_valide(self):
        lignes, erreurs = pcsv.valider_lignes(pcsv.lire_lignes(config.ROOT_DIR / "positions.exemple.csv"))
        self.assertEqual((len(lignes), erreurs), (5, []))
        self.assertLessEqual({l["secteur"] for l in lignes}, set(config.SECTEURS_AUTORISES))
        self.assertLessEqual({l["zone_geo"] for l in lignes}, set(config.ZONES_AUTORISEES))

    def test_sauvegarde_preserve_colonnes_inconnues_et_cree_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            csv_path = d / "positions.csv"
            bak_dir = d / "sauvegardes"
            csv_path.write_text(
                "ticker,nom,type,quantite,prix_achat,secteur,zone_geo,a_verifier,note_perso\n"
                "GTT.PA,Gaztransport,action,10,50,Energie,France,non,cœur\n",
                encoding="utf-8",
            )
            res = pcsv.sauvegarder_lignes([
                {"ticker": "GTT.PA", "nom": "Gaztransport", "type": "action", "quantite": "12",
                 "prix_achat": "50", "secteur": "Energie", "zone_geo": "France",
                 "a_verifier": "non", "note_perso": "cœur"},
            ], chemin=csv_path, dossier_sauvegardes=bak_dir)
            self.assertTrue(res["success"])
            lues = pcsv.lire_lignes(csv_path)
            self.assertEqual(lues[0]["note_perso"], "cœur")
            self.assertEqual(lues[0]["quantite"], "12")
            self.assertEqual(len(list(bak_dir.glob("positions_*.csv"))), 1)


class SquarifyTest(unittest.TestCase):
    def test_invariants_aire_et_ordre(self):
        tailles = [10, 50, 20, 0, -5, float("nan"), 20]
        rects = squarify(tailles, 0.0, 0.0, 100.0, 50.0)
        self.assertEqual(len(rects), len(tailles))
        self.assertEqual(rects[3]["dx"] * rects[3]["dy"], 0.0)
        self.assertEqual(rects[4]["dx"] * rects[4]["dy"], 0.0)
        self.assertEqual(rects[5]["dx"] * rects[5]["dy"], 0.0)
        aire_totale = sum(r["dx"] * r["dy"] for r in rects)
        self.assertAlmostEqual(aire_totale, 5000.0, places=4)
        self.assertEqual(squarify([], 0, 0, 100, 50), [])


class GenerateurCryptoTest(unittest.TestCase):
    def test_generation_sans_none_et_perf_coherente(self):
        idx = pd.bdate_range(end="2026-12-17", periods=60)
        s_btc = pd.Series(np.linspace(50000, 60000, 60), index=idx)
        s_eth = pd.Series(np.linspace(2000, 2200, 60), index=idx)

        def faux_hist(ticker, periode, fx_close=None, semaine_complete=False):
            if ticker == "BTC-EUR":
                return s_btc
            if ticker == "ETH-EUR":
                return s_eth
            raise rm.DonneesIntrouvables(f"{ticker} absent")

        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(tmp)
            (racine / "positions.csv").write_text(
                "ticker,nom,type,quantite,prix_achat,secteur,zone_geo\n"
                "BTC-EUR,Bitcoin,crypto,0.1,50000,Crypto,Monde\n"
                "ETH-EUR,Ethereum,crypto,1,,Crypto,Monde\n"
                "KO-EUR,Ko,crypto,1,100,Crypto,Monde\n",
                encoding="utf-8",
            )
            with mock.patch.multiple(config, POSITIONS_CSV=racine / "positions.csv",
                                     CRYPTO_RAPPORTS_DIR=racine / "crypto"), \
                 mock.patch.object(rm, "historique_prix", faux_hist):
                chemin = gc.generer()
            data = json.loads(chemin.read_text(encoding="utf-8"))
            # BTC : acheté 5000, vaut 6000 (+20 %) ; ETH sans prix d'achat ne doit pas fausser la perf
            self.assertAlmostEqual(data["metriques"]["performance_pct"], 20.0, places=2)
            self.assertAlmostEqual(data["metriques"]["plus_value"], 1000.0, places=2)
            md = next((racine / "crypto").glob("rapport_crypto_*.md")).read_text(encoding="utf-8")
            self.assertNotIn("| None |", md)
            self.assertIn("N/A", md)

    def test_colonnes_manquantes_leve_erreur(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "positions.csv"
            p.write_text("ticker,quantite\nBTC-EUR,1\n", encoding="utf-8")
            with mock.patch.object(config, "POSITIONS_CSV", p):
                with self.assertRaises(SystemExit):
                    gc.charger_lignes_crypto()


class CorrectifsEtOptimisationsTest(unittest.TestCase):
    def test_json_propre_sans_import_numpy_dans_io_utils(self):
        brut = {"a": np.float64("nan"), "b": [np.int64(7), float("inf")], "c": np.bool_(False)}
        self.assertEqual(json_propre(brut), {"a": None, "b": [7, None], "c": False})

    def test_decouper_periode(self):
        idx = pd.bdate_range(end="2026-12-20", periods=1000)
        s = pd.Series(np.arange(1000, dtype=float), index=idx)
        un_an = rm.decouper_periode(s, "1y")
        self.assertLess(len(un_an), len(s))
        self.assertGreaterEqual((un_an.index[-1] - un_an.index[0]).days, 360)
        self.assertLessEqual((un_an.index[-1] - un_an.index[0]).days, 365)

    def test_historique_et_dividendes_un_seul_appel_et_fx_usd(self):
        idx = pd.bdate_range(end="2026-12-20", periods=30)
        df_usd = pd.DataFrame({"Close": [100.0] * 30, "Dividends": [0.0] * 29 + [2.0]}, index=idx)
        fx = pd.Series([1.25] * 30, index=idx)
        fake_ticker = mock.Mock()
        fake_ticker.history.return_value = df_usd
        fake_ticker.fast_info = types.SimpleNamespace(currency="USD")
        fake_yf = types.SimpleNamespace(Ticker=lambda _t: fake_ticker)
        with mock.patch.dict(sys.modules, {"yfinance": fake_yf}):
            close, div = rm.historique_et_dividendes("AAPL", "1y", fx_close=fx)
        self.assertEqual(fake_ticker.history.call_count, 1)
        self.assertAlmostEqual(float(close.iloc[-1]), 80.0, places=6)   # 100 / 1.25
        self.assertAlmostEqual(float(div.iloc[-1]), 1.6, places=6)      # 2 / 1.25

    def test_dividendes_precharges_et_timeout(self):
        pos = [{"ticker": "A.PA", "nom": "A", "quantite": 10, "prix_achat": 10, "prix_actuel": 20, "valeur": 200}]
        res = dv.calculer_dividendes(
            pos, 200.0,
            fetch=lambda _t: (_ for _ in ()).throw(AssertionError("ne doit pas appeler fetch")),
            aujourdhui=date(2026, 12, 20),
            dividendes_precharges={"A.PA": [(date(2026, 6, 1), 1.5)]},
        )
        self.assertEqual(res["revenu_annuel_eur"], 15.0)

        def lent(_t):
            time.sleep(0.5)
            return []

        res_to = dv.calculer_dividendes(pos, 200.0, fetch=lent, aujourdhui=date(2026, 12, 20), delai_s=0.05)
        self.assertEqual(res_to["lignes"][0]["statut"], "indisponible")

    def test_actualites_ssl_et_non_cache_si_erreur_marketaux(self):
        self.assertIsInstance(ac._contexte_ssl(), ssl.SSLContext)
        with mock.patch.object(ac.config, "MARKETAUX_API_KEY", "cle"), \
             mock.patch.object(ac, "_fetch_marketaux_groupe", side_effect=RuntimeError("SSL")), \
             mock.patch.object(ac, "_charger_cache_fichier", return_value=None), \
             mock.patch.object(ac, "_sauvegarder_cache_fichier") as save_mock, \
             mock.patch.dict(ac.FOURNISSEURS, {"yfinance": (lambda t, n: [{"title": "T", "link": "https://x.fr/1"}],
                                                             ac.analyser_yfinance)}):
            r = ac.recuperer_actualites(["GTT.PA"], fournisseur="marketaux")
        self.assertEqual(r["source"], "yfinance")
        save_mock.assert_not_called()

    def test_actualites_base_symboles_sans_collision(self):
        item = {
            "title": "News GLE", "url": "https://x.fr/gle",
            "entities": [{"symbol": "GLE", "sentiment_score": 0.0}],
        }
        res = ac.analyser_marketaux(item, ["GLE.PA", "GLE.MI"])
        self.assertEqual(res["tickers"], [])  # racine ambiguë : ne pas deviner arbitrairement

    def test_cache_marche_aller_retour_et_expiration(self):
        idx = pd.bdate_range(end="2026-12-20", periods=10)
        close = pd.Series(np.linspace(10, 20, 10), index=idx)
        div = pd.Series([1.5], index=[idx[-1]])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "market_cache.json"
            rm.sauvegarder_cache_marche(p, "5y", {"GTT.PA": (close, div)}, aujourdhui="2026-12-20")
            ok = rm.charger_cache_marche(p, "5y", aujourdhui="2026-12-20")
            self.assertIn("GTT.PA", ok)
            self.assertAlmostEqual(float(ok["GTT.PA"][0].iloc[-1]), 20.0, places=5)
            self.assertAlmostEqual(float(ok["GTT.PA"][1].iloc[0]), 1.5, places=5)
            self.assertEqual(rm.charger_cache_marche(p, "5y", aujourdhui="2026-12-21"), {})
            self.assertEqual(rm.charger_cache_marche(p, "1y", aujourdhui="2026-12-20"), {})


if __name__ == "__main__":
    unittest.main()
