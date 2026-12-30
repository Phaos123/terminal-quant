import unittest
from unittest import mock

import numpy as np

from dashboard import config
from dashboard import monte_carlo as mc

SCEN = [{"id": "prudent", "nom": "Prudent", "rendement_annuel": 0.0},
        {"id": "central", "nom": "Central", "rendement_annuel": 0.05},
        {"id": "favorable", "nom": "Favorable", "rendement_annuel": 0.08}]


def serie_agitee(n=1250, seed=3):
    """Périodes calmes et agitées alternées (volatilité qui se regroupe) + forte dérive passée."""
    rng = np.random.default_rng(seed)
    vol = np.where((np.arange(n) // 60) % 4 == 0, 0.018, 0.0065)
    return rng.standard_normal(n) * vol + 0.0009


class SimulerTest(unittest.TestCase):
    def setUp(self):
        self.r = serie_agitee()
        self.res = mc.simuler(self.r, 25000.0, SCEN, n_simulations=5000)
        self.par_id = {s["id"]: s for s in self.res["scenarios"]}

    def test_structure(self):
        self.assertEqual(set(self.par_id), {"prudent", "central", "favorable", "agite"})
        self.assertEqual(len(self.res["jours"]), 252)
        for s in self.res["scenarios"]:
            self.assertEqual(len(s["p50"]), 252)
            self.assertTrue(all(a <= b <= c for a, b, c in zip(s["p10"], s["p50"], s["p90"])))
        self.assertEqual(self.res["p50"], self.par_id["central"]["p50"])  # compatibilité ancien format

    def test_la_derive_passee_est_supprimee_et_celle_du_scenario_appliquee(self):
        for sid, a in (("prudent", 0.0), ("central", 0.05), ("favorable", 0.08)):
            moyenne = self.par_id[sid]["valeur_finale_moyenne"] / 25000.0 - 1
            self.assertAlmostEqual(moyenne, a, delta=0.012, msg=sid)  # malgré une dérive passée de +25 %/an

    def test_ordre_des_scenarios_et_probabilites(self):
        f = lambda sid, k: self.par_id[sid]["probabilites"][k]
        self.assertLess(self.par_id["prudent"]["p50"][-1], self.par_id["central"]["p50"][-1])
        self.assertLess(self.par_id["central"]["p50"][-1], self.par_id["favorable"]["p50"][-1])
        self.assertGreater(f("prudent", "perte_1an_pct"), f("central", "perte_1an_pct"))
        self.assertGreater(f("central", "perte_1an_pct"), f("favorable", "perte_1an_pct"))
        for s in self.res["scenarios"]:
            p = s["probabilites"]
            self.assertGreaterEqual(p["perte_1an_pct"], p["perte_sup_10_pct"])
            self.assertGreaterEqual(p["perte_sup_10_pct"], p["perte_sup_20_pct"])
            self.assertLess(p["perte_moyenne_5_pires_pct"], 0)

    def test_regime_agite_plus_disperse_et_plus_risque(self):
        c, a = self.par_id["central"], self.par_id["agite"]
        self.assertGreater(a["p90"][-1] - a["p10"][-1], 1.3 * (c["p90"][-1] - c["p10"][-1]))
        self.assertLess(a["drawdown"]["pires_5_pct"], c["drawdown"]["pires_5_pct"])
        self.assertGreater(a["probabilites"]["perte_sup_10_pct"], c["probabilites"]["perte_sup_10_pct"])
        self.assertEqual(a["rendement_annuel_pct"], c["rendement_annuel_pct"])
        # seule la volatilité change : même rendement espéré que le scénario central
        self.assertAlmostEqual(a["valeur_finale_moyenne"] / c["valeur_finale_moyenne"], 1.0, delta=0.02)

    def test_reproductible_et_graine(self):
        meme = mc.simuler(self.r, 25000.0, SCEN, n_simulations=5000)
        self.assertEqual(meme["scenarios"][1]["p10"], self.res["scenarios"][1]["p10"])
        autre = mc.simuler(self.r, 25000.0, SCEN, n_simulations=5000, graine=7)
        self.assertNotEqual(autre["scenarios"][1]["p10"], self.res["scenarios"][1]["p10"])

    def test_gaussien_proche_de_la_formule_exacte(self):
        rng = np.random.default_rng(0)
        r = rng.standard_normal(2000) * (0.11 / np.sqrt(252))
        res = mc.simuler(r, 100.0, [{"id": "central", "nom": "C", "rendement_annuel": 0.05}], n_simulations=20000, taille_bloc=5)
        sig = 0.11
        mu_log = np.log(1.05) - 0.5 * sig ** 2  # médiane log-normale
        attendu_p50 = 100 * np.exp(mu_log)
        self.assertAlmostEqual(res["scenarios"][0]["p50"][-1] / attendu_p50, 1.0, delta=0.01)

    def test_validation(self):
        with self.assertRaises(ValueError):
            mc.simuler(self.r[:30], 1000.0, SCEN)
        with self.assertRaises(ValueError):
            mc.simuler(self.r, 0.0, SCEN)
        with self.assertRaises(ValueError):
            mc.simuler(self.r, 1000.0, [])
        with self.assertRaises(ValueError):
            mc.simuler(self.r, 1000.0, [{"id": "x", "nom": "x", "rendement_annuel": -1.5}])

    def test_performance_10000_trajectoires(self):
        import time
        t0 = time.time()
        mc.simuler(self.r, 25000.0, SCEN, n_simulations=10000)
        self.assertLess(time.time() - t0, 10)


class LiquiditesTest(unittest.TestCase):
    """Le rendement imposé porte sur les placements ; les liquidités suivent leur taux, sans volatilité."""

    def simuler(self, part, taux=0.0, valeur=10_000.0):
        res = mc.simuler(serie_agitee(), valeur, SCEN, n_simulations=5000, part_investie=part, rendement_liquidites=taux)
        return res, {s["id"]: s for s in res["scenarios"]}

    def test_rendement_total_calcule_a_la_main(self):
        # 60 % à 5 % + 40 % à 2 % = 3,8 % ; liquidités à 0 % : 3 %
        res, s = self.simuler(0.6, 0.02)
        self.assertEqual([s[i]["rendement_total_pct"] for i in ("prudent", "central", "favorable", "agite")], [0.8, 3.8, 5.6, 3.8])
        self.assertEqual((res["parametres"]["part_investie_pct"], res["parametres"]["rendement_liquidites_pct"]), (60.0, 2.0))
        self.assertEqual(self.simuler(0.6)[1]["central"]["rendement_total_pct"], 3.0)
        # Le rendement annoncé est bien celui des trajectoires
        self.assertAlmostEqual(s["central"]["valeur_finale_moyenne"] / 10_000 - 1, 0.038, delta=0.008)

    def test_la_part_de_liquidites_modifie_le_resultat(self):
        largeur, perte = {}, {}
        for part in (1.0, 0.66, 0.3):
            s = self.simuler(part)[1]["central"]
            largeur[part], perte[part] = s["p90"][-1] - s["p10"][-1], s["drawdown"]["pires_5_pct"]
        self.assertGreater(largeur[1.0], largeur[0.66])
        self.assertLess(perte[1.0], perte[0.66])
        self.assertLess(perte[0.66], perte[0.3])
        # Aucune volatilité ajoutée : la dispersion est exactement celle de la part investie
        self.assertAlmostEqual(largeur[0.3] / largeur[1.0], 0.3, delta=0.001)

    def test_liquidites_deterministes(self):
        sans, avec = self.simuler(0.5)[1]["central"], self.simuler(0.5, 0.04)[1]["central"]
        for c in ("p10", "p50", "p90"):  # 5 000 € à 4 % : 200 € de plus partout, quelle que soit la trajectoire
            self.assertAlmostEqual(avec[c][-1] - sans[c][-1], 200, delta=1)

    def test_volatilite_du_portefeuille(self):
        vol = {p: self.simuler(p)[0]["parametres"]["volatilite_historique_ann_pct"] for p in (1.0, 0.5)}
        self.assertAlmostEqual(vol[0.5], vol[1.0] / 2, delta=0.01)

    def test_portefeuille_tout_en_liquidites(self):
        for taux, final in ((0.0, 10_000), (0.03, 10_300)):
            with self.subTest(taux=taux):
                res = mc.simuler([], 10_000.0, SCEN, part_investie=0.0, rendement_liquidites=taux)
                for s in res["scenarios"]:
                    self.assertEqual({s[c][-1] for c in ("p10", "p50", "p90")}, {final})
                    self.assertEqual(s["rendement_total_pct"], taux * 100)
                    self.assertEqual((s["probabilites"]["perte_1an_pct"], s["drawdown"]["pires_5_pct"]), (0.0, 0.0))
                self.assertEqual(res["parametres"]["volatilite_historique_ann_pct"], 0.0)

    def test_parametres_refuses(self):
        for champs in ({"part_investie": 1.2}, {"part_investie": -0.1}, {"part_investie": float("nan")}, {"rendement_liquidites": -1.0}):
            with self.subTest(**champs), self.assertRaises(ValueError):
                mc.simuler(serie_agitee(), 1000.0, SCEN, **champs)

    def test_taux_configurable(self):
        for brut, attendu in ((None, 0.0), (2.5, 2.5), (0, 0.0), ("2", 0.0), (150, 0.0), (True, 0.0)):
            with self.subTest(brut=brut), mock.patch.object(config.log, "warning"):
                self.assertEqual(config._rendement_liquidites({} if brut is None else {"rendement_liquidites_pct": brut}), attendu)
        faux = mock.Mock(spec=["RENDEMENT_LIQUIDITES_PCT"], RENDEMENT_LIQUIDITES_PCT=2.0)
        res = mc.generer_monte_carlo(serie_agitee(), 1000.0, faux, part_investie=0.5)
        self.assertEqual(res["scenarios"][1]["rendement_total_pct"], 3.5)


class SeriePortefeuilleTest(unittest.TestCase):
    def test_renormalisation_et_couverture(self):
        import pandas as pd
        idx = pd.date_range("2024-01-01", periods=10)
        df = pd.DataFrame({"A": [0.01] * 10, "B": [np.nan] * 5 + [0.03] * 5}, index=idx)
        serie, couv = mc.serie_portefeuille(df, {"A": 0.5, "B": 0.4}, couverture_min=0.5)
        self.assertEqual(len(serie), 10)
        self.assertAlmostEqual(serie.iloc[0], 0.01 * 0.9, places=9)               # A seul, renormalisé sur 0.9 investi
        self.assertAlmostEqual(serie.iloc[-1], (0.01 * 0.5 + 0.03 * 0.4), places=9)
        self.assertAlmostEqual(couv, (5 * (0.5 / 0.9) + 5 * 1.0) / 10 * 100, places=6)
        serie2, _ = mc.serie_portefeuille(df, {"A": 0.3, "B": 0.6}, couverture_min=0.5)
        self.assertEqual(len(serie2), 5)                                           # A seul = 33 % < 50 % -> jours écartés


if __name__ == "__main__":
    unittest.main()
