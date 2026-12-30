# -*- coding: utf-8 -*-
"""Tests hors réseau de dashboard/performance_reelle.py. Les valeurs attendues sont calculées à la main dans les commentaires."""
import random
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
from fractions import Fraction as F
from pathlib import Path
from unittest import mock

import pandas as pd

from dashboard import config
from dashboard import performance_reelle as pr
from dashboard import risk_module as rm
from dashboard import transactions as tr
from tests.test_transactions import op

AUJOURDHUI = date(2026, 12, 24)


def serie(points):
    return pd.Series([float(v) for v in points.values()], index=pd.DatetimeIndex(list(points)), dtype=float)


def cours(points, divisions=None):
    return rm.CoursBruts(serie(points), serie(divisions or {}), serie(points))


def calculer(lignes, titres, indice=None, noms=None):
    triees, _, erreurs = tr.verifier(lignes, aujourdhui=AUJOURDHUI)
    assert not erreurs, erreurs
    r = pr.calculer(triees, titres, None if indice is None else serie(indice), "INDICE", noms)
    if indice is None:  # test qui ne porte pas sur l'indice : son absence est signalée à part
        assert r["indice"] is None
        r["messages"] = [m for m in r["messages"] if "comparaison impossible" not in m]
    return r


class Base(unittest.TestCase):
    def controle(self, r):
        """Réalisé + latent + dividendes − frais non déjà déduits = valeur finale − apports nets, au centime."""
        x = r["resultat"]
        self.assertEqual(x["ecart_controle"], 0)
        gauche = x["realise"] + x["latent"] + x["dividendes"] - x["frais_isoles"]
        self.assertAlmostEqual(gauche, r["valeur_finale"] - r["apports_nets"], delta=0.0101)  # chiffres affichés, donc arrondis
        self.assertAlmostEqual(x["total"], r["valeur_finale"] - r["apports_nets"], delta=0.0101)


class TwrEtTriTest(Base):
    # 3 000 € versés, titre de 100 à 120 € (+20 %) : 3 600 €. Un an après, 15 600 € versés et placés à 120 € : 160 titres,
    # 19 200 €. L'année suivante, le titre baisse de 25 %, à 90 € : 14 400 €.
    LIGNES = [op("2023-01-02", "versement", montant="3000"), op("2023-01-02", "achat", "A.PA", "30", "100"),
              op("2024-01-02", "versement", montant="15600"), op("2024-01-02", "achat", "A.PA", "130", "120")]

    def test_gros_versement_juste_avant_une_baisse(self):
        jours = {f"{d:%Y-%m-%d}": 120 for d in pd.bdate_range("2023-07-03", "2024-12-31")}
        indice = {"2023-01-02": 200, **{j: 240 for j in jours}, "2025-01-01": 210}
        r = calculer(self.LIGNES, {"A.PA": cours({"2023-01-02": 100, **jours, "2025-01-01": 90})}, indice)
        self.assertEqual((r["debut"], r["fin"], r["jours"], r["messages"]), ("2023-01-02", "2025-01-01", 730, []))
        self.assertEqual((r["valeur_finale"], r["apports_nets"], r["resultat"]["total"]), (14400, 18600, -4200))
        # TWR : 1,20 × 0,75 − 1 = −10 %, quel que soit le montant versé avant la baisse ; √0,9 − 1 = −5,13 % par an
        self.assertAlmostEqual(r["twr_pct"], -10)
        self.assertAlmostEqual(r["twr_annuel_pct"], -5.1317, places=4)
        # TRI : 3 000 x² + 15 600 x = 14 400 → x = 0,8 (1 920 + 12 480), soit −20 % par an et 0,8² − 1 = −36 % en deux ans
        self.assertAlmostEqual(r["tri_annuel_pct"], -20)
        self.assertAlmostEqual(r["tri_pct"], -36)
        # Indice : 210 / 200 − 1 = +5 %. Mêmes versements : 3 000 / 200 + 15 600 / 240 = 80 parts, soit 16 800 €
        i = r["indice"]
        self.assertAlmostEqual(i["twr_pct"], 5)
        self.assertAlmostEqual(i["ecart_points"], -15)
        self.assertEqual((i["valeur_simulee"], i["ecart_eur"]), (16800, -2400))
        self.controle(r)

    def test_retrait_en_fin_de_journee(self):
        # 1 000 € → 1 100 € (+10 %), puis 660 € retirés ; 440 € → 484 € (+10 %) : TWR = 1,1² − 1 = 21 %
        lignes = [op("2026-01-05", "versement", montant="1000"), op("2026-01-05", "achat", "A.PA", "10", "100"),
                  op("2026-01-06", "vente", "A.PA", "6", "110"), op("2026-01-06", "retrait", montant="660")]
        r = calculer(lignes, {"A.PA": cours({"2026-01-05": 100, "2026-01-06": 110, "2026-01-07": 121})})
        self.assertEqual([round(v, 6) for v in r["courbe"]["twr"]], [0, 10, 21])
        self.assertEqual((r["valeur_finale"], r["apports_nets"]), (484, 340))
        self.controle(r)

    def test_pas_d_annualisation_avant_un_an(self):
        for jours, annuel in ((364, False), (365, True)):
            with self.subTest(jours=jours):
                fin = f"{date(2024, 1, 2) + timedelta(days=jours):%Y-%m-%d}"
                r = calculer([op("2024-01-02", "versement", montant="1000"), op("2024-01-02", "achat", "A.PA", "10", "100")],
                             {"A.PA": cours({"2024-01-02": 100, fin: 107})}, {"2024-01-02": 10, fin: 12})
                self.assertEqual((r["jours"], r["annualisable"]), (jours, annuel))
                # Un seul versement : TWR et TRI sont le même rendement
                for bloc, valeur in ((r, 7), (r["indice"], 20)):
                    self.assertAlmostEqual(bloc["twr_pct"], valeur)
                    self.assertAlmostEqual(bloc["tri_pct"], valeur)
                    for cle in ("twr_annuel_pct", "tri_annuel_pct"):
                        self.assertEqual(None if bloc[cle] is None else round(bloc[cle], 6), valeur if annuel else None)

    def test_taux_interne(self):
        j = [date(2024, 1, 1) + timedelta(days=100 * i) for i in range(3)]
        # 1 000 € placés, 500 € retirés à mi-parcours, 840 € à la fin : 1 000 x² − 500 x = 840 → x = 1,2, soit 1,2² − 1 = 44 %
        self.assertAlmostEqual(pr.taux_interne([(j[0], F(1000)), (j[1], F(-500))], F(840), j[2]), 0.44)
        self.assertEqual(pr.taux_interne([(j[0], F(1000))], F(0), j[2]), -1)  # tout est perdu
        self.assertAlmostEqual(pr.taux_interne([(j[0], F(1000))], F(1000), j[2]), 0)
        self.assertAlmostEqual(pr.taux_interne([(j[0], F(1000)), (j[1], F(-1100))], F(0), j[2]), 0.21)  # tout retiré à mi-parcours
        # −100 x² + 230 x = 132 → x = 1,1 ou 1,2 : deux taux conviennent, aucun n'est choisi
        self.assertIsNone(pr.taux_interne([(j[0], F(-100)), (j[1], F(230))], F(132), j[2]))
        self.assertIsNone(pr.taux_interne([], F(0), j[2]))
        self.assertIsNone(pr.taux_interne([(j[2], F(10))], F(10), j[2]))

    def test_versement_du_week_end(self):
        # Samedi 10/01 : la valeur de vendredi (1 100 €) est reportée, puis 1 100 € s'ajoutent ; lundi, +10 % sur la moitié
        r = calculer([op("2026-01-08", "versement", montant="1000"), op("2026-01-08", "achat", "A.PA", "10", "100"),
                      op("2026-01-10", "versement", montant="1100")],
                     {"A.PA": cours({"2026-01-08": 100, "2026-01-09": 110, "2026-01-12": 121})})
        self.assertEqual(r["courbe"]["valeurs"], [1000, 1100, 2200, 2310])
        self.assertEqual([round(v, 6) for v in r["courbe"]["twr"]], [0, 10, 10, 15.5])  # 1,1 × 1,05


class DecompositionTest(Base):
    def test_exemple_du_readme(self):
        # Prix de revient 105,50 € ; vente de 5 à 120 €, 3 € de frais : gain 597 − 527,50 = 69,50 €.
        # Il reste 15 titres à 130 € : 1 950 − 1 582,50 = 367,50 € de gain latent. Dividende 12 €, droits de garde 4 €.
        # Liquidités : 3 000 − 1 005 − 1 105 + 597 + 12 − 4 − 200 = 1 295 €. Valeur 3 245 €, apports 2 800 € : 445 €.
        lignes = [op("2026-01-05", "versement", montant="3000"), op("2026-01-05", "achat", "A.PA", "10", "100", "5"),
                  op("2026-01-06", "achat", "A.PA", "10", "110", "5"), op("2026-01-07", "vente", "A.PA", "5", "120", "3"),
                  op("2026-01-07", "dividende", "A.PA", montant="10"), op("2026-01-07", "dividende", "CASH", montant="2"),
                  op("2026-01-08", "frais", montant="4"), op("2026-01-08", "retrait", montant="200")]
        r = calculer(lignes, {"A.PA": cours({"2026-01-05": 100, "2026-01-06": 110, "2026-01-07": 120, "2026-01-08": 130})}, noms={"A.PA": "A"})
        self.assertEqual(r["resultat"], {"total": 445, "realise": 69.5, "latent": 367.5, "dividendes": 12, "frais_isoles": 4,
                                         "frais_transactions": 13, "ecart_controle": 0})
        self.assertEqual((r["valeur_finale"], r["apports_nets"], r["versements"], r["retraits"]), (3245, 2800, 3000, 200))
        self.assertEqual(r["lignes"], [{"ticker": "A.PA", "nom": "A", "detenue": True, "ventes": 1, "realise": 69.5, "latent": 367.5,
                                        "dividendes": 10, "frais": 0, "resultat": 447}])
        self.assertEqual(r["hors_lignes"], {"dividendes": 2, "frais": 4})  # 447 + 2 − 4 = 445
        self.controle(r)

    def test_controle_sur_des_journaux_au_hasard(self):
        jours = [f"{d:%Y-%m-%d}" for d in pd.bdate_range("2026-01-05", periods=60)]
        for graine in range(25):
            h = random.Random(graine)
            prix = {t: {j: round(h.uniform(3, 300), 3) for j in jours} for t in ("A.PA", "B.PA", "C.PA")}
            detenu = dict.fromkeys(prix, 0)
            lignes = [op(jours[0], "versement", montant="500000")]
            if graine % 2:  # reprise en cours de route
                lignes = [op(jours[0], "position_initiale", "CASH", "500000.37"), op(jours[3], "position_initiale", "C.PA", "7", "33.333")]
                detenu["C.PA"] = 7
            for j in sorted(h.choices(jours[4:], k=40)):
                t = h.choice(list(prix))
                n, type_ = h.randint(1, 40), h.choice(["achat", "vente", "dividende", "frais", "versement", "retrait"])
                if type_ == "vente" and detenu[t]:
                    n = min(n, detenu[t])
                    detenu[t] -= n
                    lignes.append(op(j, type_, t, str(n), str(prix[t][j]), "0.99"))
                elif type_ == "achat":
                    detenu[t] += n
                    lignes.append(op(j, type_, t, str(n), str(prix[t][j]), "1.37"))
                elif type_ in ("frais", "versement", "retrait"):
                    lignes.append(op(j, type_, montant=f"{h.uniform(1, 90):.2f}"))
                elif type_ == "dividende":
                    lignes.append(op(j, type_, h.choice([t, "CASH"]), montant=f"{h.uniform(1, 90):.2f}"))
            with self.subTest(graine=graine):
                r = calculer(lignes, {t: cours(p) for t, p in prix.items()}, prix["A.PA"])
                self.controle(r)
                self.assertEqual(r["messages"], [])
                self.assertAlmostEqual(sum(l["resultat"] for l in r["lignes"]) + r["hors_lignes"]["dividendes"] - r["hors_lignes"]["frais"],
                                       r["resultat"]["total"], delta=0.05)


class CoursReelsTest(Base):
    ACHAT = [op("2026-01-05", "versement", montant="1000"), op("2026-01-05", "achat", "A.PA", "10", "100")]
    JOURS = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]

    def test_dividende_compte_une_seule_fois(self):
        # Le titre perd 5 € le jour où 5 € par titre sont versés : ni gain ni perte
        r = calculer([*self.ACHAT, op("2026-01-06", "dividende", "A.PA", montant="50")],
                     {"A.PA": cours({"2026-01-05": 100, "2026-01-06": 95})})
        self.assertEqual((r["twr_pct"], r["valeur_finale"], r["resultat"]["latent"]), (0, 1000, -50))
        self.controle(r)

    def test_cours_demandes_a_yahoo_sans_ajustement_des_dividendes(self):
        titre = mock.Mock(fast_info=types.SimpleNamespace(currency="EUR"))
        titre.history.return_value = pd.DataFrame({"Close": [12.0, 13.0], "Adj Close": [11.0, 13.0], "Stock Splits": [0.0, 10.0]},
                                                  index=pd.DatetimeIndex(["2026-01-05", "2026-01-06"], tz="Europe/Paris"))
        with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=lambda _t: titre)}):
            c = rm.cours_non_ajustes("A.PA", date(2026, 1, 1))
            self.assertEqual(titre.history.call_args.kwargs, {"start": date(2026, 1, 1), "auto_adjust": False, "actions": True})
            self.assertEqual((list(c.clotures), list(c.avec_dividendes), c.divisions.to_dict()),
                             ([12, 13], [11, 13], {pd.Timestamp("2026-01-06"): 10}))
            titre.fast_info.currency = "USD"
            taux = pd.Series([1.25, 1.3], index=pd.DatetimeIndex(["2026-01-05", "2026-01-06"]))
            with mock.patch.object(rm, "telecharger_taux_fx", return_value=taux) as fx:
                self.assertEqual([round(v, 6) for v in rm.cours_non_ajustes("A", date(2026, 1, 1)).clotures], [9.6, 10])
            fx.assert_called_once_with(None, date(2026, 1, 1))
            titre.fast_info.currency = "GBp"
            with self.assertRaisesRegex(rm.DonneesIntrouvables, "Devise"):
                rm.cours_non_ajustes("A.L", date(2026, 1, 1))
            titre.history.return_value = pd.DataFrame()
            with self.assertRaises(rm.CoursIntrouvable):
                rm.cours_non_ajustes("A.PA", date(2026, 1, 1))

    # Division par 10 le 07/01 : 10 titres à 100 € deviennent 100 titres à 10 €. Yahoo donne 10 € sur tout l'historique.
    YAHOO = dict.fromkeys(JOURS, 10)

    def test_division_comptee_une_seule_fois(self):
        for jour in ("2026-01-07", "2026-01-06", "2026-01-09"):  # le courtier peut l'enregistrer un peu avant ou après Yahoo
            with self.subTest(jour=jour):
                r = calculer([*self.ACHAT, op(jour, "division", "A.PA", "10")], {"A.PA": cours(self.YAHOO, {"2026-01-07": 10})})
                self.assertEqual(r["courbe"]["valeurs"], [1000] * 5)
                self.assertEqual((r["twr_pct"], r["messages"]), (0, []))
                self.controle(r)

    def test_division_apres_la_vente(self):
        # Vendu le 06/01 : le journal ignore la division du 07/01, mais les cours de Yahoo en sont quand même ajustés
        r = calculer([*self.ACHAT, op("2026-01-06", "vente", "A.PA", "10", "100")], {"A.PA": cours(self.YAHOO, {"2026-01-07": 10})})
        self.assertEqual((r["courbe"]["valeurs"], r["messages"]), ([1000] * 5, []))

    def test_division_absente_du_journal(self):
        r = calculer(self.ACHAT, {"A.PA": cours(self.YAHOO, {"2026-01-07": 10})})
        self.assertEqual(r["courbe"]["valeurs"], [1000, 1000, None, None, None])
        self.assertIn("Yahoo signale une division le 07/01/2026, absente du journal", r["messages"][0])
        self.assertEqual((r["valeur_finale"], r["twr_pct"], r["tri_pct"], r["resultat"]["total"]), (None,) * 4)

    def test_division_inconnue_de_yahoo(self):
        r = calculer([*self.ACHAT, op("2026-01-07", "division", "A.PA", "5")], {"A.PA": cours(self.YAHOO)})
        self.assertEqual(r["courbe"]["valeurs"], [None, None, 500, 500, 500])
        self.assertIn("inconnue de Yahoo", r["messages"][0])
        self.assertIsNone(r["twr_pct"])
        # Division du jour, cours de la veille : l'ancien cours ne vaut pas pour les nouveaux titres
        r = calculer([*self.ACHAT, op("2026-01-12", "division", "A.PA", "5")], {"A.PA": cours(self.YAHOO)})
        self.assertIsNone(r["valeur_finale"])

    def test_position_initiale_et_division_le_meme_jour(self):
        lignes = [op("2026-01-07", "position_initiale", "CASH", "0"), op("2026-01-07", "position_initiale", "A.PA", "10", "80"),
                  op("2026-01-07", "division", "A.PA", "10")]
        r = calculer(lignes, {"A.PA": cours(self.YAHOO, {"2026-01-07": 10})})
        self.assertEqual((r["courbe"]["apports"], r["twr_pct"], r["resultat"]["total"]), ([1000] * 3, 0, 200))


class DonneesManquantesTest(Base):
    # B.PA, acheté 500 € et vendu 600 €, n'a aucun cours : valeur inconnue pendant sa détention
    LIGNES = [op("2026-01-05", "versement", montant="1000"), op("2026-01-06", "achat", "B.PA", "5", "100"),
              op("2026-01-08", "vente", "B.PA", "5", "120")]
    INDICE = {f"2026-01-{j:02d}": 100 for j in (5, 6, 7, 8, 9)}

    def test_ligne_vendue_sans_cours(self):
        r = calculer(self.LIGNES, {}, self.INDICE)
        self.assertEqual(r["courbe"]["valeurs"], [1000, None, None, 1100, 1100])
        self.assertEqual(r["messages"], ["B.PA : cours introuvable du 06/01/2026 au 07/01/2026. La valeur réelle du portefeuille est "
                                         "inconnue ces jours-là."])
        self.assertAlmostEqual(r["twr_pct"], 10)  # exact : aucun versement pendant le trou
        self.assertAlmostEqual(r["tri_pct"], 10)
        self.controle(r)

    def test_versement_pendant_le_trou(self):
        for jour in ("2026-01-06", "2026-01-07", "2026-01-08"):
            with self.subTest(jour=jour):
                r = calculer([*self.LIGNES, op(jour, "versement", montant="100")], {}, self.INDICE)
                self.assertIsNone(r["twr_pct"])
                self.assertTrue(any("TWR non calculable" in m for m in r["messages"]))
                self.assertIsNotNone(r["tri_pct"])  # il ne demande que les flux et la valeur finale
                self.controle(r)

    def test_ligne_detenue_sans_cours(self):
        r = calculer(self.LIGNES[:2], {}, self.INDICE)
        self.assertEqual((r["valeur_finale"], r["twr_pct"], r["tri_pct"]), (None,) * 3)
        self.assertEqual((r["resultat"]["total"], r["resultat"]["latent"], r["resultat"]["realise"]), (None, None, 0))
        self.assertEqual(r["indice"]["valeur_simulee"], 1000)

    def test_cours_trop_ancien(self):
        lignes = [op("2026-01-05", "versement", montant="1000"), op("2026-01-05", "achat", "B.PA", "5", "100")]
        r = calculer(lignes, {"B.PA": cours({"2026-01-05": 100})}, {"2026-01-05": 1, "2026-01-12": 1, "2026-01-13": 1})
        self.assertEqual(r["courbe"]["valeurs"], [1000, 1000, None])

    def test_versement_oublie(self):
        r = calculer([op("2026-01-05", "achat", "A.PA", "10", "100"), op("2026-01-06", "versement", montant="1000")],
                     {"A.PA": cours({"2026-01-05": 100, "2026-01-06": 110})}, {"2026-01-05": 1, "2026-01-06": 1})
        self.assertIn("Liquidités négatives le 05/01/2026", r["messages"][0])
        self.assertEqual((r["twr_pct"], r["tri_pct"], r["indice"]["valeur_simulee"]), (None,) * 3)
        self.assertEqual((r["courbe"]["valeurs"], r["resultat"]["total"]), ([None, 1100], 100))
        self.controle(r)

    def test_indice(self):
        titres = {"B.PA": cours(self.INDICE)}
        r = calculer(self.LIGNES, titres, {"2026-01-07": 1, "2026-01-08": 1})  # commence après le portefeuille
        self.assertIsNone(r["indice"])
        self.assertIn("comparaison impossible", r["messages"][0])
        # 1 000 € dans un indice qui perd 60 % : 400 €, un retrait de 500 € est impossible
        r = calculer([*self.LIGNES, op("2026-01-09", "retrait", montant="500")], titres, {**self.INDICE, "2026-01-09": 40})
        self.assertAlmostEqual(r["indice"]["twr_pct"], -60)
        self.assertIsNone(r["indice"]["valeur_simulee"])
        self.assertIn("Simulation dans l'indice impossible", r["messages"][0])


class PositionInitialeTest(Base):
    COURS = {"A.PA": cours({"2026-01-05": 100, "2026-01-06": 110, "2026-01-07": 121})}

    def test_reprise(self):
        # 10 titres achetés 60 €, qui en valent 100 le premier jour : 400 € déjà gagnés avant le suivi, absents du TWR et du TRI
        lignes = [op("2026-01-05", "position_initiale", "CASH", "0"), op("2026-01-05", "position_initiale", "A.PA", "10", "60")]
        r = calculer(lignes, self.COURS)
        self.assertAlmostEqual(r["twr_pct"], 21)
        self.assertAlmostEqual(r["tri_pct"], 21)
        self.assertEqual((r["resultat"]["total"], r["gain_avant_suivi"], r["apports_nets"]), (610, 400, 600))
        self.controle(r)
        r = calculer([lignes[0], {**lignes[1], "prix_unitaire": ""}], self.COURS)  # prix de revient inconnu
        self.assertAlmostEqual(r["twr_pct"], 21)
        self.assertEqual((r["resultat"]["total"], r["apports_nets"], r["gain_avant_suivi"]), (None,) * 3)
        self.assertIn("prix de revient", r["messages"][-1])

    def test_titre_repris_plus_tard_ou_vendu_le_jour_meme(self):
        # 1 000 € de liquidités ; le 06/01, 10 titres repris à leur cours de 110 €, puis +10 % : 2 100 → 2 210 €
        lignes = [op("2026-01-05", "position_initiale", "CASH", "1000"), op("2026-01-06", "position_initiale", "A.PA", "10", "60")]
        r = calculer(lignes, self.COURS)
        self.assertEqual(r["courbe"]["apports"], [1000, 2100, 2100])
        self.assertAlmostEqual(r["twr_pct"], (2210 / 2100 - 1) * 100, places=4)
        r = calculer([*lignes, op("2026-01-06", "vente", "A.PA", "10", "110")], self.COURS)
        self.assertEqual((r["twr_pct"], r["resultat"]["realise"]), (0, 500))
        self.controle(r)

    def test_operations_anterieures_au_solde_initial(self):
        # Avant le solde du 06/01, les liquidités sont inconnues : le suivi commence ce jour-là, sans les 10 € ni les 50 € d'avant
        lignes = [op("2026-01-02", "achat", "A.PA", "20", "90"), op("2026-01-05", "vente", "A.PA", "10", "91"),
                  op("2026-01-05", "dividende", "A.PA", montant="50"), op("2026-01-06", "position_initiale", "CASH", "500")]
        r = calculer(lignes, self.COURS)
        self.assertEqual((r["debut"], r["resultat"]["realise"], r["resultat"]["dividendes"]), ("2026-01-06", 0, 0))
        self.assertEqual((r["apports_nets"], r["valeur_finale"], r["resultat"]["total"]), (1400, 1710, 310))  # 500 + 10 × 90
        self.assertAlmostEqual(r["twr_pct"], (1710 / 1600 - 1) * 100)  # 500 + 10 × 110 au départ
        self.controle(r)

    def test_solde_inconnu(self):
        r = calculer([op("2026-01-05", "position_initiale", "A.PA", "10", "60")], self.COURS)
        self.assertEqual((r["valeur_finale"], r["twr_pct"], r["tri_pct"], r["resultat"]["total"]), (None, None, None, 610))
        self.assertIn("Solde de liquidités inconnu", r["messages"][0])


class AnalyserTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        p = mock.patch.multiple(config, TRANSACTIONS_CSV=d / "transactions.csv", POSITIONS_CSV=d / "positions.csv")
        p.start()
        self.addCleanup(p.stop)

    def ecrire(self, *lignes):
        config.TRANSACTIONS_CSV.write_text("\n".join([",".join(config.TRANSACTIONS_FIELDS), *lignes]) + "\n", encoding="utf-8")

    def test_sans_journal_rien_n_est_telecharge(self):
        with mock.patch.object(rm, "cours_non_ajustes") as reseau:
            self.assertIsNone(pr.analyser("CW8.PA", {}))
            self.ecrire()
            self.assertIsNone(pr.analyser("CW8.PA", {}))
            self.ecrire("2026-01-05,vente,A.PA,1,1,,,")
            self.assertIn("erreurs", pr.analyser("CW8.PA", {})["erreur"])
            config.TRANSACTIONS_CSV.write_text("a;b\n1;2\n", encoding="utf-8")
            self.assertIn("colonnes manquantes", pr.analyser("CW8.PA", {})["erreur"])
        reseau.assert_not_called()

    def test_lignes_vendues_telechargees(self):
        self.ecrire("2026-01-05,versement,,,,,1000,", "2026-01-05,achat,A.PA,1,100,,,", "2026-01-05,achat,B.PA,1,100,,,",
                    "2026-01-05,achat,C.L,1,100,,,", "2026-01-06,vente,B.PA,1,100,,,", "2026-01-07,vente,C.L,1,100,,,")
        demandes = []

        def reseau(ticker, debut):
            demandes.append((ticker, debut))
            if ticker == "B.PA":
                raise rm.CoursIntrouvable("B.PA")
            if ticker == "C.L":
                raise rm.DonneesIntrouvables("Devise non prise en charge pour 'C.L'.")
            return cours({"2026-01-05": 100, "2026-01-06": 100, "2026-01-07": 100})

        with mock.patch.object(rm, "cours_non_ajustes", reseau), self.assertLogs("dashboard.performance_reelle", "WARNING"):
            r = pr.analyser("CW8.PA", {"A.PA": "Alpha"})
        self.assertEqual(sorted(demandes), [(t, date(2025, 12, 6)) for t in ("A.PA", "B.PA", "C.L", "CW8.PA")])
        self.assertIn("Devise", r["messages"][0])
        self.assertIn("B.PA : cours introuvable le 05/01/2026", r["messages"][1])
        self.assertEqual((r["valeur_finale"], r["indice"]["nom"], r["lignes"][0]["nom"]), (1000, "CW8.PA", "Alpha"))
        self.assertEqual(r["journal_version"], tr.lire()[1])


if __name__ == "__main__":
    unittest.main()
