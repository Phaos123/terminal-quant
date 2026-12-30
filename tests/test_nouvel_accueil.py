# -*- coding: utf-8 -*-
"""Tests hors réseau de l'accueil : marchés, contributions des lignes, écart à l'indice, prévu et réalisé."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_rapport
from dashboard import comparaison as cp
from dashboard import config
from dashboard import data_loader as dl
from dashboard import marches
from dashboard import prevu_realise as pr
from tests.test_accueil import RapportsTest, ligne


class MarchesTest(unittest.TestCase):
    def test_variations(self):
        serie = pd.Series([100.0, 110.0, 120.0, 126.0], index=pd.to_datetime(["2026-11-20", "2026-11-24", "2026-12-23", "2026-12-24"]))
        self.assertEqual(marches.resumer(serie, False), {"valeur": 126.0, "date": "2026-12-24", "var_1j": 5.0, "var_1m": 14.55})
        points = marches.resumer(serie, True)  # taux, VIX : différence, pas un pourcentage de pourcentage
        self.assertEqual((points["var_1j"], points["var_1m"]), (6.0, 16.0))

    def test_historique_trop_court(self):
        r = marches.resumer(pd.Series([5.0], index=pd.to_datetime(["2026-12-24"])), False)
        self.assertEqual((r["valeur"], r["var_1j"], r["var_1m"]), (5.0, None, None))

    def test_indice_indisponible_sans_bloquer(self):
        normal = marches.cours_indice

        def cours(symbole):
            if symbole == "^VIX":
                raise ConnectionError("panne")
            return pd.Series(dtype=float) if symbole == "GC=F" else normal(symbole)

        with mock.patch.object(marches, "cours_indice", cours), mock.patch.object(marches.log, "warning") as alerte:
            indices = marches.releve()["indices"]
        self.assertEqual([i["symbole"] for i in indices], [i["symbole"] for i in config.INDICES_MARCHE])
        self.assertEqual({i["symbole"] for i in indices if i["valeur"] is None}, {"^VIX", "GC=F"})
        self.assertEqual(alerte.call_count, 2)

    def test_retardataire_abandonne(self):
        import threading
        fin = threading.Event()
        self.addCleanup(fin.set)
        normal = marches.cours_indice

        def cours(symbole):
            if symbole == "^FCHI":
                fin.wait(5)
            return normal(symbole)

        with mock.patch.object(marches, "cours_indice", cours), mock.patch.object(marches, "DELAI_MAX_S", 0.2), \
                mock.patch.object(marches.log, "warning"):
            indices = marches.releve()["indices"]
        self.assertIsNone(indices[0]["valeur"])
        self.assertIsNotNone(indices[1]["valeur"])


class ContributionsTest(unittest.TestCase):
    def test_effet_des_cours_seulement(self):
        avant = {"A": [10, 1000.0], "ACHAT": [10, 1000.0], "VENTE": [10, 1000.0], "VENDUE": [5, 500.0]}
        apres = {"A": [10, 1100.0], "ACHAT": [15, 1650.0], "VENTE": [4, 360.0], "NOUVELLE": [1, 50.0]}
        effets = cp.effets_cours(avant, apres)
        self.assertEqual({t: round(e, 6) for t, e in effets.items()}, {"A": 100.0, "ACHAT": 100.0, "VENTE": -40.0})

    def test_division_d_actions(self):
        self.assertEqual(cp.effets_cours({"A": [2, 200.0]}, {"A": [10, 210.0]}), {"A": 10.0})
        self.assertEqual(cp.effets_cours({"A": [10, 200.0]}, {"A": [1, 190.0]}), {"A": -10.0})
        self.assertEqual(cp.effets_cours({"A": [2, 200.0]}, {"A": [4, 400.0]}), {"A": 0.0})  # achat : le cours n'a pas bougé

    def test_cours_manquant(self):
        self.assertIsNone(cp.effets_cours({"A": [10, None]}, {"A": [10, 100.0]}))
        self.assertEqual(cp.effets_cours({"A": [0, None]}, {"A": [10, 100.0]}), {})

    def test_total_egal_a_la_variation(self):
        """Versement de 300 €, achat de 2 titres : l'effet des cours et le reste retombent sur la variation."""
        avant = [ligne("A.PA", 1000.0), ligne("CASH", 100.0, type="Liquidités", quantite=100)]
        apres = [ligne("A.PA", 1320.0, quantite=12), ligne("CASH", 180.0, type="Liquidités", quantite=180)]
        c = cp.contributions(avant, apres, 400.0)
        self.assertEqual((c["lignes"], c["cours"], c["mouvements"]),
                         ([{"ticker": "A.PA", "nom": "Nom A.PA", "effet": 100.0}], 100.0, 300.0))
        self.assertIsNone(cp.contributions(avant, apres, None))


class RapportReferenceTest(unittest.TestCase):
    """Référence : le mercredi précédent (le 23/12/2026 en est un), jamais la dernière actualisation."""
    HISTORIQUE = [{"fichier": m, "moment": m, "valeur_totale": 1.0, "exclu": False} for m in (
        "2026-12-14T18:30:00", "2026-12-16T18:30:00", "2026-12-23T09:00:00", "2026-12-23T18:30:00", "2026-12-24T18:30:00", "2026-12-25T18:30:00")]

    def _reference(self, moment, historique=None):
        r = cp.rapport_reference(moment, historique or self.HISTORIQUE)
        return r and r["moment"]

    def test_dernier_rapport_du_mercredi(self):
        for jour in ("2026-12-24", "2026-12-25", "2026-12-29"):
            self.assertEqual(self._reference(f"{jour}T20:00:00"), "2026-12-23T18:30:00")

    def test_le_mercredi_celui_de_la_semaine_d_avant(self):
        self.assertEqual(self._reference("2026-12-23T18:30:00"), "2026-12-16T18:30:00")
        self.assertEqual(self._reference("2026-12-30T18:30:00"), "2026-12-23T18:30:00")

    def test_mercredi_absent_ou_exclu(self):
        sans = [{**r, "exclu": r["moment"][:10] == "2026-12-23"} for r in self.HISTORIQUE]
        self.assertEqual(self._reference("2026-12-25T18:30:00", sans), "2026-12-16T18:30:00")
        self.assertIsNone(self._reference("2026-12-25T18:30:00", self.HISTORIQUE[4:]))  # rien avant mercredi : pas de comparaison
        self.assertIsNone(cp.rapport_reference(None, self.HISTORIQUE))

    def test_fichiers_a_garder(self):
        self.assertEqual(cp.fichiers_a_garder("2026-12-25T18:30:00", self.HISTORIQUE), {"2026-12-23T18:30:00"})
        self.assertEqual(cp.fichiers_a_garder("2026-12-23T18:30:00", self.HISTORIQUE), {"2026-12-16T18:30:00", "2026-12-23T18:30:00"})

    def test_rotation(self):
        with tempfile.TemporaryDirectory() as d:
            for jour in range(10, 16):
                for nom in (f"data_dashboard_2026-12-{jour}_183000.json", f"rapport_2026-12-{jour}_183000.md"):
                    (Path(d) / nom).write_text("x")
            generateur_rapport.faire_tourner_rapports(Path(d), 2, {"data_dashboard_2026-12-11_183000.json"})
            self.assertEqual(sorted(f.name for f in Path(d).iterdir()), [
                f"{debut}_2026-12-{j}_183000.{fin}" for debut, fin in (("data_dashboard", "json"), ("rapport", "md")) for j in (11, 14, 15)])


class EcartIndiceTest(unittest.TestCase):
    def _data(self, dates, valeurs, indice):
        return {"positions": [ligne("A.PA", 500.0), ligne("CASH", 500.0)], "metriques_globales": {"valeur_totale": 1000.0},
                "courbe_nav": {"dates": dates, "valeurs": valeurs, "benchmark": {"nom": "I", "valeurs": indice}}}

    def test_un_mois_a_exposition_egale(self):
        e = dl.ecart_indice(self._data(["2026-11-20", "2026-11-24", "2026-12-24"], [90, 100, 103], [50, 100, 110]))
        self.assertEqual(e, {"depuis": "2026-11-24", "portefeuille_pct": 3.0, "indice_pct": 5.0, "ecart_points": -2.0})

    def test_janvier_et_historique_court(self):
        self.assertEqual(dl.ecart_indice(self._data(["2026-12-15", "2027-01-15"], [100, 101], [100, 100]))["depuis"], "2026-12-15")
        self.assertIsNone(dl.ecart_indice(self._data(["2026-12-15", "2026-12-24"], [100, 101], [100, 100])))
        self.assertIsNone(dl.ecart_indice({}))


def monte_carlo(depart, jours=60):
    """Fourchette simple : -0,1 / +0,01 / +0,1 % par jour."""
    def serie(pente):
        return [depart * (1 + pente * j / 100) for j in range(1, jours + 1)]
    return {"scenario_reference": "central", "parametres": {"valeur_initiale": depart},
            "scenarios": [{"id": "central", "p10": serie(-0.1), "p50": serie(0.01), "p90": serie(0.1)}]}


class PrevuRealiseTest(RapportsTest):
    def _rapport(self, jour, cours, quantite=10, cash=0.0, heure="18:00:00", date_cours=None):
        valeur = cours * quantite
        return self._ecrire(f"{jour}T{heure}", [
            ligne("A.PA", valeur, quantite=quantite, date_cours=date_cours or jour),
            ligne("CASH", cash, type="Liquidités", quantite=cash)], monte_carlo=monte_carlo(valeur + cash))

    def _comparer(self, data):
        return pr.prevu_realise(data, dl.charger_historique_rapports(self.racine), self.racine)["fourchette"]

    def test_versement_et_achat_ne_sont_pas_un_gain(self):
        self._rapport("2026-12-01", 100.0)                             # 1 000 €
        self._rapport("2026-12-08", 110.0, quantite=10, cash=1000.0)   # +10 %, puis versement de 1 000 €
        data, _ = self._rapport("2026-12-15", 110.0, quantite=19, cash=10.0)  # achat : cours inchangé
        f = self._comparer(data)
        self.assertEqual([(p["jour"], p["pct"]) for p in f["realise"]], [(0, 0.0), (5, 10.0), (10, 10.0)])
        self.assertEqual((f["jours_ecoules"], f["horizon_jours"], f["position"], f["trop_tot"]), (10, 21, "dessus", False))
        self.assertEqual(f["ecart_median_points"], 9.9)

    def test_fourchette_interpolee(self):
        self._rapport("2026-12-01", 100.0)
        f = self._comparer(self._rapport("2026-12-15", 100.0)[0])
        self.assertEqual(len(f["fourchette"]), 22)
        self.assertEqual(f["fourchette"][0], {"jour": 0, "p10": 0.0, "p50": 0.0, "p90": 0.0})
        self.assertEqual(f["fourchette"][6]["p90"], 0.6)  # entre deux jours gardés
        self.assertEqual(f["position"], "dans")

    def test_position_sous_la_fourchette_et_trop_tot(self):
        self._rapport("2026-12-21", 100.0)
        f = self._comparer(self._rapport("2026-12-23", 90.0)[0])
        self.assertEqual((f["position"], f["trop_tot"]), ("sous", True))

    def test_reference_d_un_mois_sinon_la_plus_ancienne(self):
        for jour in ("2026-10-01", "2026-11-10", "2026-12-10"):
            self._rapport(jour, 100.0)
        data, _ = self._rapport("2026-12-24", 100.0)
        self.assertEqual(self._comparer(data)["date_depart"], "2026-11-10")

    def test_suivi_garde_les_rapports_supprimes(self):
        _, nom = self._rapport("2026-12-01", 100.0)
        pr.mettre_a_jour_suivi(self.racine)
        (self.dossier / nom).unlink()
        data, _ = self._rapport("2026-12-15", 101.0)
        self.assertEqual(self._comparer(data)["realise_pct"], 1.0)
        self.assertIn(nom, json.loads((self.dossier / "suivi_previsions.json").read_text(encoding="utf-8")))

    def test_rapport_exclu_ignore(self):
        self._rapport("2026-12-01", 100.0)
        _, incomplet = self._rapport("2026-12-08", 10.0)
        data, _ = self._rapport("2026-12-15", 102.0)
        dl.exclure_rapport(incomplet, True)
        self.assertEqual([p["pct"] for p in self._comparer(data)["realise"]], [0.0, 2.0])

    def test_cours_plus_anciens_que_le_rapport_precedent(self):
        """Rapport généré la nuit avec les cours de l'avant-veille : le calendrier ne recule pas."""
        self._rapport("2026-12-17", 100.0)
        self._rapport("2026-12-23", 102.0)
        f = self._comparer(self._rapport("2026-12-24", 101.0, heure="01:25:00", date_cours="2026-12-22")[0])
        self.assertEqual([(p["jour"], p["pct"]) for p in f["realise"]], [(0, 0.0), (4, 1.0)])
        self.assertEqual(f["jours_ecoules"], 4)

    def test_sans_comparaison_possible(self):
        data, _ = self._rapport("2026-12-24", 100.0)
        self.assertIsNone(self._comparer(data))  # premier rapport
        ancien, _ = self._ecrire("2026-12-01T18:00:00", [ligne("A.PA", 1000.0)])  # sans Monte Carlo
        self.assertIsNone(self._comparer(data))
        self.assertIsNone(pr.resumer_rapport(ancien, "x")["fourchette"])


class PerformancesTest(RapportsTest):
    def _rapport(self, jour, cours, quantite=10, cash=0.0, **champs):
        return self._ecrire(f"{jour}T18:30:00", [ligne("A.PA", cours * quantite, quantite=quantite, date_cours=jour),
                                                ligne("CASH", cash, type="Liquidités", quantite=cash)], **champs)

    def _performances(self, data):
        return pr.performances(data, dl.charger_historique_rapports(self.racine), self.racine)

    def test_semaine_hors_versements(self):
        self._rapport("2026-12-10", 50.0)
        self._rapport("2026-12-18", 100.0)
        self._rapport("2026-12-22", 110.0, cash=1000.0)  # +10 %, puis versement de 1 000 €
        data, _ = self._rapport("2026-12-25", 99.0, quantite=20)  # -110 € sur 2 100 €
        p = self._performances(data)
        self.assertEqual(p["semaine"], {"pct": 4.24, "eur": -10.0, "depuis": "2026-12-18T18:30:00", "jours": 7, "estimee": False})
        self.assertIsNone(p["mois"])  # ni rapport d'il y a un mois, ni courbe

    def test_mois_realise_des_que_le_suivi_suffit(self):
        self._rapport("2026-11-26", 100.0)
        p = self._performances(self._rapport("2026-12-25", 105.0)[0])
        self.assertEqual((p["mois"]["pct"], p["mois"]["jours"], p["mois"]["estimee"], p["semaine"]), (5.0, 29, False, None))

    def test_mois_estime_sinon(self):
        courbe = {"dates": ["2026-11-20", "2026-11-25", "2026-12-25"], "valeurs": [900.0, 1000.0, 1020.0],
                  "benchmark": {"nom": "I", "valeurs": [100.0, 100.0, 101.0]}}
        p = self._performances(self._rapport("2026-12-25", 102.0, courbe_nav=courbe)[0])
        self.assertEqual(p["mois"], {"pct": 2.0, "eur": 20.0, "depuis": "2026-11-25", "jours": 30, "estimee": True})

    def test_rapport_exclu_et_ecart_hors_bornes(self):
        _, exclu = self._rapport("2026-12-18", 10.0)
        data, _ = self._rapport("2026-12-25", 100.0)
        dl.exclure_rapport(exclu, True)
        self.assertEqual(self._performances(data), {"semaine": None, "mois": None})
        self._rapport("2026-12-21", 90.0)  # 4 jours : pas une semaine
        self.assertIsNone(self._performances(data)["semaine"])


class ControleVarTest(unittest.TestCase):
    def _data(self, rendements):
        return {"courbe_nav": {"valeurs": list(1000 * np.cumprod([1.0, *(1 + r for r in rendements)]))}}

    def test_regime_stable_puis_agite(self):
        rng = np.random.default_rng(3)
        calme, agite = rng.normal(0, 0.01, 120), rng.normal(0, 0.01, 130)
        r = pr.controler_var(self._data([*calme, *agite]))
        self.assertEqual((r["jours"], r["fenetre"], r["attendus"], r["verdict"]), (130, 120, 6.5, "coherente"))
        self.assertEqual(pr.controler_var(self._data([*calme, *(agite * 4)]))["verdict"], "sous_estimee")
        r = pr.controler_var(self._data([*calme, *(agite * 0.1)]))
        self.assertEqual((r["depassements"], r["verdict"]), (0, "surestimee"))

    def test_historique_insuffisant(self):
        self.assertIsNone(pr.controler_var(self._data([0.001] * 150)))
        self.assertIsNone(pr.controler_var({}))
        self.assertIsNone(pr.controler_var({"courbe_nav": {"valeurs": [1000.0] * 200 + [None]}}))


if __name__ == "__main__":
    unittest.main()
