# -*- coding: utf-8 -*-
"""Cibles (contrôles, écriture protégée), rééquilibrage (ordres, contraintes) et alertes de cible. Portefeuilles fictifs."""
import copy
import importlib.util
import json
import random
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from dashboard import alertes as al
from dashboard import cibles as cb
from dashboard import config
from dashboard import reequilibrage as rq

JOUR = date(2026, 12, 24)
SANS_FRAIS = {"frais_fixe_eur": 0, "frais_pct": 0, "frais_minimum_eur": 0, "montant_minimum_eur": 0}
CORE = {"CORE_TICKERS": frozenset({"A.PA"}), "CORE_CIBLE_MIN": 45.0, "CORE_CIBLE_MAX": 55.0}


def pos(ticker, quantite, cours, date_cours="2026-12-23", **champs):
    return {"ticker": ticker, "nom": f"Nom {ticker}", "type": "action", "quantite": quantite, "prix_actuel": cours,
            "valeur": round(quantite * cours, 2), "date_cours": date_cours, **champs}


def cash(solde):
    return {"ticker": "CASH", "nom": "Liquidités", "type": "Liquidités", "quantite": solde, "prix_actuel": 1.0, "valeur": solde,
            "date_cours": None}


def cibles(lignes, liquidites=(10, 5), **ordres):
    """lignes : ticker -> (poids, tolérance)."""
    return {"lignes": {t: {"poids_pct": p, "tolerance_points": tol} for t, (p, tol) in lignes.items()},
            "liquidites": {"cible_pct": liquidites[0], "minimum_pct": liquidites[1]}, "ordres": {**SANS_FRAIS, **ordres}}


def calculer(positions, c, mode="complet", apport=None):
    assert cb.verifier(c)[1] == [], cb.verifier(c)[1]
    return rq.calculer(positions, sum(p["valeur"] for p in positions if p["valeur"] is not None), c, mode, apport, JOUR)


def par_ticker(res):
    return {l["ticker"]: l for l in res["lignes"]}


class CiblesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.chemin = self.dossier / "cibles.json"
        self.c = cibles({"A.PA": (50, 2), "B.PA": (40, 2)})

    def _enregistrer(self, c, connues=None):
        return cb.enregistrer(c, connues, self.chemin, self.dossier / "s")

    def _erreurs(self, **changements):
        c = copy.deepcopy(self.c)
        for chemin, valeur in changements.items():
            section, *cles = chemin.split("__")
            cible = c[section]
            for cle in cles[:-1]:
                cible = cible[cle.replace("_PA", ".PA")]
            cible[cles[-1]] = valeur
        propres, erreurs = cb.verifier(c)
        self.assertEqual(propres is None, bool(erreurs))
        return " ".join(erreurs)

    def test_total_different_de_100(self):
        self.assertEqual(self._erreurs(), "")
        self.assertIn("90 % au lieu de 100 % : il manque 10 points", self._erreurs(lignes__A_PA__poids_pct=40))
        self.assertIn("101 % au lieu de 100 % : il y a 1 point de trop", self._erreurs(lignes__A_PA__poids_pct=51))
        tiers = cibles({"A.PA": (33.33, 1), "B.PA": (33.33, 1), "C.PA": (23.34, 1)})
        self.assertEqual(cb.verifier(tiers)[1], [])  # la somme en virgule flottante n'est pas exactement 100

    def test_champs_absents_ou_invalides(self):
        """Rien n'est supposé : ni tolérance, ni frais, ni minimum par défaut."""
        self.assertIn("A.PA, tolérance : nombre à renseigner", self._erreurs(lignes__A_PA__tolerance_points=None))
        self.assertIn("A.PA, cible : entre 0 et 100", self._erreurs(lignes__A_PA__poids_pct=-1))
        self.assertIn("Frais fixes : nombre à renseigner", self._erreurs(ordres__frais_fixe_eur="2"))
        self.assertIn("Frais minimum : nombre positif", self._erreurs(ordres__frais_minimum_eur=-2))
        self.assertIn("nombre à renseigner", self._erreurs(liquidites__minimum_pct=float("nan")))
        self.assertIn("dépasse la cible", self._erreurs(liquidites__minimum_pct=11))
        for brut in (None, [], {}, {"lignes": []}, {"lignes": {"A.PA": 5}}):
            with self.subTest(brut=brut):
                self.assertIsNone(cb.verifier(brut)[0])
        self.assertIn("CASH", " ".join(cb.verifier({**self.c, "lignes": {"CASH": {}}})[1]))

    @mock.patch.multiple(config, **CORE)
    def test_core(self):
        self.assertIsNone(cb.controler_core(self.c))
        self.assertIn("30 % de Core (A.PA), hors de la fourchette de 45 à 55 %",
                      cb.controler_core(cibles({"A.PA": (30, 2), "B.PA": (60, 2)})))
        self.assertTrue(self._enregistrer(cibles({"A.PA": (30, 2), "B.PA": (60, 2)}))["success"])  # avertissement, pas un refus

    def test_enregistrer(self):
        self.assertIsNone(cb.lire(self.chemin))
        self.assertTrue(self._enregistrer(self.c)["success"])
        lues = cb.lire(self.chemin)
        self.assertEqual(lues, cb.verifier(self.c)[0])
        self.assertTrue(self._enregistrer(self.c, lues)["unchanged"])
        autres = cibles({"A.PA": (45, 2), "B.PA": (45, 2)})
        self.assertTrue(self._enregistrer(autres, None)["conflit"])
        self.assertEqual(cb.lire(self.chemin), lues)
        self.assertTrue(self._enregistrer(autres, lues)["success"])
        self.assertEqual(len(list((self.dossier / "s").glob("cibles_*.json"))), 1)

    def test_invalides_ou_illisibles_jamais_ecrites(self):
        self.assertFalse(self._enregistrer(cibles({"A.PA": (50, 2)}))["success"])
        self.assertFalse(self.chemin.exists())
        self.chemin.write_text("{abîmé", encoding="utf-8")
        with self.assertLogs("dashboard.cibles", "ERROR"):
            self.assertFalse(self._enregistrer(self.c)["success"])
        self.assertEqual(self.chemin.read_text(encoding="utf-8"), "{abîmé")

    def test_etat_et_actives(self):
        with mock.patch.object(config, "CIBLES_FILE", self.chemin):
            self.assertEqual((cb.actives(), cb.etat()["cibles"], cb.etat()["erreurs"]), (None, None, []))
            self.chemin.write_text(json.dumps(cibles({"A.PA": (50, 2)})), encoding="utf-8")  # modifié à la main : total de 60 %
            self.assertIsNone(cb.actives())
            self.assertIn("60 %", cb.etat()["erreurs"][0])
            self.chemin.write_text("[]", encoding="utf-8")
            with self.assertLogs("dashboard.cibles", "ERROR"):
                self.assertIsNone(cb.actives())
                self.assertIn("abîmé", cb.etat()["erreur"])


class OrdresTest(unittest.TestCase):
    """Base : A 6 000 €, B 3 000 €, liquidités 1 000 €."""

    def setUp(self):
        self.positions = [pos("A.PA", 60, 100.0), pos("B.PA", 100, 30.0), cash(1000.0)]
        self.c = cibles({"A.PA": (50, 2), "B.PA": (40, 2)})

    def test_achats_et_ventes(self):
        res = calculer(self.positions, self.c)
        a, b = res["lignes"]
        self.assertEqual((a["statut"], a["titres"], a["montant"], a["ecart_points"]), ("vente", -10, 1000.0, 10.0))
        self.assertEqual((b["statut"], b["titres"], b["montant"]), ("achat", 33, 990.0))  # 33,3 titres : le plus proche
        self.assertEqual((res["liquidites"]["valeur_apres"], res["totaux"]["ordres"]), (1010.0, 2))
        self.assertAlmostEqual(a["poids_apres_pct"] + b["poids_apres_pct"] + res["liquidites"]["poids_apres_pct"], 100)

    def test_arrondi_au_titre_le_plus_proche(self):
        for cours, titres in ((400.0, 3), (402.0, 2), (2001.0, 0)):  # 1 000 € à acheter : 2,5 titres montent à 3
            with self.subTest(cours=cours):
                b = calculer([pos("A.PA", 60, 100.0), pos("B.PA", 3000 / cours, cours), cash(1000.0)], self.c)["lignes"][1]
                self.assertEqual((b["statut"], b["titres"]), ("achat" if titres else "moins_d_un_titre", titres))

    def test_vente_totale_et_fractions(self):
        """Une cible de 0 vend tout, sans jamais dépasser la quantité entière détenue."""
        res = calculer([pos("A.PA", 60, 100.0), pos("B.PA", 10.7, 100.0), cash(1000.0)], cibles({"A.PA": (80, 50), "B.PA": (0, 1)}, (20, 5)))
        self.assertEqual(par_ticker(res)["B.PA"]["titres"], -10)
        res = calculer([pos("A.PA", 60, 100.0), pos("B.PA", 7, 33.33), cash(1000.0)], cibles({"A.PA": (80, 50), "B.PA": (0, 1)}, (20, 5)))
        self.assertEqual((par_ticker(res)["B.PA"]["titres"], par_ticker(res)["B.PA"]["poids_apres_pct"]), (-7, 0))

    def test_lots_reunis(self):
        lots = [pos("A.PA", 20, 100.0), pos("A.PA", 40, 100.0), *self.positions[1:]]
        self.assertEqual([l["titres"] for l in calculer(lots, self.c)["lignes"]], [-10, 33])

    def test_deja_equilibre(self):
        res = calculer([pos("A.PA", 51, 100.0), pos("B.PA", 130, 30.0), cash(1000.0)], self.c)
        self.assertEqual({l["statut"] for l in res["lignes"]}, {"dans_tolerance"})
        self.assertEqual((res["totaux"]["ordres"], res["totaux"]["frais"]), (0, 0))
        self.assertIn("Portefeuille équilibré", res["messages"][0])

    def test_tolerance_atteinte_sans_etre_depassee(self):
        res = calculer([pos("A.PA", 52, 100.0), pos("B.PA", 128, 30.0), cash(960.0)], self.c)
        self.assertEqual(par_ticker(res)["A.PA"]["ecart_points"], 2.0)
        self.assertEqual(par_ticker(res)["A.PA"]["statut"], "dans_tolerance")

    def test_frais(self):
        ordres = {"frais_fixe_eur": 1.0, "frais_pct": 0.5, "frais_minimum_eur": 3.0}
        self.assertEqual([rq.frais_ordre(m, ordres) for m in (0, 100, 1000)], [0, 3.0, 6.0])
        res = calculer(self.positions, cibles({"A.PA": (50, 2), "B.PA": (40, 2)}, **ordres))
        self.assertEqual([l["frais"] for l in res["lignes"]], [6.0, 5.95])
        self.assertEqual(res["liquidites"]["valeur_apres"], round(1000 + 1000 - 6 - 990 - 5.95, 2))
        self.assertEqual(res["totaux"]["valeur_apres"], 10000 - 11.95)

    def test_liquidites_insuffisantes(self):
        """600 € au-dessus du minimum pour 2 000 € d'achats : réduits, et le minimum tient."""
        positions = [pos("A.PA", 60, 100.0), pos("B.PA", 100, 10.0), pos("C.PA", 100, 20.0), cash(1000.0)]
        c = cibles({"A.PA": (50, 10), "B.PA": (20, 2), "C.PA": (25, 2)}, (5, 4))
        res = calculer(positions, c)
        lignes = par_ticker(res)
        self.assertEqual((lignes["B.PA"]["titres"], lignes["C.PA"]["titres"]), (40, 10))  # prorata de 1 000 € et 500 €
        self.assertTrue(lignes["B.PA"]["partiel"] and lignes["C.PA"]["partiel"])
        self.assertEqual(res["liquidites"]["valeur_apres"], 400.0)
        self.assertTrue(any("Les liquidités ne suffisent pas" in m for m in res["messages"]))

        # Montant minimal de 250 € : C (200 €) est abandonnée, son argent va à B
        res = calculer(positions, {**c, "ordres": {**SANS_FRAIS, "montant_minimum_eur": 250}})
        self.assertEqual([(l["statut"], l["titres"]) for l in res["lignes"][1:]], [("achat", 60), ("sans_liquidites", 0)])

    def test_liquidites_deja_sous_le_minimum(self):
        res = calculer([pos("A.PA", 60, 100.0), pos("B.PA", 130, 30.0), cash(100.0)], cibles({"A.PA": (50, 11), "B.PA": (43, 1)}, (7, 5)))
        self.assertEqual((res["totaux"]["ordres"], res["liquidites"]["valeur_apres"]), (0, 100.0))
        self.assertEqual(par_ticker(res)["B.PA"]["statut"], "sans_liquidites")
        self.assertTrue(any("sous leur minimum" in m for m in res["messages"]))

    def test_montant_minimal(self):
        res = calculer(self.positions, {**self.c, "ordres": {**SANS_FRAIS, "montant_minimum_eur": 1000}})
        self.assertEqual([l["statut"] for l in res["lignes"]], ["vente", "trop_petit"])  # 1 000 € pile, puis 990 €

    def test_cours_perime(self):
        for jour in ("2026-12-16", None):  # 8 jours, ou date inconnue
            with self.subTest(jour=jour):
                res = calculer([pos("A.PA", 60, 100.0, jour), *self.positions[1:]], self.c)
                self.assertEqual((par_ticker(res)["A.PA"]["statut"], par_ticker(res)["A.PA"]["titres"]), ("cours_perime", 0))
                self.assertTrue(any("A.PA" in m and "Actualisez" in m for m in res["messages"]))
                self.assertGreaterEqual(res["liquidites"]["valeur_apres"], 500)  # l'argent de la vente n'est pas supposé
        self.assertEqual(par_ticker(calculer([pos("A.PA", 60, 100.0, "2026-12-17"), *self.positions[1:]], self.c))["A.PA"]["statut"], "vente")

    def test_cibles_incompletes(self):
        res = calculer(self.positions, cibles({"A.PA": (90, 2)}))
        self.assertEqual((res["calcule"], res["totaux"]), (False, None))
        self.assertIn("aucune pour B.PA", res["erreurs"][0])
        self.assertEqual([(l["ecart_points"], l["titres"]) for l in res["lignes"]], [(-30.0, 0), (None, 0)])

    def test_ligne_visee_mais_non_detenue(self):
        c = cibles({"A.PA": (50, 2), "B.PA": (30, 2), "N.PA": (10, 2), "V.PA": (0, 1)})  # V.PA, vendue : ignorée
        res = calculer(self.positions, c)
        self.assertEqual([(l["ticker"], l["statut"]) for l in res["lignes"]], [("A.PA", "vente"), ("B.PA", "dans_tolerance"), ("N.PA", "sans_cours")])
        self.assertIn("quantité de 0", " ".join(res["messages"]))
        res = calculer([*self.positions, pos("N.PA", 0, 50.0)], c)  # suivie avec une quantité nulle : cours connu
        self.assertEqual((par_ticker(res)["N.PA"]["statut"], par_ticker(res)["N.PA"]["titres"]), ("achat", 20))

    def test_donnees_inconnues(self):
        inconnue = {**pos("B.PA", 100, 30.0), "valeur": None}
        self.assertIn("Valeur inconnue pour B.PA", calculer([self.positions[0], inconnue, cash(1000.0)], self.c)["erreurs"][0])
        for total in (None, 0, float("nan")):
            self.assertIn("Valeur totale", rq.calculer(self.positions, total, self.c, aujourdhui=JOUR)["erreurs"][0])
        self.assertFalse(rq.calculer(self.positions, 10000, self.c, "autre", aujourdhui=JOUR)["calcule"])


class ApportTest(unittest.TestCase):
    def setUp(self):
        self.positions = [pos("A.PA", 60, 100.0), pos("B.PA", 100, 30.0), cash(1000.0)]
        self.c = cibles({"A.PA": (50, 2), "B.PA": (40, 2)})

    def test_rien_n_est_vendu_et_seul_l_apport_est_depense(self):
        res = calculer(self.positions, self.c, "apport", 1000)
        a, b = res["lignes"]
        self.assertEqual((a["statut"], a["titres"]), ("sans_vente", 0))
        self.assertEqual((b["statut"], b["titres"], b["partiel"]), ("achat", 33, True))  # 1 400 € voulus, 1 000 € versés
        self.assertAlmostEqual(b["poids_pct"], 3000 / 11000 * 100)  # poids apport compris
        self.assertEqual(res["liquidites"]["valeur_apres"], 1010.0)
        self.assertIn("10,00 € de l'apport restent en liquidités.", res["messages"])

    def test_l_apport_reconstitue_d_abord_le_minimum(self):
        res = calculer([pos("A.PA", 60, 100.0), pos("B.PA", 100, 30.0), cash(100.0)], self.c, "apport", 900)
        self.assertEqual(res["liquidites"]["minimum"], 500.0)
        self.assertGreaterEqual(res["liquidites"]["valeur_apres"], 500.0)
        self.assertEqual(par_ticker(res)["B.PA"]["titres"], 16)  # 500 € disponibles

    def test_tout_dans_la_tolerance(self):
        res = calculer([pos("A.PA", 50, 100.0), pos("B.PA", 133, 30.0), cash(1000.0)], self.c, "apport", 100)
        self.assertEqual(res["totaux"]["ordres"], 0)
        self.assertIn("100,00 € de l'apport restent en liquidités.", res["messages"])

    def test_montant_invalide(self):
        for apport in (None, 0, -5, float("nan"), "100"):
            with self.subTest(apport=apport):
                res = calculer(self.positions, self.c, "apport", apport)
                self.assertEqual((res["calcule"], res["erreurs"]), (False, ["Indiquez un apport supérieur à 0 €."]))


class ContraintesTest(unittest.TestCase):
    def test_portefeuilles_aleatoires(self):
        """Quels que soient poids, cours et frais : minimum de liquidités, taille des ordres et tolérance sont respectés."""
        alea = random.Random(6)
        nb_ordres = 0
        for essai in range(1500):
            n = alea.randint(1, 8)
            tickers = [f"T{i}.PA" for i in range(n)]
            positions = [pos(t, alea.randint(1, 300), round(alea.choice((1, 10, 100)) * alea.uniform(0.5, 9), 2)) for t in tickers]
            positions.append(cash(round(alea.uniform(0, 9000), 2)))
            coupes = sorted(alea.randint(0, 10000) for _ in range(n))
            parts = [(b - a) / 100 for a, b in zip([0, *coupes], [*coupes, 10000])]
            c = cibles({t: (p, alea.choice((0, 0.5, 2))) for t, p in zip(tickers, parts)}, (parts[-1], round(parts[-1] * alea.random(), 2)),
                       frais_fixe_eur=alea.choice((0, 2)), frais_pct=alea.choice((0, 0.5)), frais_minimum_eur=alea.choice((0, 5)),
                       montant_minimum_eur=alea.choice((0, 300)))
            mode, apport = alea.choice((("complet", None), ("apport", round(alea.uniform(1, 5000), 2))))
            res = calculer(positions, c, mode, apport)
            with self.subTest(essai=essai, mode=mode):
                self.assertTrue(res["calcule"])
                liq, tot, depart = res["liquidites"], res["totaux"], positions[-1]["valeur"] + (apport or 0)
                achats = [l for l in res["lignes"] if l["titres"] > 0]
                if achats:
                    self.assertGreaterEqual(liq["valeur_apres"], liq["minimum"] - 0.005)
                    self.assertGreaterEqual(liq["poids_apres_pct"], liq["minimum_pct"] - 1e-6)
                self.assertAlmostEqual(liq["valeur_apres"], depart + tot["ventes"] - tot["achats"] - tot["frais"], places=2)
                self.assertAlmostEqual(sum(l["poids_apres_pct"] for l in res["lignes"]) + liq["poids_apres_pct"], 100, places=6)
                if mode == "apport":
                    self.assertEqual(tot["ventes"], 0)
                    self.assertLessEqual(tot["achats"] + sum(l["frais"] for l in achats), apport + 0.005)
                for l in res["lignes"]:
                    self.assertIsInstance(l["titres"], int)
                    self.assertIn(l["statut"], rq.STATUTS)
                    self.assertEqual(l["titres"] != 0, l["statut"] in ("achat", "vente"))
                    if l["titres"]:
                        nb_ordres += 1
                        self.assertTrue(l["hors_tolerance"])
                        self.assertGreaterEqual(l["montant"], c["ordres"]["montant_minimum_eur"])
                        self.assertEqual(l["titres"] > 0, l["ecart_points"] < 0)
                        self.assertGreaterEqual(l["poids_apres_pct"], -1e-9)
        self.assertGreater(nb_ordres, 1000)


class AlertesCiblesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chemin = Path(tmp.name) / "cibles.json"
        p = mock.patch.multiple(config, CIBLES_FILE=self.chemin, CORE_TICKERS=frozenset())
        p.start()
        self.addCleanup(p.stop)
        self.positions = [pos("A.PA", 60, 100.0), pos("B.PA", 100, 30.0), cash(1000.0)]
        self.data = {"date": "2026-12-24", "positions": self.positions, "metriques_globales": {"valeur_totale": 10000.0}, "alertes": []}

    def _ecrire(self, c):
        self.chemin.write_text(json.dumps(c), encoding="utf-8")

    def _alertes(self):
        return [(a["type"], a["gravite"], a["ticker"]) for a in al.alertes_du_rapport(self.data)]

    def test_suivent_les_cibles_actuelles(self):
        self.assertEqual(self._alertes(), [])  # sans fichier : aucune alerte
        self._ecrire(cibles({"A.PA": (50, 2), "B.PA": (32, 2)}, (18, 12)))
        self.assertEqual(self._alertes(), [("liquidites", "haute", "CASH"), ("cible", "moyenne", "A.PA")])
        messages = [a["message"] for a in al.alertes_du_rapport(self.data)]
        self.assertEqual(messages, ["Liquidités : 10,00 % du portefeuille, sous votre minimum de 12 %",
                                    "Nom A.PA : 60,00 % du portefeuille, 10,00 pts au-dessus de votre cible de 50 %"])
        self.data["alertes"] = al.alertes_du_rapport(self.data)  # écrites dans le rapport : ni doublées, ni figées
        self.assertEqual(len(self._alertes()), 2)
        self._ecrire(cibles({"A.PA": (60, 2), "B.PA": (30, 2)}))
        self.assertEqual(self._alertes(), [])
        self._ecrire(cibles({"A.PA": (50, 2)}))  # total de 60 % : cibles invalides, donc ignorées
        self.assertEqual(self._alertes(), [])

    def _avec_liquidites(self, pct):
        self.data["positions"] = [pos("A.PA", 100 - pct, 100.0), cash(pct * 100.0)]
        return [(a["type"], a["gravite"], a["valeur"], a["seuil"]) for a in al.alertes_du_rapport(self.data) if a["type"] == "liquidites"]

    def test_liquidites_trop_hautes_sans_cibles(self):
        self.assertEqual(self._avec_liquidites(20), [])  # seuil atteint, pas franchi
        self.assertEqual(self._avec_liquidites(30), [("liquidites", "moyenne", 30.0, 20)])
        self.assertEqual(self._avec_liquidites(31), [("liquidites", "haute", 31.0, 20)])
        self.assertEqual(self._avec_liquidites(38), [("liquidites", "haute", 38.0, 20)])  # même si le rapport a été écrit sans cette alerte
        self.assertEqual(al.alertes_du_rapport(self.data)[0]["message"], "Liquidités : 38,0 % du portefeuille (seuil : 20 %)")
        self.data["alertes"] = al.alertes_du_rapport(self.data)
        self.assertEqual(len(al.alertes_du_rapport(self.data)), 1)  # pas doublée
        self.assertEqual(al.comparer_alertes(self.data, self.data), {"nouvelles": [], "resolues": []})

    def test_cible_de_liquidites_plus_haute_que_le_seuil(self):
        self._ecrire(cibles({"A.PA": (65, 100)}, (35, 5)))
        self.assertEqual(self._avec_liquidites(35), [])
        self.assertEqual(self._avec_liquidites(38), [("liquidites", "haute", 38.0, 35)])
        self._ecrire(cibles({"A.PA": (90, 100)}, (10, 5)))
        self.assertEqual(self._avec_liquidites(15), [])  # une cible plus basse ne durcit pas le seuil

    def test_meme_ecart_que_le_reequilibrage(self):
        c = cibles({"A.PA": (57.99, 2), "B.PA": (32, 2)}, (10.01, 5))
        res = calculer(self.positions, c)
        self.assertEqual({l["ticker"] for l in res["lignes"] if l["hors_tolerance"]},
                         {a["ticker"] for a in al.alertes_cibles(self.positions, 10000.0, c)})

    def test_cible_modifiee_sans_fausse_nouveaute(self):
        self._ecrire(cibles({"A.PA": (50, 2), "B.PA": (40, 2)}))
        self.assertEqual(al.comparer_alertes(self.data, self.data), {"nouvelles": [], "resolues": []})
        avant = {**self.data, "positions": [pos("A.PA", 50, 100.0), pos("B.PA", 133, 30.0), cash(1010.0)]}
        self.assertEqual([a["ticker"] for a in al.comparer_alertes(avant, self.data)["nouvelles"]], ["A.PA", "B.PA"])


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class ApiTest(unittest.TestCase):
    def test_enregistrer_puis_calculer(self):
        from dashboard import app
        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(tmp)
            (racine / "rapports").mkdir()
            data = {"date": f"{date.today()}", "metriques_globales": {"valeur_totale": 10000.0},
                    "positions": [pos("A.PA", 60, 100.0, f"{date.today()}"), pos("B.PA", 100, 30.0, f"{date.today()}"), cash(1000.0)]}
            (racine / "rapports" / "data_dashboard_2026-12-24_120000.json").write_text(json.dumps(data), encoding="utf-8")
            csv = racine / "positions.csv"
            csv.write_text("intact", encoding="utf-8")
            chemins = {n: racine / v.relative_to(config.ROOT_DIR) for n, v in vars(config).items()
                       if isinstance(v, Path) and n not in ("DASHBOARD_DIR", "INDEX_HTML", "VENV_DIR")}
            with mock.patch.multiple(config, **chemins):
                api = app.DashboardAPI()
                self.assertFalse(api.calculer_reequilibrage()["success"])
                self.assertEqual([a["type"] for a in api.get_data()["derived"]["alertes"] if a["type"] == "cible"], [])
                c = cibles({"A.PA": (50, 2), "B.PA": (40, 2)})
                res = api.save_cibles(c, api.get_cibles()["cibles"])
                self.assertTrue(res["success"])
                self.assertEqual(len([a for a in res["derived"]["alertes"] if a["type"] == "cible"]), 2)
                plan = api.calculer_reequilibrage("complet")
                self.assertEqual([l["titres"] for l in plan["lignes"]], [-10, 33])
                json.dumps(plan, allow_nan=False)
                config.CIBLES_FILE.unlink()  # retiré hors de l'application : le cache ne garde pas les anciennes alertes
                self.assertEqual([a for a in api.get_data()["derived"]["alertes"] if a["type"] == "cible"], [])
            self.assertEqual(csv.read_text(encoding="utf-8"), "intact")


if __name__ == "__main__":
    unittest.main()
