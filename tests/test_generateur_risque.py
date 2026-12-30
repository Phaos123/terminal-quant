# -*- coding: utf-8 -*-
"""Tests hors réseau : calculs de risque, générateur (sans téléchargement) et filtres des actualités."""
import json
import math
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_rapport as gen
from dashboard import actualites as ac
from dashboard import config
from dashboard import risk_module as rm


def _faux_yfinance(index, prix):
    ticker = mock.Mock()
    ticker.history.return_value = pd.DataFrame({"Close": prix}, index=index)
    ticker.fast_info = types.SimpleNamespace(currency="EUR")
    return types.SimpleNamespace(Ticker=lambda _t: ticker)


class RisqueTest(unittest.TestCase):
    def test_crypto_ramenee_aux_jours_ouvres(self):
        idx = pd.date_range("2026-01-01", periods=60, freq="D", tz="UTC")  # 7 j/7 comme une crypto
        with mock.patch.dict(sys.modules, {"yfinance": _faux_yfinance(idx, np.linspace(100, 160, 60))}):
            serie = rm.historique_prix("BTC-EUR", "1y")
        self.assertTrue((serie.index.day_of_week < 5).all())
        self.assertIsNone(serie.index.tz)
        self.assertEqual(len(serie), int((idx.day_of_week < 5).sum()))

    def test_performance_sans_prix_achat(self):
        self.assertIsNone(rm.performance_pct(0, 10))
        self.assertIsNone(rm.performance_pct(float("nan"), 10))
        self.assertAlmostEqual(rm.performance_pct(10, 12), 20.0)

    def test_sharpe(self):
        r = pd.Series(np.random.default_rng(1).normal(0.001, 0.01, 300))
        attendu = (r.mean() * 252 * 100 - 2) / (r.std() * math.sqrt(252) * 100)
        self.assertAlmostEqual(rm.ratio_sharpe(r, 0.02), round(attendu, 2))
        self.assertIsNone(rm.ratio_sharpe(pd.Series([0.0] * 30)))


class GenerateurTest(unittest.TestCase):
    def test_json_propre(self):
        brut = {"a": np.float64("nan"), "b": [np.int64(3), float("inf")], "c": np.bool_(True)}
        self.assertEqual(json.dumps(gen.json_propre(brut), allow_nan=False), '{"a": null, "b": [3, null], "c": true}')

    def test_applescript_echappe_les_guillemets(self):
        self.assertEqual(gen._applescript('Société "X"'), 'Société \\"X\\"')

    def test_cash_sans_indicateurs_inventes(self):
        ligne = types.SimpleNamespace(ticker="CASH", nom="Euros", type="cash", secteur="Cash", zone_geo="Cash",
                                      quantite=100.0, prix_achat=1.0)
        res, rend = gen.calculer_ligne(ligne, None, pd.Series(dtype=float))
        self.assertIsNone(rend)
        self.assertEqual(res["valeur"], 100.0)
        self.assertIsNone(res["sharpe"])

    def test_cours_sous_un_euro_jamais_affiche_zero(self):
        ligne = types.SimpleNamespace(ticker="A.PA", nom="A", type="action", secteur="Industrie", zone_geo="France", quantite=100000.0, prix_achat=0.005)
        serie = pd.Series(0.0042, index=pd.bdate_range("2026-01-01", periods=60))
        with mock.patch.object(gen.log, "warning"):
            res, _ = gen.calculer_ligne(ligne, serie, pd.Series(dtype=float))
        self.assertEqual((res["prix_actuel"], res["valeur"], res["performance_pct"]), (0.0042, 420.0, -16.0))


class ActualitesFiltresTest(unittest.TestCase):
    def test_aucune_interpretation(self):
        """Une attaque de pétroliers s'affichait « 🟢 Soutien potentiel » : seuls les faits de la source sont gardés."""
        item = {"title": "Tankers attacked, oil gains", "description": "Texte", "snippet": "Texte", "source": "x.fr",
                "url": "https://x.fr/1", "published_at": "2026-12-20T08:00:00Z",
                "entities": [{"symbol": "GTT.PA", "sentiment_score": 0.9}]}
        marketaux = ac.analyser_marketaux(item, ["GTT.PA"])
        self.assertEqual(set(marketaux), set(ac.CHAMPS_DEPECHE))
        self.assertEqual(marketaux["tickers"], ["GTT.PA"])
        with mock.patch.object(ac, "_sauvegarder_cache_fichier"):
            r = ac.recuperer_actualites(["GTT.PA"], fetch=lambda t, n: [{"title": "Oil gains", "link": "https://x.fr/2"}])
        self.assertEqual(set(r["items"][0]), set(ac.CHAMPS_DEPECHE))

    def test_ancien_cache_allege(self):
        ancien = {"date_jour": f"{date.today():%Y-%m-%d}", "tickers_demandes": ["GTT.PA"], "erreurs": [], "source": "marketaux",
                  "items": [{"titre": "T", "source": "S", "date": None, "url": "https://x.fr/1", "pastille": "🟢", "theme": "M",
                             "pourquoi": "P", "consequence": "Soutien potentiel", "tickers": ["GTT.PA"]},
                            "abîmé", {"titre": "Sans lien"}]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "NEWS_CACHE_FILE", Path(tmp) / "news.json"):
            config.NEWS_CACHE_FILE.write_text(json.dumps(ancien), encoding="utf-8")
            r = ac.recuperer_actualites(["GTT.PA"])
        self.assertEqual(r["items"], [{"titre": "T", "source": "S", "date": None, "url": "https://x.fr/1", "tickers": ["GTT.PA"]}])

    def test_ticker_dans_le_titre(self):
        self.assertTrue(ac._mentionne("COFA.PA", "COFACE (COFA) relève sa guidance"))
        self.assertFalse(ac._mentionne("COFA.PA", "Economics weekly"))

    def test_repli_yfinance_si_marketaux_vide(self):
        with mock.patch.object(ac.config, "MARKETAUX_API_KEY", "cle"), \
             mock.patch.object(ac, "_fetch_marketaux_groupe", return_value=[]), \
             mock.patch.object(ac, "_charger_cache_fichier", return_value=None), \
             mock.patch.object(ac, "_sauvegarder_cache_fichier"), \
             mock.patch.dict(ac.FOURNISSEURS, {"yfinance": (lambda t, n: [{"title": "Titre", "link": "https://x.fr/1"}],
                                                             ac.analyser_yfinance)}):
            r = ac.recuperer_actualites(["GTT.PA"], fournisseur="marketaux")
        self.assertEqual(r["source"], "yfinance")
        self.assertEqual(len(r["items"]), 1)


class GenerationCompleteTest(unittest.TestCase):
    """Génération de bout en bout, cours simulés, CW8.PA indisponible : repli sur EWLD.PA."""

    def test_repli_benchmark_et_json_valide(self):
        import tempfile
        from pathlib import Path
        from dashboard import config

        def faux_historique_et_div(ticker, periode, fx_close=None):
            if ticker == "CW8.PA":
                raise rm.DonneesIntrouvables("CW8.PA indisponible")
            n = 260 if periode == "1y" else 1300
            idx = pd.bdate_range(end="2026-11-20", periods=n)
            rng = np.random.default_rng(sum(map(ord, ticker)))
            return pd.Series(50 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=idx), pd.Series(dtype=float)

        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(tmp)
            (racine / "positions.csv").write_text(
                "ticker,nom,type,quantite,prix_achat,secteur,zone_geo\n"
                "EWLD.PA,World,etf,10,25,Multi_Sectoriel,Monde\n"
                "GTT.PA,Gaztransport,action,5,50,Energie,France\n"
                "GTT.PA,Gaztransport,action,5,60,Energie,France\n"
                "CASH,Euros,cash,100,1,Cash,Cash\n", encoding="utf-8")
            with mock.patch.multiple(config, ROOT_DIR=racine, RAPPORTS_DIR=racine / "rapports",
                                     CACHE_DIR=racine / "cache",
                                     POSITIONS_CSV=racine / "positions.csv",
                                     STRATEGIE_FILE=racine / "strategie.md", NOTES_FILE=racine / "notes_positions.json",
                                     VAR_HISTORY_FILE=racine / "rapports" / "historique_var.json"), \
                 mock.patch.object(rm, "historique_et_dividendes", faux_historique_et_div), \
                 mock.patch.object(gen, "notifier_macos"):
                gen.generer()
            fichier = next((racine / "rapports").glob("data_dashboard_*.json"))
            data = json.loads(fichier.read_text(encoding="utf-8"))
            self.assertEqual(data["methodologie"]["benchmark"], "EWLD.PA")
            self.assertEqual(data["courbe_nav"]["benchmark"]["nom"], "EWLD.PA")
            self.assertEqual(data["matrice_correlation"]["tickers"], ["EWLD.PA", "GTT.PA"])
            self.assertIn("valeur_achat", data["metriques_globales"])
            for bloc in (data, data["methodologie"]):  # sans transactions.csv, rien ne change
                self.assertNotIn("performance_reelle", bloc)
            self.assertIn("plus_value", data["metriques_globales"])
            self.assertNotIn("p50", data["monte_carlo"])  # doublon retiré (présent dans scenarios)
            self.assertTrue((racine / "cache" / "market_cache.json").exists())
            self.assertTrue((racine / "rapports" / "historique_rapports.json").exists())
            md = next((racine / "rapports").glob("rapport_*.md")).read_text(encoding="utf-8")
            self.assertIn("Benchmark utilisé : EWLD.PA", md)


if __name__ == "__main__":
    unittest.main()
