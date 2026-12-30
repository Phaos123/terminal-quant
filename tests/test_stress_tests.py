# -*- coding: utf-8 -*-
"""Tests hors réseau des scénarios de choc, sur un portefeuille de 10 000 € dont chaque effet se calcule de tête."""
import json
import re
import subprocess
import sys
import unittest

from dashboard import config
from dashboard import stress_tests as st


def ligne(ticker, valeur, beta, secteur, zone="France", **champs):
    return {"ticker": ticker, "nom": ticker, "type": "action", "quantite": 1, "valeur": valeur, "beta": beta, "secteur": secteur, "zone_geo": zone, **champs}


CASH = ligne("CASH", 4000.0, 0.0, "Cash", "Cash", type="Liquidités")
POSITIONS = [ligne("BNQ", 2000.0, 1.5, "Banque"), ligne("ASS", 1000.0, 0.5, "Assurance"), ligne("SRV", 1000.0, 1.0, "Services_Financiers"),
             ligne("PET", 1500.0, -0.4, "Energie"), ligne("PET", 500.0, -0.4, "Energie", "Europe"), CASH]


def rapport(positions):
    return {"positions": positions, "metriques_globales": {"valeur_totale": sum(p["valeur"] or 0 for p in positions)}}


def effets(resultat):
    return {l["ticker"]: l["effet_eur"] for l in resultat["lignes"]}


class MarcheTest(unittest.TestCase):
    def test_calcul_a_la_main_et_beta_negatif(self):
        r = st.scenarios(rapport(POSITIONS))["marche"]
        # BNQ : 2000 × 1,5 × -20 % = -600 ; ASS : -100 ; SRV : -200 ; PET : 2000 × -0,4 × -20 % = +160
        self.assertEqual(effets(r), {"BNQ": -600.0, "SRV": -200.0, "ASS": -100.0, "PET": 160.0})
        self.assertEqual((r["effet_eur"], r["effet_pct"]), (-740.0, -7.4))
        self.assertEqual((r["gains_beta_negatif_eur"], r["effet_sans_gains_pct"]), (160.0, -9.0))
        self.assertEqual((r["part_couverte_pct"], r["non_couvertes"]), (100.0, []))
        self.assertEqual([l["choc_pct"] for l in r["lignes"]], [-30.0, -20.0, -10.0, 8.0])

    def test_beta_absent_n_est_pas_nul(self):
        r = st.scenarios(rapport([ligne("A", 1000.0, 1.0, "Luxe"), ligne("B", 3000.0, None, "Luxe")]))["marche"]
        self.assertEqual(effets(r), {"A": -200.0, "B": None})
        self.assertEqual((r["effet_eur"], r["non_couvertes"], r["part_couverte_pct"]), (-200.0, ["B"], 25.0))
        r = st.scenarios(rapport([ligne("B", 3000.0, None, "Luxe"), CASH]))["marche"]
        self.assertEqual((r["effet_eur"], r["effet_pct"], r["effet_sans_gains_pct"]), (None, None, None))

    def test_perte_limitee_a_la_valeur_de_la_ligne(self):
        self.assertEqual(effets(st.scenarios(rapport([ligne("A", 1000.0, 6.0, "Luxe")]))["marche"]), {"A": -1000.0})

    def test_portefeuille_tout_en_liquidites(self):
        s = st.scenarios(rapport([CASH]))
        for r in (s["marche"], *s["banque"]):
            self.assertEqual((r["effet_eur"], r["effet_pct"], r["lignes"], r["part_couverte_pct"]), (0, 0.0, [], None))

    def test_sans_valeur_totale(self):
        for data in ({}, {"positions": POSITIONS, "metriques_globales": {"valeur_totale": None}}, rapport([])):
            self.assertIsNone(st.scenarios(data))


class BanqueTest(unittest.TestCase):
    def test_options(self):
        banque = {tuple(r["secteurs"]): r["effet_eur"] for r in st.scenarios(rapport(POSITIONS))["banque"]}
        self.assertEqual(banque, {("Banque",): -600.0, ("Banque", "Assurance"): -900.0, ("Banque", "Services_Financiers"): -900.0,
                                  ("Banque", "Assurance", "Services_Financiers"): -1200.0})

    def test_les_autres_lignes_ne_bougent_pas(self):
        r = st.scenarios(rapport(POSITIONS))["banque"][0]
        self.assertEqual(effets(r), {"BNQ": -600.0, "ASS": 0.0, "SRV": 0.0, "PET": 0.0})
        self.assertEqual(r["effet_pct"], -6.0)

    def test_options_de_l_interface(self):
        html = config.INDEX_HTML.read_text(encoding="utf-8")
        for secteur in ["Banque", *config.CHOC_BANQUE_OPTIONS]:
            self.assertIn(secteur, config.SECTEURS_AUTORISES)
        self.assertEqual(re.findall(r'<label><input type="checkbox" value="(\w+)">', html), config.CHOC_BANQUE_OPTIONS)


@unittest.skipUnless(sys.platform == "darwin", "exécute le JavaScript de l'interface avec osascript, propre à macOS")
class ScenarioLibreTest(unittest.TestCase):
    """effetsDesChocs (js/scenarios.js), exécutée telle quelle."""

    def calculer(self, chocs, positions=POSITIONS):
        source = (config.DASHBOARD_DIR / "js" / "scenarios.js").read_text(encoding="utf-8")
        fonction = re.search(r"^function effetsDesChocs.*?^}", source, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(fonction)
        data = rapport(positions)
        arguments = ", ".join(json.dumps(x) for x in (
            st.lignes_exposees(data), [dict(zip(("type", "cible", "pct"), c)) for c in chocs], data["metriques_globales"]["valeur_totale"]))
        sortie = subprocess.run(["osascript", "-l", "JavaScript", "-e", f"{fonction.group(0)}\nJSON.stringify(effetsDesChocs({arguments}))"],
                                capture_output=True, text=True, check=True, timeout=30)
        return json.loads(sortie.stdout)

    def test_secteur_zone_et_ligne(self):
        self.assertEqual(self.calculer([("secteur", "Energie", -50)])["effet_eur"], -1000)
        self.assertEqual(self.calculer([("ligne", "ASS", 10)])["effet_eur"], 100)
        r = self.calculer([("zone", "France", -10)])  # toutes les lignes, hors liquidités
        self.assertEqual((r["effet_eur"], r["effet_pct"]), (-600, -6))

    def test_le_plus_precis_l_emporte(self):
        r = self.calculer([("zone", "France", -10), ("secteur", "Banque", -30), ("ligne", "ASS", 0)])
        self.assertEqual(effets(r), {"BNQ": -600, "PET": -200, "SRV": -100, "ASS": 0})
        self.assertEqual(r["effet_eur"], -900)

    def test_memes_resultats_que_python(self):
        python = st.scenarios(rapport(POSITIONS))["banque"][-1]
        js = self.calculer([("secteur", s, -30) for s in python["secteurs"]])
        self.assertEqual((js["effet_eur"], js["effet_pct"], effets(js)), (python["effet_eur"], python["effet_pct"], effets(python)))
        self.assertLessEqual(set(js) | {"choc_pct", "secteurs"}, set(python))

    def test_valeur_absente_et_liquidites(self):
        r = self.calculer([("secteur", "Luxe", -10)], [ligne("A", None, 1.0, "Luxe"), ligne("B", 1000.0, 1.0, "Luxe")])
        self.assertEqual((r["effet_eur"], r["non_couvertes"]), (-100, ["A"]))
        self.assertEqual(self.calculer([("zone", "France", -10)], [CASH])["effet_eur"], 0)


if __name__ == "__main__":
    unittest.main()
