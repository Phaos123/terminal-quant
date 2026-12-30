# -*- coding: utf-8 -*-
"""Tests hors réseau de l'accueil : alertes (chaque type, aucune, ancien format), comparaison au rapport du mercredi précédent,
rapports exclus de l'historique."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_rapport as gen
from dashboard import alertes as al
from dashboard import comparaison as cp
from dashboard import config
from dashboard import data_loader as dl
from dashboard import risk_module as rm

FIXTURE_ANCIENNE = Path(__file__).parent / "fixtures" / "donnees_test.json"
CORE = {"CORE_TICKERS": frozenset({"C.PA"}), "CORE_CIBLE_MIN": 45.0, "CORE_CIBLE_MAX": 55.0}


def ligne(ticker, valeur=500.0, **champs):
    return {"ticker": ticker, "nom": f"Nom {ticker}", "type": "action", "quantite": 10, "prix_achat": 50.0, "valeur": valeur,
            "performance_pct": 0.0, "volatilite_pct": 20.0, "surchauffe": 0.0, **champs}


def rapport(positions, moment="2026-12-24T18:00:00", **champs):
    return {"date": moment[:10], "genere_le": moment, "positions": positions,
            "metriques_globales": {"valeur_totale": sum(p["valeur"] for p in positions), "var_95_portefeuille": 1.0}, **champs}


@mock.patch.multiple(config, **CORE)
class AlertesTest(unittest.TestCase):
    """Le portefeuille de base est à 50 % de Core et ne franchit aucun seuil."""

    def _alertes(self, a=None, core=None, corr=0.1):
        positions = [ligne("C.PA", **(core or {})), ligne("A.PA", **(a or {}))]
        return al.calculer_alertes(positions, sum(p["valeur"] for p in positions),
                                   {"tickers": ["C.PA", "A.PA"], "valeurs": [[1, corr], [corr, 1]]})

    def _verifier(self, alertes, type_alerte, gravite, ticker, valeur, seuil, *extraits):
        self.assertEqual(len(alertes), 1)
        a = alertes[0]
        self.assertEqual((a["type"], a["gravite"], a["ticker"], a["valeur"], a["seuil"]),
                         (type_alerte, gravite, ticker, valeur, seuil))
        for extrait in extraits:
            self.assertIn(extrait, a["message"])

    def test_aucune(self):
        self.assertEqual(self._alertes(), [])

    def test_perte(self):
        self._verifier(self._alertes({"performance_pct": -16.94}), "perte", "moyenne", "A.PA", -16.94, -15, "Nom A.PA", "-16,9 %")
        self._verifier(self._alertes({"performance_pct": -31.0}), "perte", "haute", "A.PA", -31.0, -15)

    def test_volatilite(self):
        self._verifier(self._alertes({"volatilite_pct": 41.0}), "volatilite", "moyenne", "A.PA", 41.0, 40, "41,0 %")
        self._verifier(self._alertes({"volatilite_pct": 61.0}), "volatilite", "haute", "A.PA", 61.0, 40)

    def test_surchauffe(self):
        self._verifier(self._alertes({"surchauffe": 15.5}), "surchauffe", "moyenne", "A.PA", 15.5, 15, "MM50")
        self._verifier(self._alertes({"surchauffe": 30.5}), "surchauffe", "haute", "A.PA", 30.5, 15)

    def test_redondance(self):
        alertes = self._alertes(corr=0.66)
        self._verifier(alertes, "redondance", "moyenne", "C.PA", 0.66, 0.65, "Nom C.PA et Nom A.PA", "0,66")
        self.assertEqual(alertes[0]["ticker_lie"], "A.PA")
        self._verifier(self._alertes(corr=0.9), "redondance", "haute", "C.PA", 0.9, 0.65)
        self.assertEqual(self._alertes(corr=-0.9), [])  # corrélation négative : pas une redondance
        self.assertEqual(self._alertes(corr=None), [])

    def test_core_hors_cible(self):
        self._verifier(self._alertes(core={"valeur": 400.0}), "core", "moyenne", None, 44.4, 45.0, "0,6 pt sous", "45 à 55 %")
        self._verifier(self._alertes(core={"valeur": 1500.0}), "core", "haute", None, 75.0, 55.0, "20,0 pts au-dessus")

    def test_seuil_atteint_sans_etre_franchi(self):
        self.assertEqual(self._alertes({"performance_pct": -15, "volatilite_pct": 40, "surchauffe": 15}, corr=0.65), [])

    def test_indicateur_absent(self):
        self.assertEqual(self._alertes({"performance_pct": None, "volatilite_pct": float("nan"), "surchauffe": None}), [])
        self.assertEqual(al.calculer_alertes([ligne("C.PA")], None, None), [])  # part Core non calculable

    def test_lignes_non_detenues_et_liquidites_ignorees(self):
        extreme = {"performance_pct": -90, "volatilite_pct": 90, "surchauffe": 90}
        positions = [ligne("C.PA"), ligne("A.PA"), ligne("Z.PA", 0.0, **extreme), ligne("CASH", 0.01, **extreme)]
        self.assertEqual(al.calculer_alertes(positions, 1000.0, None), [])

    def test_lots_reunis(self):
        """Un lot à -20 % compensé par un autre : c'est la performance de la ligne entière qui compte."""
        lots = [ligne("A.PA", 80.0, quantite=1, prix_achat=100.0, performance_pct=-20.0),
                ligne("A.PA", 320.0, quantite=4, prix_achat=75.0, performance_pct=6.67)]
        self.assertAlmostEqual(dl.agreger_positions(lots)[0]["performance_pct"], 0.0, places=1)
        self.assertEqual(al.calculer_alertes([*lots, ligne("C.PA", 400.0)], 800.0, None), [])
        perdants = [{**l, "performance_pct": -20.0} for l in lots]
        self.assertEqual([a["ticker"] for a in al.calculer_alertes([*perdants, ligne("C.PA", 400.0)], 800.0, None)], ["A.PA"])

    def test_ordre_par_gravite(self):
        alertes = self._alertes({"performance_pct": -20, "volatilite_pct": 70, "surchauffe": 20}, {"valeur": 2000.0}, 0.9)
        self.assertEqual([(a["gravite"], a["type"]) for a in alertes],
                         [("haute", "core"), ("haute", "volatilite"), ("haute", "redondance"), ("moyenne", "perte"), ("moyenne", "surchauffe")])

    def test_liste_du_rapport_ou_calcul_pour_un_ancien(self):
        data = rapport([ligne("C.PA"), ligne("A.PA", performance_pct=-20.0)])
        self.assertEqual([a["type"] for a in al.alertes_du_rapport(data)], ["perte"])  # sans liste : calculée
        self.assertEqual(al.alertes_du_rapport({**data, "alertes": []}), [])  # liste vide : aucune alerte, pas un oubli
        ecrite = al.alertes_du_rapport(data)[0]
        self.assertEqual(al.alertes_du_rapport({**data, "alertes": [ecrite, "abîmée", {"type": "inconnu"}]}), [ecrite])
        self.assertIsNone(al.alertes_du_rapport(rapport([])))
        # un ancien rapport garde ses propres seuils
        self.assertEqual(al.alertes_du_rapport({**data, "methodologie": {"seuils_alerte": {"perte_pct": -25}}}), [])


class MemeListePartout(unittest.TestCase):
    """Le JSON, le Markdown et la notification viennent du même calcul."""

    def test_generation(self):
        def cours(ticker, periode, fx_close=None):
            r = np.random.default_rng(1).normal(0, 0.01, 300)
            return pd.Series(50 * np.exp(np.cumsum(r)), index=pd.bdate_range(end=date.today(), periods=300)), pd.Series(dtype=float)

        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(tmp)
            (racine / "positions.csv").write_text(
                "ticker,nom,type,quantite,prix_achat,secteur,zone_geo\nA.PA,Alpha,action,5,900,Luxe,France\n"
                "B.PA,Beta,action,5,1,Luxe,France\n", encoding="utf-8")
            with mock.patch.multiple(config, ROOT_DIR=racine, RAPPORTS_DIR=racine / "rapports", CACHE_DIR=racine / "cache",
                                     POSITIONS_CSV=racine / "positions.csv",
                                     STRATEGIE_FILE=racine / "strategie.md", NOTES_FILE=racine / "notes_positions.json",
                                     VAR_HISTORY_FILE=racine / "rapports" / "historique_var.json", **CORE), \
                 mock.patch.object(rm, "historique_et_dividendes", cours), mock.patch.object(gen, "notifier_macos") as notif, \
                 mock.patch.object(al, "calculer_alertes", wraps=al.calculer_alertes) as calcul:
                gen.generer()
            data = json.loads(next((racine / "rapports").glob("data_dashboard_*.json")).read_text(encoding="utf-8"))
            md = next((racine / "rapports").glob("rapport_*.md")).read_text(encoding="utf-8")
        calcul.assert_called_once()
        self.assertEqual([(a["type"], a["ticker"]) for a in data["alertes"]],
                         [("perte", "A.PA"), ("core", None), ("redondance", "A.PA")])
        for a in data["alertes"]:
            self.assertLessEqual({"type", "gravite", "ticker", "valeur", "seuil", "message"}, set(a))
            self.assertIn(f"  - [{a['gravite']}] {a['message']}", md)
        self.assertEqual(notif.call_args.args[2], [a["message"] for a in data["alertes"]])

    def test_texte_de_la_notification(self):
        def corps(alertes):
            with mock.patch.object(gen.sys, "platform", "darwin"), mock.patch.object(gen.subprocess, "run") as run:
                gen.notifier_macos(1000.0, 1.0, alertes)
            return run.call_args.args[0][2]
        self.assertIn("Aucun seuil d'alerte franchi", corps([]))
        self.assertIn("⚠️ A · B\"", corps(["A", "B"]))
        self.assertIn("A · B · et 2 autres", corps(["A", "B", "C", "D"]))


class RapportsTest(unittest.TestCase):
    """Base : un dossier de rapports temporaire."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.dossier = self.racine / "rapports"
        self.dossier.mkdir()
        p = mock.patch.multiple(config, ROOT_DIR=self.racine, RAPPORTS_DIR=self.dossier,
                                VAR_HISTORY_FILE=self.dossier / "historique_var.json",
                                RAPPORTS_EXCLUS_FILE=self.dossier / "rapports_exclus.json", **CORE)
        p.start()
        self.addCleanup(p.stop)

    def _ecrire(self, moment, positions, **champs):
        data = rapport(positions, moment, **champs)
        nom = f"data_dashboard_{moment[:10]}_{moment[11:].replace(':', '')}.json"
        (self.dossier / nom).write_text(json.dumps(data), encoding="utf-8")
        return data, nom

    def _comparer(self, data):
        return cp.comparer_au_precedent(data, dl.charger_historique_rapports(self.racine), self.racine)


class ComparaisonTest(RapportsTest):
    def test_lignes_valeur_et_alertes(self):
        self._ecrire("2026-12-20T18:00:00", [
            ligne("C.PA"), ligne("A.PA", 300.0), ligne("V.PA", 100.0, performance_pct=-40.0),
            ligne("CASH", 100.0, type="Liquidités", quantite=100, prix_achat=1)])
        data, _ = self._ecrire("2026-12-24T18:00:00", [
            ligne("C.PA", 550.0), ligne("A.PA", 350.0, quantite=12, prix_achat=48.0, performance_pct=-20.0), ligne("N.PA", 100.0),
            ligne("CASH", 100.0, type="Liquidités", quantite=100, prix_achat=1)])
        c = self._comparer(data)
        self.assertEqual((c["precedent"]["moment"], c["variation_eur"], c["variation_pct"]), ("2026-12-20T18:00:00", 100.0, 10.0))
        self.assertEqual({k: [l["ticker"] for l in v] for k, v in c["lignes"].items()},
                         {"ajoutees": ["N.PA"], "retirees": ["V.PA"], "modifiees": ["A.PA"]})
        modifiee = c["lignes"]["modifiees"][0]
        self.assertEqual([modifiee[k] for k in ("quantite_avant", "quantite_apres", "prix_achat_avant", "prix_achat_apres")],
                         [10, 12, 50.0, 48.0])
        self.assertEqual([(a["type"], a["ticker"]) for a in c["alertes"]["nouvelles"]], [("perte", "A.PA")])
        self.assertEqual([(a["type"], a["ticker"]) for a in c["alertes"]["resolues"]], [("perte", "V.PA")])

    def test_mercredi_et_non_derniere_actualisation(self):
        self._ecrire("2026-12-23T09:00:00", [ligne("C.PA", 100.0)])
        self._ecrire("2026-12-23T18:00:00", [ligne("C.PA", 200.0)])
        self._ecrire("2026-12-24T09:00:00", [ligne("C.PA", 300.0)])  # plus récent que mercredi : ignoré
        data, _ = self._ecrire("2026-12-24T18:00:00", [ligne("C.PA", 400.0)])
        self.assertEqual(self._comparer(data)["variation_eur"], 200.0)

    def test_premier_rapport(self):
        data, _ = self._ecrire("2026-12-24T18:00:00", [ligne("C.PA")])
        c = self._comparer(data)
        self.assertEqual([c[k] for k in ("precedent", "variation_eur", "lignes", "alertes")], [None] * 4)

    def test_fichier_precedent_supprime(self):
        """La valeur vient de l'index ; les lignes et les alertes restent inconnues, jamais « aucun changement »."""
        _, nom = self._ecrire("2026-12-20T18:00:00", [ligne("C.PA", 400.0)])
        data, _ = self._ecrire("2026-12-24T18:00:00", [ligne("C.PA", 500.0)])
        dl.charger_historique_rapports(self.racine)
        (self.dossier / nom).unlink()
        c = self._comparer(data)
        self.assertEqual((c["variation_eur"], c["lignes"], c["alertes"]), (100.0, None, None))

    def test_seuil_modifie_sans_fausse_nouveaute(self):
        positions = [ligne("C.PA"), ligne("A.PA", performance_pct=-12.0)]
        self._ecrire("2026-12-20T18:00:00", positions)
        data, _ = self._ecrire("2026-12-24T18:00:00", positions, methodologie={"seuils_alerte": {"perte_pct": -10}})
        self.assertEqual(len(al.alertes_du_rapport(data)), 1)
        self.assertEqual(self._comparer(data)["alertes"], {"nouvelles": [], "resolues": []})

    def test_indicateur_inconnu_avant_ou_apres(self):
        """Un indicateur absent d'un des deux rapports ne permet pas de dire qu'une alerte est nouvelle ou résolue."""
        connu, inconnu = [ligne("C.PA"), ligne("A.PA", surchauffe=20.0)], [ligne("C.PA"), ligne("A.PA", surchauffe=None)]
        for avant, apres in ((inconnu, connu), (connu, inconnu)):
            self._ecrire("2026-12-20T18:00:00", avant)
            data, _ = self._ecrire("2026-12-24T18:00:00", apres)
            self.assertEqual(self._comparer(data)["alertes"], {"nouvelles": [], "resolues": []})

    def test_paire_dans_un_autre_ordre(self):
        positions = [ligne("C.PA"), ligne("A.PA")]
        valeurs = [[1, 0.8], [0.8, 1]]
        self._ecrire("2026-12-20T18:00:00", positions, matrice_correlation={"tickers": ["C.PA", "A.PA"], "valeurs": valeurs})
        data, _ = self._ecrire("2026-12-24T18:00:00", positions, matrice_correlation={"tickers": ["A.PA", "C.PA"], "valeurs": valeurs})
        self.assertEqual(self._comparer(data)["alertes"], {"nouvelles": [], "resolues": []})


class ExclusionTest(RapportsTest):
    def setUp(self):
        super().setUp()
        self._ecrire("2026-12-15T18:00:00", [ligne("C.PA", 400.0)])
        _, self.incomplet = self._ecrire("2026-12-20T18:00:00", [ligne("C.PA", 10.0)])  # saisie incomplète
        self.data, _ = self._ecrire("2026-12-24T18:00:00", [ligne("C.PA", 500.0)])

    def test_exclure_puis_retablir_sans_rien_supprimer(self):
        dl.charger_historique_rapports(self.racine)
        fichiers = {f.name: f.read_bytes() for f in self.dossier.iterdir()}
        self.assertEqual(self._comparer(self.data)["variation_eur"], 490.0)
        dl.exclure_rapport(self.incomplet, True)
        self.assertEqual([r["exclu"] for r in dl.charger_historique_rapports(self.racine)], [False, True, False])
        self.assertEqual(self._comparer(self.data)["variation_eur"], 100.0)
        self.assertEqual({n: (self.dossier / n).read_bytes() for n in fichiers}, fichiers)  # rapports et index intacts
        dl.exclure_rapport(self.incomplet, False)
        self.assertEqual(self._comparer(self.data)["variation_eur"], 490.0)

    def test_rapport_inconnu_refuse(self):
        for nom in ("../positions.csv", "data_dashboard_2020-01-01.json"):
            with self.assertRaises(ValueError):
                dl.exclure_rapport(nom, True)
        self.assertFalse(config.RAPPORTS_EXCLUS_FILE.exists())

    def test_exclusion_conservee_apres_suppression_du_fichier_et_de_l_index(self):
        dl.exclure_rapport(self.incomplet, True)
        (self.dossier / "historique_rapports.json").unlink()
        self.assertEqual([r["exclu"] for r in dl.charger_historique_rapports(self.racine)], [False, True, False])

    def test_var_precedente(self):
        dl.mettre_a_jour_historique_var("2026-12-15T18:00:00", 1.5)
        dl.mettre_a_jour_historique_var("2026-12-20T18:00:00", 0.1)
        self.assertEqual(dl.extraire_tendance_var(self.data), (1.0, 0.1))
        self.assertEqual(dl.extraire_tendance_var(self.data, ignorer=frozenset({"2026-12-20T18:00:00"})), (1.0, 1.5))
        tous = frozenset({"2026-12-15T18:00:00", "2026-12-20T18:00:00"})
        self.assertEqual(dl.extraire_tendance_var(self.data, ignorer=tous), (1.0, None))
        self.assertEqual(dl.extraire_tendance_var(self.data, jusqu_au="2026-12-16"), (1.0, 1.5))
        self.assertEqual(dl.extraire_tendance_var(self.data, jusqu_au=""), (1.0, None))

    def test_rapport_affiche_exclu(self):
        dl.exclure_rapport("data_dashboard_2026-12-24_180000.json", True)
        self.assertTrue(self._comparer(self.data)["affiche_exclu"])

    def test_moment(self):
        self.assertEqual(dl.moment_rapport({"genere_le": "2026-12-24T18:00:00.123"}), "2026-12-24T18:00:00")
        self.assertEqual(dl.moment_rapport({"date": "2026-10-24"}, "data_dashboard_2026-10-24_093015.json"), "2026-10-24T09:30:15")
        self.assertEqual(dl.moment_rapport({"date": "2026-10-24"}, "data_dashboard_2026-10-24.json"), "2026-10-24")
        self.assertIsNone(dl.moment_rapport({}, "rapport.json"))


class LiquiditesTest(unittest.TestCase):
    def test_part(self):
        self.assertEqual(dl.calculer_liquidites([ligne("A.PA", 750.0), ligne("CASH", 250.0)], 1000.0), {"valeur": 250.0, "pct": 25.0})
        self.assertEqual(dl.calculer_liquidites([ligne("A.PA", 750.0)], 750.0), {"valeur": 0, "pct": 0.0})
        for positions, total in (([], 1000.0), ([ligne("CASH", None)], 1000.0), ([ligne("CASH", 250.0)], None)):
            self.assertEqual(dl.calculer_liquidites(positions, total), {"valeur": None, "pct": None})


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class ApiTest(RapportsTest):
    def test_ancien_rapport_sans_alertes(self):
        from dashboard import app
        ancien = json.loads(FIXTURE_ANCIENNE.read_text(encoding="utf-8"))
        self.assertNotIn("alertes", ancien)
        shutil.copyfile(FIXTURE_ANCIENNE, self.dossier / "data_dashboard_2026-10-24.json")
        res = app.DashboardAPI().get_data()
        self.assertTrue(res["status"]["ok"], res["status"])
        self.assertIsInstance(res["derived"]["alertes"], list)
        self.assertIsNone(res["derived"]["comparaison"]["precedent"])
        json.dumps(res, allow_nan=False)

    def test_exclusion_met_a_jour_l_accueil(self):
        from dashboard import app
        self._ecrire("2026-12-15T18:00:00", [ligne("C.PA", 400.0)])
        _, incomplet = self._ecrire("2026-12-20T18:00:00", [ligne("C.PA", 10.0)])
        self._ecrire("2026-12-24T18:00:00", [ligne("C.PA", 500.0)])
        api = app.DashboardAPI()
        self.assertEqual(api.get_data()["derived"]["comparaison"]["variation_eur"], 490.0)
        res = api.set_report_excluded(incomplet, True)
        self.assertTrue(res["success"])
        self.assertEqual([r["exclu"] for r in res["historique"]], [False, True, False])
        self.assertEqual(res["derived"]["comparaison"]["variation_eur"], 100.0)
        self.assertEqual(api.get_data()["derived"]["comparaison"]["variation_eur"], 100.0)  # pas l'ancien résultat en cache
        with mock.patch.object(dl.log, "warning"), mock.patch.object(app.log, "error"):
            self.assertFalse(api.set_report_excluded("inconnu.json", True)["success"])


if __name__ == "__main__":
    unittest.main()
