# -*- coding: utf-8 -*-
"""Tests hors réseau de dashboard/macro.py : lecture des sources, cache, effet mesuré, effet attendu et prévision."""
import io
import json
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from dashboard import config, macro

CSV_OCDE = ("DATAFLOW,REF_AREA,MEASURE,FREQ,TIME_PERIOD,OBS_VALUE\n"
            "X,EA17,IRS,A,2026,2.4\nX,EA17,IRS,A,2027,2.77\nX,USA,IRS,A,2026,3.9\nX,W,WPBRENT,A,2026,96.2\nX,W,WPBRENT,A,2027,\n")


def rapport(**section):
    positions = [("B.PA", "Banque", "France", 300.0), ("L.PA", "Luxe", "France", 200.0), ("E.PA", "Multi_Sectoriel", "Marches_Emergents", 400.0)]
    return {"metriques_globales": {"valeur_totale": 1000.0}, "macro": section,
            "positions": [{"ticker": t, "nom": t, "type": "action", "quantite": 1, "prix_achat": v, "prix_actuel": v, "valeur": v,
                           "secteur": s, "zone_geo": z} for t, s, z, v in positions]
            + [{"ticker": "CASH", "nom": "Liquidités", "type": "Liquidités", "quantite": 100, "prix_achat": 1, "prix_actuel": 1, "valeur": 100.0,
                "secteur": "Cash", "zone_geo": "Cash"}]}


def indicateur(data, cle, jour=date(2026, 12, 25), **recu):
    return next(i for i in macro.lecture(data, recu, jour)["indicateurs"] if i["id"] == cle)


class SourcesTest(unittest.TestCase):
    def test_csv_de_l_ocde(self):
        self.assertEqual(macro.lire_projections(CSV_OCDE), {"taux_courts": {"2026": 2.4, "2027": 2.77}, "petrole": {"2026": 96.2}})
        with self.assertRaises(ValueError):
            macro.lire_projections("<html>panne</html>")

    def test_edition_precedente_facultative(self):
        def reponse(url):
            if "dataflow" in url:
                return "<n>OECD Economic Outlook No 120 (Edition 2026/2)</n>"
            if "_119@" in url:
                raise OSError("absente")
            return CSV_OCDE
        with mock.patch.object(macro, "telecharger", reponse), self.assertLogs("dashboard.macro", "WARNING"):
            r = macro.projections_ocde()
        self.assertEqual((r["edition"], r["precedentes"]), (120, {}))
        self.assertIn("taux_courts", r["projections"])

    def test_taux_allemand(self):
        texte = '"";X;X_FLAGS\nStand vom;23.12.2026;\n2026-12-21;-0,42;\n2026-12-22;.;Kein Wert vorhanden\n2026-12-23;3,32;\n'
        with mock.patch.object(macro, "telecharger", return_value=texte):
            serie = macro.taux_allemand("R10XX")
        self.assertEqual((list(serie), f"{serie.index[-1]:%Y-%m-%d}"), ([-0.42, 3.32], "2026-12-23"))

    def test_valeurs_actuelles(self):
        reponse = {"size": [1, 1, 2], "dimension": {"time": {"category": {"index": {"2026-10": 0, "2026-11": 1}}}}, "value": {"0": 4.0, "1": 3.7}}
        with mock.patch.object(macro, "telecharger", return_value=json.dumps(reponse)):
            r = macro.eurostat("inflation?geo=EA")
        self.assertEqual(r, {"valeur": 3.7, "periode": "2026-11", "precedent": {"valeur": 4.0, "periode": "2026-10"}})
        with mock.patch.object(macro, "telecharger", return_value=json.dumps({**reponse, "size": [1, 2, 2]})), self.assertRaises(ValueError):
            macro.eurostat("inflation")  # deux zones mélangées : refusé
        jours = "TIME_PERIOD,OBS_VALUE\n2026-09-15,2.25\n2026-09-16,2.5\n2026-12-22,2.5\n2026-12-23,2.75\n2026-12-25,2.75\n"
        with mock.patch.object(macro, "telecharger", return_value=jours):
            r = macro.taux_bce()
        self.assertEqual((r["valeur"], r["periode"], r["precedent"], r["depuis"]), (2.75, "2026-12-23", {"valeur": 2.5, "periode": "2026-09-16"}, True))
        pib = "REF_AREA,TIME_PERIOD,OBS_VALUE\nCHN,2026-Q3,4.5\nCHN,2026-Q2,4.3\nUSA,2026-Q3,2.28\n"
        with mock.patch.object(macro, "telecharger", return_value=pib):
            r = macro.croissances()
        self.assertEqual((set(r), r["croissance_chine"]["valeur"], r["croissance_us"]["precedent"]), ({"croissance_chine", "croissance_us"}, 4.5, None))

    def test_cache(self):
        appels = []

        def petrole():
            appels.append(1)
            return {"valeur": 80.0}

        def panne():
            raise OSError("panne")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "MACRO_CACHE_FILE", Path(tmp) / "cache" / "macro.json"):
            with mock.patch.object(macro, "sources", lambda: {"marche_petrole": petrole, "ocde": panne}):
                self.assertEqual(macro.releve(reseau=False), {"muettes": []})
                with self.assertLogs("dashboard.macro", "WARNING"):
                    r = macro.releve()
                    macro.releve()
                self.assertEqual((r["marche_petrole"]["valeur"], "ocde" in r, r["muettes"]), (80.0, False, ["prévisions de l'OCDE"]))
                self.assertEqual(len(appels), 1)  # réponse récente : pas de nouvelle demande
            contenu = json.loads(config.MACRO_CACHE_FILE.read_text(encoding="utf-8"))
            contenu["marche_petrole"]["recupere_le"] = (datetime.now() - timedelta(days=9)).isoformat()
            config.MACRO_CACHE_FILE.write_text(json.dumps(contenu), encoding="utf-8")
            with mock.patch.object(macro, "sources", lambda: {"marche_petrole": panne}), self.assertLogs("dashboard.macro", "WARNING"):
                r = macro.releve()
            self.assertEqual((r["marche_petrole"]["valeur"], r["muettes"]), (80.0, ["Brent"]))  # panne : dernière réponse connue, signalée
            config.MACRO_CACHE_FILE.write_text("abîmé", encoding="utf-8")
            self.assertEqual(macro.releve(reseau=False), {"muettes": []})


class EnquetesTest(unittest.TestCase):
    def test_tranches(self):
        self.assertEqual([macro._tranche(c) for c in ("F1_3T1_7", "TN0_8", "F4_8", "FN0_2T0_2", "POINT", "")],
                         [(1.25, 1.75), (None, -0.75), (4.75, None), (-0.25, 0.25), None, None])

    def csv_bce(self, repondants=12):
        lignes = ["FCT_TOPIC,FCT_BREAKDOWN,FCT_HORIZON,FCT_SOURCE,TIME_PERIOD,OBS_VALUE"]
        for n in range(repondants):
            for sujet, detail, valeur in (("HICP", "POINT", 2.0 + n / 10), ("HICP", "T1_7", 20), ("HICP", "F1_8T2_2", 50), ("HICP", "F2_3", 30),
                                          ("ASSU", "OIL", 60 + n)):
                lignes += [f"{sujet},{detail},2027,{n:03d},2026-Q4,{valeur}", f"{sujet},{detail},2027,{n:03d},2026-Q3,{valeur + 1}"]
        return "\n".join([*lignes, "HICP,POINT,2027,AVG,2026-Q4,99", "HICP,POINT,2028,001,2026-Q4,99", ""])

    def test_bce(self):
        r = macro.lire_enquete_bce(self.csv_bce(), "2027")
        self.assertEqual((r["inflation"]["periode"], r["inflation"]["n"], r["inflation"]["moyenne"]), ("2026-Q4", 12, 2.55))  # AVG et 2028 écartés
        self.assertEqual(sorted(r["inflation"]["tranches"], key=lambda t: t[2]), [[None, 1.75, 20.0], [2.25, None, 30.0], [1.75, 2.25, 50.0]])
        self.assertEqual((r["petrole"]["valeurs"][0], len(r["petrole"]["valeurs"])), (60.0, 12))
        self.assertEqual(macro.lire_enquete_bce(self.csv_bce(4), "2027"), {})  # trop peu de réponses
        with self.assertRaises(ValueError):
            macro.lire_enquete_bce("<html>panne</html>", "2027")

    def classeur(self, parts):
        noms = ["YEAR", "QUARTER", *(f"PRGDP{n}" for n in range(1, 23))]
        colonnes = "ABCDEFGHIJKLMNOPQRSTUVWX"
        ligne = "".join(f'<c r="{c}2" s="3" >\n<v>{v}</v></c>' for c, v in zip(colonnes, [2026, 4, *[0] * 11, *parts]))
        entete = "".join(f'<c r="{c}1" s="1" t="s"><v>{n}</v></c>' for n, c in enumerate(colonnes))
        sortie = io.BytesIO()
        with zipfile.ZipFile(sortie, "w") as z:
            z.writestr("xl/sharedStrings.xml", "".join(f"<si><t>{n}</t></si>" for n in noms))
            z.writestr("xl/worksheets/sheet1.xml", f'<row r="1">{entete}</row>\n<row r="2">{ligne}</row>')
        return sortie.getvalue()

    def test_fed(self):
        r = macro.lire_enquete_fed(self.classeur([0, 0, 1, 4, 27, 44, 17, 6, 1, 0, 0]), "2027")
        self.assertEqual((r["periode"], r["tranches"][5], r["tranches"][6]), ("2026-Q4", [1.45, 2.45, 44.0], [-0.05, 1.45, 17.0]))
        with self.assertRaises(ValueError):
            macro.lire_enquete_fed(self.classeur([50] * 11), "2027")

    def test_chances(self):
        tranches = {"tranches": [[None, 1.0, 10], [1.0, 2.0, 40], [2.0, 3.0, 30], [3.0, None, 20]]}
        self.assertEqual(macro.chances(tranches, 1.5, 2.5), {"baisse": 30, "stable": 35, "hausse": 35})  # tranches coupées en deux
        self.assertEqual(macro.chances(tranches, 1.0, 3.0), {"baisse": 10, "stable": 70, "hausse": 20})
        self.assertIsNone(macro.chances(tranches, 2.5, 3.5))  # tranche ouverte : on ne sait pas la partager
        self.assertEqual(macro.chances({"valeurs": [1, 2, 2, 3]}, 1.5, 2.5), {"baisse": 25, "stable": 50, "hausse": 25})


class EffetMesureTest(unittest.TestCase):
    def setUp(self):
        self.jours, rng = pd.bdate_range("2024-01-01", periods=600), np.random.default_rng(3)
        self.taux = pd.Series(3 + np.cumsum(rng.normal(0, 0.05, 600)), index=self.jours)
        self.bruit = pd.Series(rng.normal(0, 0.002, 600), index=self.jours)

    def test_retrouve_un_lien_connu(self):
        r = macro.effet_mesure(-0.04 * self.taux.diff() + self.bruit, macro._hebdo(self.taux), 0.5, False)
        self.assertAlmostEqual(r["effet_pct"], -2.0, delta=0.2)  # -4 % par point, donc -2 % pour un demi-point
        self.assertTrue(r["net"])

    def test_sans_lien_ou_trop_court(self):
        self.assertFalse(macro.effet_mesure(self.bruit, macro._hebdo(self.taux), 0.5, False)["net"])
        self.assertIsNone(macro.effet_mesure(self.bruit[-150:], macro._hebdo(self.taux), 0.5, False))
        self.assertIsNone(macro.effet_mesure(self.bruit * np.nan, macro._hebdo(self.taux), 0.5, False))
        self.assertIsNone(macro.effet_mesure(self.bruit, macro._hebdo(self.taux * 0 + 3), 0.5, False))  # indicateur immobile


class LectureTest(unittest.TestCase):
    def test_table_des_effets(self):
        ids = {i["id"] for i in macro.INDICATEURS}
        self.assertEqual(set(macro.EFFETS), ids)
        cles = set(config.SECTEURS_AUTORISES) | set(macro.ZONES_DE_FONDS)
        for effets in macro.EFFETS.values():
            self.assertLessEqual(set(effets), cles)
            for force, hausse, baisse in effets.values():
                self.assertIn(force, (-2, -1, 1, 2))
                self.assertTrue(hausse.endswith(".") and baisse.endswith("."))
                self.assertNotEqual(hausse, baisse)
        self.assertEqual(set(macro.STABLE), ids)
        self.assertEqual(macro.effet_attendu("croissance_chine", "Multi_Sectoriel", "Marches_Emergents")[0], 2)  # la zone prime pour un ETF
        self.assertEqual(macro.effet_attendu("croissance_chine", "Banque", "Marches_Emergents")[0], 0)
        self.assertEqual(macro.effet_attendu("croissance_us", "Multi_Sectoriel", "Etats_Unis")[0], 2)
        self.assertIn("non évalué", macro.effet_attendu("petrole", "Secteur_Inconnu", "Monde")[1])  # inconnu n'est pas « peu sensible »

    def test_annee_cible(self):
        self.assertEqual([macro.annee_cible(date(*j)) for j in ((2026, 12, 25), (2027, 3, 1), (2027, 7, 1))], ["2027", "2027", "2028"])

    def test_prevision_comparee_a_la_valeur_actuelle(self):
        # 3,3 % l'an prochain après 3,1 % en moyenne cette année, mais 3,7 % aujourd'hui : c'est une baisse
        recu = {"inflation": {"valeur": 3.7, "periode": "2026-11", "precedent": None},
                "ocde": {"edition": 120, "projections": {"inflation": {"2026": 3.1, "2027": 3.3}}, "precedentes": {"inflation": {"2027": 2.4}}}}
        i = indicateur(rapport(), "inflation", **recu)
        self.assertEqual((i["actuel"]["valeur"], i["prevision"]["sens"], i["prevision"]["sondage"], i["prevision"]["ocde"]["revision"]), (3.7, -1, None, 0.9))

    def test_enquete_avant_ocde(self):
        enquete = {"annee": "2027", "periode": "2026-Q4", "n": 12, "moyenne": 79.0, "valeurs": [70.0] * 9 + [90.0] * 3}
        recu = {"marche_petrole": {"valeur": 90.0, "periode": "2026-12-24"}, "enquete_bce": {"petrole": enquete},
                "ocde": {"projections": {"petrole": {"2027": 99.0}}}}
        p = indicateur(rapport(), "petrole", **recu)["prevision"]
        self.assertEqual((p["sondage"]["baisse"], p["sondage"]["stable"], p["sondage"]["type"], p["sens"], p["ocde"]["sens"]), (75, 25, "experts", -1, 1))
        self.assertIsNone(indicateur(rapport(), "petrole", date(2027, 8, 1), **recu)["prevision"]["sondage"])  # enquête sur une autre année
        enquete["valeurs"] = [70.0] * 6 + [90.0] * 6
        self.assertEqual(indicateur(rapport(), "petrole", **recu)["prevision"]["sens"], 0)  # avis partagés : aucun sens annoncé

    def test_sans_valeur_actuelle(self):
        i = indicateur(rapport(), "croissance_chine", ocde={"projections": {"croissance_chine": {"2027": 4.3}}})
        self.assertEqual((i["actuel"], i["prevision"]["sens"], i["prevision"]["ocde"]["valeur"]), (None, None, 4.3))

    def test_lignes(self):
        mesures = {"taux_courts": {"choc": 0.5, "portefeuille": None, "lignes": {
            "B.PA": {"effet_pct": -3.0, "net": True, "semaines": 200}, "L.PA": {"effet_pct": 1.0, "net": False, "semaines": 200}}}}
        lignes = indicateur(rapport(mesures=mesures), "taux_courts")["lignes"]
        self.assertEqual([(l["ticker"], l["force"], l["poids_pct"], l["contredit"]) for l in lignes],
                         [("B.PA", 2, 30.0, True), ("L.PA", -1, 20.0, False), ("E.PA", 0, 40.0, False)])  # un lien peu net ne contredit rien

    def test_raison_de_chaque_sens(self):
        i = indicateur(rapport(), "taux_courts")
        banque = next(l for l in i["lignes"] if l["ticker"] == "B.PA")
        self.assertIn("rapporte davantage", banque["raison"])
        self.assertIn("gagnent moins", banque["raison_baisse"])
        self.assertEqual(i["stable"], macro.STABLE["taux_courts"])

    def test_ancien_rapport(self):
        for section in ({}, {"erreur": "panne"}, None):
            data = rapport()
            data["macro"] = section
            vue = macro.lecture(data, {}, date(2026, 12, 25))
            self.assertFalse(vue["disponible"])
            self.assertEqual(len(vue["indicateurs"]), len(macro.INDICATEURS))
            self.assertEqual(vue["indicateurs"][0]["lignes"][0]["force"], 2)


if __name__ == "__main__":
    unittest.main()
