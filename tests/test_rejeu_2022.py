# -*- coding: utf-8 -*-
"""Tests hors réseau du rejeu de 2022 : calcul à la main, substituts, ligne exclue, cache à dates fixes, 100 % liquidités."""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import pandas as pd

import generateur_rapport as gen
from dashboard import config, rejeu_2022
from dashboard import risk_module as rm

JOURS = pd.bdate_range("2021-12-31", "2022-12-30")
SUBSTITUTS = {"ETF.PA": {"ticker": "SUB.DE", "nom": "Indice proche"}}


def cours(creux, fin, depart=50.0):
    """Départ, creux au 100e jour, puis niveau final gardé (en % du départ)."""
    return pd.Series([depart] * 100 + [depart * creux / 100] * 50 + [depart * fin / 100] * (len(JOURS) - 150), index=JOURS)


def ligne(ticker, valeur, **champs):
    return {"ticker": ticker, "nom": ticker, "type": "action", "quantite": 1, "valeur": valeur, **champs}


CASH = ligne("CASH", 4000.0, type="Liquidités")


@mock.patch.object(config, "SUBSTITUTS_2022", SUBSTITUTS)
class CalculTest(unittest.TestCase):
    def test_a_la_main(self):
        r = rejeu_2022.rejouer([ligne("A", 1000.0), ligne("A", 1000.0), ligne("ETF.PA", 4000.0), CASH], {"A": cours(50, 80), "SUB.DE": cours(75, 110)})
        # A : 2000 × -20 % = -400 ; ETF : 4000 × +10 % = +400 ; creux : 1000 + 3000 + 4000 = 8000 sur 10 000
        self.assertEqual({l["ticker"]: (l["statut"], l["variation_pct"], l["effet_eur"]) for l in r["lignes"]},
                         {"A": ("reel", -20.0, -400.0), "ETF.PA": ("substitut", 10.0, 400.0)})
        self.assertEqual((r["effet_eur"], r["effet_pct"]), (0.0, 0.0))
        self.assertEqual((r["baisse_max"]["pct"], r["baisse_max"]["eur"], r["baisse_max"]["creux"]), (-20.0, -2000.0, f"{JOURS[100]:%Y-%m-%d}"))
        self.assertEqual((r["part_substituts_pct"], r["part_substituts_placements_pct"], r["part_exclue_pct"]), (40.0, 66.7, 0.0))

    def test_les_vrais_cours_passent_avant_le_substitut(self):
        r = rejeu_2022.rejouer([ligne("ETF.PA", 1000.0)], {"ETF.PA": cours(90, 95), "SUB.DE": cours(50, 50)})
        self.assertEqual((r["lignes"][0]["statut"], r["effet_pct"]), ("reel", -5.0))

    def test_ligne_sans_cours_ni_substitut_exclue(self):
        r = rejeu_2022.rejouer([ligne("A", 1000.0), ligne("RECENT.PA", 5000.0), CASH], {"A": cours(50, 50)})
        recente = next(l for l in r["lignes"] if l["ticker"] == "RECENT.PA")
        self.assertEqual((recente["statut"], recente["variation_pct"], recente["effet_eur"]), ("absent", None, None))
        self.assertEqual((r["effet_eur"], r["effet_pct"], r["part_exclue_pct"]), (-500.0, -10.0, 50.0))  # -500 sur les 5000 rejoués

    def test_rien_a_rejouer(self):
        r = rejeu_2022.rejouer([ligne("RECENT.PA", 5000.0), CASH], {})
        self.assertEqual((r["effet_eur"], r["effet_pct"], r["baisse_max"]), (None, None, None))
        self.assertIsNone(rejeu_2022.rejouer([], {}))

    def test_portefeuille_tout_en_liquidites(self):
        r = rejeu_2022.rejouer([CASH], {})
        self.assertEqual((r["effet_eur"], r["effet_pct"], r["baisse_max"]["pct"], r["lignes"]), (0.0, 0.0, 0.0, []))
        self.assertIsNone(r["part_substituts_placements_pct"])

    def test_places_aux_calendriers_differents(self):
        decale = cours(50, 80).rename(index={JOURS[0]: pd.Timestamp("2021-12-30")}).drop(JOURS[120])
        r = rejeu_2022.rejouer([ligne("A", 1000.0), ligne("B", 1000.0)], {"A": cours(50, 80), "B": decale})
        self.assertEqual((r["effet_eur"], r["baisse_max"]["pct"]), (-400.0, -50.0))


class CoursTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        patch = mock.patch.object(config, "CACHE_DIR", self.cache)
        patch.start()
        self.addCleanup(patch.stop)

    def charger(self, tickers, series):
        def telecharger(ticker, debut, fin):
            self.dates = debut, fin
            if ticker not in series:
                raise rm.CoursIntrouvable(ticker)
            return series[ticker]
        with mock.patch.object(rm, "cours_entre", side_effect=telecharger) as appel:
            return rejeu_2022.cours_de_2022(tickers), [c.args[0] for c in appel.call_args_list]

    def test_dates_fixes_et_cache_separe(self):
        avant = pd.Series([49.0], index=[pd.Timestamp("2021-12-28")])
        lus, demandes = self.charger(["A", "RECENT"], {"A": pd.concat([avant, cours(50, 80)])})
        self.assertEqual((list(lus), sorted(demandes)), (["A"], ["A", "RECENT"]))
        self.assertEqual(self.dates, (date(2021, 12, 24), date(2022, 12, 30)))
        self.assertEqual(lus["A"].index[0], pd.Timestamp("2021-12-31"))  # un seul cours de départ
        self.assertEqual([f.name for f in self.cache.iterdir()], ["cours_2022.json"])
        relus, demandes = self.charger(["A", "RECENT"], {})  # A n'est plus téléchargé
        self.assertEqual(demandes, ["RECENT"])
        pd.testing.assert_series_equal(relus["A"], lus["A"], check_freq=False)

    def test_annee_incomplete_refusee(self):
        complet = cours(50, 80)
        for nom, serie in {"cotée en février": complet[30:], "arrêtée en novembre": complet[:-30], "trop de trous": complet[::2]}.items():
            with self.subTest(nom):
                self.assertEqual(self.charger(["X"], {"X": serie})[0], {})

    def test_cache_abime_ou_d_une_autre_periode(self):
        for contenu in ("{abîmé", "[]", json.dumps({"debut": "2020-01-01", "fin": "2020-12-31", "series": {}})):
            with self.subTest(contenu), mock.patch.object(rejeu_2022.log, "warning"):
                (self.cache / "cours_2022.json").write_text(contenu, encoding="utf-8")
                self.assertEqual(list(self.charger(["A"], {"A": cours(50, 80)})[0]), ["A"])

    def test_aucun_substitut_par_defaut(self):
        self.assertEqual(config.SUBSTITUTS_2022, {})


class GenerationToutEnLiquiditesTest(unittest.TestCase):
    def test_rapport_complet(self):
        """Monte Carlo, scénarios et rejeu d'un portefeuille sans aucun placement."""
        from dashboard import stress_tests

        def historique(ticker, periode, fx_close=None):
            jours = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=1300)
            return pd.Series([100 + (i % 7) for i in range(1300)], index=jours, dtype=float), pd.Series(dtype=float)

        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(tmp)
            (racine / "positions.csv").write_text("ticker,nom,type,quantite,prix_achat,secteur,zone_geo\nCASH,Euros,Liquidités,5000,1,Cash,Cash\n",
                                                  encoding="utf-8")
            with mock.patch.multiple(config, ROOT_DIR=racine, RAPPORTS_DIR=racine / "rapports", CACHE_DIR=racine / "cache",
                                     POSITIONS_CSV=racine / "positions.csv", STRATEGIE_FILE=racine / "strategie.md",
                                     NOTES_FILE=racine / "notes.json", VAR_HISTORY_FILE=racine / "rapports" / "historique_var.json",
                                     RENDEMENT_LIQUIDITES_PCT=2.0), \
                    mock.patch.object(rm, "historique_et_dividendes", historique), mock.patch.object(gen, "notifier_macos"):
                gen.generer()
            data = json.loads(next((racine / "rapports").glob("data_dashboard_*.json")).read_text(encoding="utf-8"))
            self.assertEqual(len(list((racine / "rapports").glob("rapport_*.md"))), 1)
        for s in data["monte_carlo"]["scenarios"]:
            self.assertEqual((s["p10"][-1], s["p90"][-1], s["rendement_total_pct"]), (5100.0, 5100.0, 2.0))
        self.assertEqual((data["rejeu_2022"]["effet_eur"], stress_tests.scenarios(data)["marche"]["effet_eur"]), (0.0, 0))


if __name__ == "__main__":
    unittest.main()
