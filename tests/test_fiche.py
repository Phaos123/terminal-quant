# -*- coding: utf-8 -*-
"""Tests hors réseau du tableau des positions et de la fiche d'une ligne : lots réunis, prix d'achat absent, ligne sans
historique, cours du rapport et MM50, notes (notes_positions.json)."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_rapport as gen
from dashboard import config, io_utils
from dashboard import lignes as lg
from dashboard import notes_positions as np_
from dashboard import risk_module as rm

FIXTURE_ANCIENNE = Path(__file__).parent / "fixtures" / "donnees_test.json"


def position(ticker="A.PA", quantite=10, prix_achat=50.0, prix=60.0, **champs):
    perf = None if not prix_achat else round((prix / prix_achat - 1) * 100, 2)
    return {"ticker": ticker, "nom": f"Nom {ticker}", "type": "action", "secteur": "Banque", "zone_geo": "France",
            "quantite": quantite, "prix_achat": prix_achat, "prix_actuel": prix, "valeur": quantite * prix,
            "performance_pct": perf, "volatilite_pct": 20.0, **champs}


def lignes(*positions, **champs):
    data = {"positions": list(positions), "metriques_globales": {"valeur_totale": sum(p["valeur"] for p in positions)}, **champs}
    return {l["ticker"]: l for l in lg.construire_lignes(data)}


def serie(n, fin="2026-12-23", graine=1):
    rendements = np.random.default_rng(graine).normal(0, 0.01, n)
    return pd.Series(50 * np.exp(np.cumsum(rendements)), index=pd.bdate_range(end=fin, periods=n))


class LignesTest(unittest.TestCase):
    def test_lots_reunis_avec_leur_detail(self):
        l = lignes(position(quantite=40, prix_achat=52.0, prix=56.0), position("B.PA", quantite=20, prix=56.0),
                   position(quantite=20, prix_achat=61.0, prix=56.0))
        self.assertEqual(list(l), ["A.PA", "B.PA"])
        a = l["A.PA"]
        self.assertEqual((a["lots"], a["quantite"], a["valeur"], a["plus_value"]), (2, 60, 3360, 60))
        self.assertAlmostEqual(a["prix_achat"], 55.0)
        self.assertAlmostEqual(a["performance_pct"], 60 / 3300 * 100, places=2)
        self.assertAlmostEqual(a["poids_pct"], 75.0)
        self.assertEqual([(x["quantite"], x["prix_achat"], x["plus_value"]) for x in a["detail_lots"]],
                         [(40, 52.0, 160), (20, 61.0, -100)])

    def test_prix_achat_absent(self):
        for prix in (None, 0):  # un prix nul compte comme absent, comme dans le générateur
            with self.subTest(prix=prix):
                a = lignes(position(prix_achat=prix))["A.PA"]
                self.assertEqual((a["prix_achat"], a["plus_value"], a["performance_pct"], a["lots_sans_prix"]),
                                 (None, None, None, 1))
                # Un lot sur deux : le prix moyen est inconnu, plus-value et performance portent sur l'autre
                a = lignes(position(), position(quantite=5, prix_achat=prix))["A.PA"]
                self.assertEqual((a["prix_achat"], a["plus_value"], a["performance_pct"], a["lots_sans_prix"]),
                                 (None, 100, 20.0, 1))

    def test_lot_de_quantite_nulle_sans_effet(self):
        a = lignes(position(), position(quantite=0, prix_achat=None))["A.PA"]
        self.assertEqual((a["prix_achat"], a["plus_value"], a["lots_sans_prix"]), (50.0, 100, 0))

    def test_liquidites_sans_performance(self):
        cash = {"type": "Liquidités", "prix": 1.0, "prix_achat": 1}
        c = lignes(position("CASH", 2000, nom="Compte", **cash), position("CASH", 4000, nom="Livret", **cash))["CASH"]
        self.assertEqual((c["nom"], c["liquidites"], c["valeur"], c["plus_value"], c["performance_pct"], c["prix_achat"]),
                         ("Liquidités", True, 6000, None, None, None))
        self.assertEqual([x["nom"] for x in c["detail_lots"]], ["Compte", "Livret"])

    def test_trois_lignes_les_plus_correlees(self):
        tickers = ["A.PA", "B.PA", "C.PA", "D.PA", "E.PA", "VENDUE.PA"]
        valeurs = np.eye(6).tolist()
        for j, v in enumerate((0.2, 0.7, None, 0.5, 0.9), 1):
            valeurs[0][j] = valeurs[j][0] = v
        l = lignes(*(position(t) for t in tickers[:5]), matrice_correlation={"tickers": tickers, "valeurs": valeurs})
        self.assertEqual([(c["ticker"], c["valeur"]) for c in l["A.PA"]["correlees"]], [("C.PA", 0.7), ("E.PA", 0.5), ("B.PA", 0.2)])

    def test_ancien_rapport(self):
        data = json.loads(FIXTURE_ANCIENNE.read_text(encoding="utf-8"))
        l = lg.construire_lignes(data)
        self.assertTrue(l)
        self.assertTrue(all(x["courbe"] is None for x in l))
        self.assertEqual(lg.construire_lignes({"positions": [], "metriques_globales": {}}), [])


class CoursTest(unittest.TestCase):
    def test_un_an_et_mm50_des_le_premier_jour(self):
        s = serie(1300)
        cours = gen.exporter_cours({"A.PA": s}, ["A.PA"])
        c = lg.courbe_ligne(json.loads(json.dumps(cours)), "A.PA")
        an = rm.decouper_periode(s, "1y")
        self.assertEqual(c["dates"], [f"{d:%Y-%m-%d}" for d in an.index])
        self.assertNotIn(None, c["mm50"])
        # Même MM50 que la surchauffe affichée ailleurs, à l'arrondi des cours près
        self.assertAlmostEqual((c["cours"][-1] / c["mm50"][-1] - 1) * 100, rm.score_surchauffe(s), places=1)

    def test_jours_sans_cours_et_historique_court(self):
        longue, courte = serie(400), serie(30, graine=2)
        longue = longue.drop(longue.index[-3])  # place fermée ce jour-là, pour cette ligne seulement
        cours = gen.exporter_cours({"A.PA": longue, "B.PA": courte, "C.PA": rm.CoursIntrouvable("x")}, ["A.PA", "B.PA", "C.PA"])
        self.assertEqual(set(cours["valeurs"]), {"A.PA", "B.PA"})
        self.assertIsNone(cours["valeurs"]["A.PA"][-3])
        a, b = lg.courbe_ligne(cours, "A.PA"), lg.courbe_ligne(cours, "B.PA")
        self.assertNotIn(None, a["cours"])
        self.assertAlmostEqual((a["cours"][-1] / a["mm50"][-1] - 1) * 100, rm.score_surchauffe(longue), places=1)
        self.assertEqual((len(b["cours"]), set(b["mm50"])), (30, {None}))

    def test_sans_historique(self):
        self.assertEqual(gen.exporter_cours({}, ["A.PA"]), {"dates": [], "valeurs": {}})
        cours = {"dates": ["2026-12-22", "2026-12-23"], "valeurs": {"A.PA": [None, 5.0], "B.PA": [1.0]}}
        for ticker in ("A.PA", "B.PA", "CASH"):
            self.assertIsNone(lg.courbe_ligne(cours, ticker))
        self.assertIsNone(lg.courbe_ligne(None, "A.PA"))


class NotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f, self.s = Path(tmp.name) / "notes_positions.json", Path(tmp.name) / "sauvegardes"

    def _enregistrer(self, ticker="A.PA", connue=None, **champs):
        return np_.enregistrer_note(ticker, {"nom": "Société A", **champs}, connue, self.f, self.s)

    def _copies(self):
        return sorted(self.s.glob("notes_positions_*.json"))

    def test_enregistrer_puis_modifier(self):
        self.assertEqual(np_.lire_notes(self.f), {})
        res = self._enregistrer(these="  Croissance\ndurable ", date_revision="2027-03-01")
        self.assertTrue(res["success"])
        note = np_.lire_notes(self.f)["A.PA"]
        self.assertEqual((note["nom"], note["these"], note["condition_sortie"], note["date_revision"]),
                         ("Société A", "Croissance\ndurable", "", "2027-03-01"))
        self.assertEqual(self._copies(), [])  # rien à sauvegarder avant la première écriture
        avant = self.f.read_bytes()
        self.assertTrue(self._enregistrer(connue=note, these="Croissance\ndurable", date_revision="2027-03-01")["unchanged"])
        self.assertTrue(self._enregistrer(connue=note, these="Autre")["success"])
        self.assertEqual([c.read_bytes() for c in self._copies()], [avant])

    def test_note_gardee_apres_la_vente(self):
        self._enregistrer("VENDUE.PA", these="À garder")
        self._enregistrer("B.PA", these="Autre ligne")
        vendue = np_.lire_notes(self.f)["VENDUE.PA"]
        self.assertEqual(vendue["these"], "À garder")
        # Modifiée sans nom (ligne absente du rapport) : celui de la note reste
        self._enregistrer("VENDUE.PA", connue=vendue, nom="", these="Vendue trop tôt")
        self.assertEqual(np_.lire_notes(self.f)["VENDUE.PA"]["nom"], "Société A")

    def test_note_videe_retiree_les_autres_restent(self):
        self._enregistrer("A.PA", these="x")
        self._enregistrer("B.PA", these="y")
        self._enregistrer("A.PA", connue=np_.lire_notes(self.f)["A.PA"])
        self.assertEqual(list(np_.lire_notes(self.f)), ["B.PA"])

    def test_fichier_abime_jamais_ecrase(self):
        for contenu in (b'{"A.PA": {"these": "coup', b"", b"[]", b'{"A.PA": "texte"}', b'{"A.PA": {"these": 3}}', b"\xff\xfe\x00"):
            with self.subTest(contenu=contenu):
                self.f.write_bytes(contenu)
                with self.assertLogs("dashboard.notes", "ERROR"), self.assertRaises(np_.NotesIllisibles):
                    np_.lire_notes(self.f)
                with self.assertLogs("dashboard.notes", "ERROR"):
                    res = self._enregistrer(these="nouvelle")
                self.assertFalse(res["success"])
                self.assertIn("abîmé", res["error"])
                self.assertEqual(self.f.read_bytes(), contenu)
        self.assertEqual(self._copies(), [])

    def test_modification_exterieure_refusee(self):
        self._enregistrer(these="v1")
        connue = np_.lire_notes(self.f)["A.PA"]
        self.f.write_text(json.dumps({"A.PA": {**connue, "these": "v2, ailleurs"}}), encoding="utf-8")
        res = self._enregistrer(connue=connue, these="v3")
        self.assertTrue(res["conflit"])
        self.assertEqual(res["notes"]["A.PA"]["these"], "v2, ailleurs")
        self.assertEqual(np_.lire_notes(self.f)["A.PA"]["these"], "v2, ailleurs")
        self.assertTrue(self._enregistrer(connue=res["notes"]["A.PA"], these="v3")["success"])

    def test_saisie_invalide(self):
        for ticker, champs in (("A.PA", {"date_revision": "31/02/2027"}), ("A.PA", {"date_revision": "2027-02-31"}), (" ", {"these": "x"})):
            with self.subTest(ticker=ticker, champs=champs):
                self.assertFalse(self._enregistrer(ticker, **champs)["success"])
        self.assertFalse(self.f.exists())

    def test_echec_de_sauvegarde_ou_d_ecriture(self):
        self._enregistrer(these="v1")
        avant, connue = self.f.read_bytes(), np_.lire_notes(self.f)["A.PA"]
        for cible, attribut in ((io_utils.shutil, "copy2"), (io_utils.os, "replace")):
            with self.subTest(echec=attribut), mock.patch.object(cible, attribut, side_effect=OSError("disque plein")), \
                    self.assertLogs("dashboard.notes", "ERROR"):
                self.assertFalse(self._enregistrer(connue=connue, these="v2")["success"])
            self.assertEqual(self.f.read_bytes(), avant)

    def test_dix_sauvegardes_sans_toucher_a_celles_des_positions(self):
        self.s.mkdir()
        (self.s / "positions_20260101_000000_000000.csv").write_text("x")
        connue = None
        for i in range(13):
            connue = self._enregistrer(connue=connue, these=f"v{i}")["notes"]["A.PA"]
        self.assertEqual(len(self._copies()), config.NB_SAUVEGARDES_MAX)
        self.assertEqual(len(list(self.s.glob("positions_*.csv"))), 1)

    def test_fichier_ignore_par_git(self):
        self.assertIn(config.NOTES_FILE.name, (config.ROOT_DIR / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertEqual(config.NOTES_FILE.parent, config.ROOT_DIR)

    @unittest.skipUnless(importlib.util.find_spec("webview"), "pywebview absent")
    def test_api(self):
        from dashboard import app
        with mock.patch.multiple(config, NOTES_FILE=self.f, BACKUPS_DIR=self.s):
            api = app.DashboardAPI()
            self.assertEqual(api.get_notes(), {"notes": {}, "error": None})
            self.assertTrue(api.save_note("A.PA", {"these": "x"})["success"])
            self.assertEqual(api.get_notes()["notes"]["A.PA"]["these"], "x")
            self.f.write_text("{", encoding="utf-8")
            with self.assertLogs("dashboard.notes", "ERROR"):
                res = api.get_notes()
            self.assertEqual(res["notes"], {})
            self.assertIn("abîmé", res["error"])


if __name__ == "__main__":
    unittest.main()
