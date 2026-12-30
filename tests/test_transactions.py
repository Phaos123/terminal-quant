# -*- coding: utf-8 -*-
"""Tests hors réseau de dashboard/transactions.py : validation, prix de revient, gains, liquidités, fichier, rapprochement."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from dashboard import positions_csv as pcsv
from dashboard import transactions as tr

JOUR = date(2026, 12, 24)


def op(jour, type_, ticker="", quantite="", prix="", frais="", montant="", note=""):
    return {"date": jour, "type": type_, "ticker": ticker, "quantite": quantite, "prix_unitaire": prix, "frais": frais,
            "montant": montant, "note": note}


def pos(ticker, quantite, prix, type_="action", secteur=""):
    return {"ticker": ticker, "nom": ticker, "type": type_, "quantite": quantite, "prix_achat": prix, "secteur": secteur}


class Base(unittest.TestCase):
    def verifier(self, *lignes, **options):
        return tr.verifier(list(lignes), aujourdhui=JOUR, **options)

    def bilan(self, *lignes):
        _, bilan, erreurs = self.verifier(*lignes)
        self.assertEqual(erreurs, [])
        return bilan

    def refus(self, fragment, *lignes, indice=None):
        _, bilan, erreurs = self.verifier(*lignes)
        self.assertIsNone(bilan)
        self.assertIn(fragment, tr.texte_erreurs(erreurs))
        if indice is not None:
            self.assertEqual(erreurs[0]["ligne"], indice)


class ValidationTest(Base):
    def test_normalisation(self):
        lignes, _, erreurs = self.verifier(op(" 2024-1-5 ", "Achat", "aaa.pa", "1 234,50", "10,0", "0", note=" a \n b "))
        self.assertEqual(erreurs, [])
        self.assertEqual(lignes[0], op("2024-01-05", "achat", "AAA.PA", "1234.5", "10", "0", note="a b"))

    def test_messages(self):
        cas = [
            ("date manquante", op("", "versement", montant="1")),
            ("format attendu", op("05/01/2024", "versement", montant="1")),
            ("format attendu", op("2024-02-30", "versement", montant="1")),
            ("dans le futur", op("2026-12-25", "versement", montant="1")),
            ("vérifiez l'année", op("0024-01-01", "versement", montant="1")),
            ("type manquant", op("2024-01-01", "")),
            ("type « swap » inconnu", op("2024-01-01", "swap")),
            ("ticker manquant", op("2024-01-01", "achat", "", "1", "1")),
            ("quantité manquante", op("2024-01-01", "achat", "A.PA", "", "1")),
            ("prix unitaire manquant", op("2024-01-01", "achat", "A.PA", "1")),
            ("supérieur à 0", op("2024-01-01", "achat", "A.PA", "1", "0")),
            ("supérieur à 0", op("2024-01-01", "achat", "A.PA", "-1", "5")),
            ("supérieur à 0", op("2024-01-01", "versement", montant="0")),
            ("supérieur à 0", op("2024-01-01", "versement", montant="nan")),
            ("positif ou nul", op("2024-01-01", "achat", "A.PA", "1", "5", "abc")),
            ("frais à laisser vide", op("2024-01-01", "dividende", "A.PA", montant="5", frais="1")),
            ("ticker à laisser vide", op("2024-01-01", "versement", "A.PA", montant="5")),
            ("montant à laisser vide", op("2024-01-01", "position_initiale", "A.PA", "1", "5", montant="5")),
            ("rapport de division", op("2024-01-01", "division", "A.PA", "1")),
            ("rapport de division", op("2024-01-01", "division", "A.PA", "1/0")),
            ("rapport de division", op("2024-01-01", "division", "A.PA", "1/2/3")),
            ("cryptos sont exclues", op("2024-01-01", "achat", "BTC-EUR", "1", "5")),
            ("« versement » ou « retrait »", op("2024-01-01", "achat", "CASH", "1", "1")),
            ("solde en quantité", op("2024-01-01", "position_initiale", "CASH", "100", "2")),
        ]
        for fragment, ligne in cas:
            with self.subTest(fragment=fragment, ligne=ligne):
                self.refus(fragment, ligne)

    def test_toutes_les_erreurs_et_leur_ligne(self):
        lignes = [op("2024-01-01", "versement", montant="100"), op("x", "achat", "A.PA", "", "5"), op("2024-01-01", "swap")]
        erreurs = self.verifier(*lignes)[2]
        self.assertEqual([e["ligne"] for e in erreurs], [1, 1, 2])
        texte = tr.texte_erreurs(erreurs, avec_numero=True)
        self.assertIn("Ligne 2, achat A.PA du x : ", texte)
        self.assertTrue(tr.texte_erreurs(erreurs, maximum=1).endswith("…"))

    def test_crypto_reconnue_par_positions(self):
        _, _, erreurs = self.verifier(op("2024-01-01", "achat", "TOKEN", "1", "5"), cryptos={"TOKEN"})
        self.assertIn("cryptos", erreurs[0]["message"])

    def test_format_invalide(self):
        for rows in (None, "x", [1]):
            with self.subTest(rows=rows):
                self.assertIn("format de données", tr.texte_erreurs(tr.verifier(rows)[2]))

    def test_montant_fait_foi_a_l_arrondi_du_prix_pres(self):
        # Prix moyen arrondi par le courtier : 300 × 33,33 = 9 999,00, mais 10 000,00 débités
        b = self.bilan(op("2024-01-01", "achat", "A.PA", "300", "33.33", "0", "10000"))
        self.assertEqual(b["positions"]["A.PA"]["cout"], 10000)
        self.refus("incohérent", op("2024-01-01", "achat", "A.PA", "300", "33.33", "0", "10002"))
        self.refus("incohérent", op("2024-01-01", "achat", "A.PA", "10", "100", "5", "1000"))  # frais oubliés
        self.refus("frais supérieurs", op("2024-01-01", "achat", "A.PA", "1", "5"), op("2024-01-02", "vente", "A.PA", "1", "5", "6"))


class CalculTest(Base):
    def test_exemple_du_readme(self):
        lignes = [op("2024-01-02", "achat", "A.PA", "10", "100", "5"), op("2024-02-01", "achat", "A.PA", "10", "110", "5")]
        a = self.bilan(*lignes)["positions"]["A.PA"]
        self.assertEqual((a["quantite"], a["prix_revient"], a["prix_revient_hors_frais"]), (20, 105.5, 105))
        lignes.append(op("2024-03-01", "vente", "A.PA", "5", "120", "3"))
        b = self.bilan(*lignes)
        self.assertEqual((b["gain_realise"], b["positions"]["A.PA"]["prix_revient"]), (69.5, 105.5))  # une vente ne le change pas
        self.assertEqual(b["ventes"], [{"ligne": 2, "date": "2024-03-01", "ticker": "A.PA", "quantite": 5, "montant_net": 597,
                                        "prix_revient": 105.5, "gain": 69.5}])
        lignes.append(op("2024-04-01", "division", "A.PA", "2"))
        a = self.bilan(*lignes)["positions"]["A.PA"]
        self.assertEqual((a["quantite"], a["prix_revient"], a["cout"]), (30, 52.75, 1582.5))

    def test_vente_totale_puis_rachat(self):
        lignes = [op("2024-01-02", "achat", "A.PA", "3", "33.33", "1"), op("2024-02-01", "vente", "A.PA", "3", "30", "1")]
        a = self.bilan(*lignes)["positions"]["A.PA"]
        self.assertEqual((a["quantite"], a["prix_revient"], a["cout"], a["gain_realise"]), (0, None, None, -11.99))
        a = self.bilan(*lignes, op("2024-03-01", "achat", "A.PA", "2", "50", "2"))["positions"]["A.PA"]
        self.assertEqual((a["quantite"], a["prix_revient"], a["gain_realise"]), (2, 51, -11.99))  # repart de zéro

    def test_ventes_partielles_sans_reste_d_arrondi(self):
        lignes = [op("2024-01-02", "achat", "A.PA", "0.3", "7", "0.1")] + [op("2024-02-01", "vente", "A.PA", "0.1", "7")] * 3
        b = self.bilan(*lignes)
        self.assertEqual((b["positions"]["A.PA"]["quantite"], b["gain_realise"]), (0, -0.1))

    def test_vente_superieure_a_la_quantite(self):
        achat, vente = op("2024-01-02", "achat", "A.PA", "10", "5"), op("2024-02-01", "vente", "A.PA", "10.5", "6")
        self.refus("supérieure à la quantité détenue ce jour-là (10)", achat, vente, indice=1)
        self.refus("(0)", vente)
        # Un achat postérieur ne compte pas ; l'indice est celui de la ligne reçue, avant le tri
        self.refus("supérieure", op("2024-03-01", "achat", "A.PA", "1", "5"), vente, achat, indice=1)

    def test_divisions(self):
        achat = op("2024-01-02", "achat", "A.PA", "25", "10")
        for rapport, quantite, prix in (("5", 125, 2), ("1/10", 2.5, 100), ("11/10", 27.5, 9.090909), ("0,5", 12.5, 20)):
            with self.subTest(rapport=rapport):
                a = self.bilan(achat, op("2024-02-01", "division", "A.PA", rapport))["positions"]["A.PA"]
                self.assertEqual((a["quantite"], a["prix_revient"], a["cout"]), (quantite, prix, 250))
        # 10 titres pour 3 : la quantité affichée peut être vendue en entier
        b = self.bilan(op("2024-01-02", "achat", "A.PA", "10", "3"), op("2024-02-01", "division", "A.PA", "1/3"),
                       op("2024-02-02", "vente", "A.PA", "3.333333", "9"))
        self.assertEqual(b["positions"]["A.PA"]["quantite"], 0)
        self.refus("aucun titre détenu", op("2024-02-01", "division", "A.PA", "2"), achat | {"date": "2024-03-01"})

    def test_frais_et_dividendes_hors_du_prix_de_revient(self):
        b = self.bilan(op("2024-01-01", "versement", montant="1000"), op("2024-01-02", "achat", "A.PA", "10", "50", "2"),
                       op("2024-02-01", "dividende", "A.PA", montant="12.5"), op("2024-02-02", "frais", "A.PA", montant="3"),
                       op("2024-02-03", "frais", montant="4"), op("2024-02-04", "dividende", "CASH", montant="1.25"),
                       op("2024-02-05", "retrait", montant="100"))
        a = b["positions"]["A.PA"]
        self.assertEqual((a["prix_revient"], a["dividendes"], a["frais"]), (50.2, 12.5, 3))
        self.assertEqual((b["dividendes"], b["frais"], b["versements"], b["retraits"]), (13.75, 7, 1000, 100))
        self.assertEqual(b["solde"], 1000 - 502 + 12.5 - 3 - 4 + 1.25 - 100)
        self.assertEqual((b["gain_realise"], b["avertissements"]), (0, []))

    def test_vente_a_zero(self):  # titre radié
        self.assertEqual(self.bilan(op("2024-01-02", "achat", "A.PA", "2", "5"), op("2024-02-01", "vente", "A.PA", "2", "0"))["gain_realise"], -10)


class OrdreTest(Base):
    def test_meme_jour_ordre_du_fichier(self):
        debut = op("2024-01-01", "achat", "A.PA", "10", "100")
        achat, vente = op("2024-01-05", "achat", "A.PA", "10", "120"), op("2024-01-05", "vente", "A.PA", "10", "130")
        self.assertEqual(self.bilan(debut, achat, vente)["gain_realise"], 200)
        self.assertEqual(self.bilan(debut, vente, achat)["gain_realise"], 300)
        self.refus("supérieure", vente, achat)  # vendu avant d'avoir acheté

    def test_position_initiale_puis_division_avant_le_reste(self):
        vente = op("2024-01-05", "vente", "A.PA", "20", "6")
        lignes, b, _ = self.verifier(vente, op("2024-01-05", "division", "A.PA", "2"),
                                     op("2024-01-05", "position_initiale", "A.PA", "10", "10"))
        self.assertEqual([l["type"] for l in lignes], ["position_initiale", "division", "vente"])
        self.assertEqual(b["gain_realise"], 20)

    def test_lignes_rangees_par_date(self):
        lignes, b, _ = self.verifier(op("2024-03-01", "vente", "A.PA", "1", "9"), op("2024-01-01", "achat", "A.PA", "1", "5"))
        self.assertEqual([l["date"] for l in lignes], ["2024-01-01", "2024-03-01"])
        self.assertEqual((b["ventes"][0]["ligne"], b["gain_realise"]), (1, 4))


class HistoriqueIncompletTest(Base):
    INITIALE = op("2024-06-01", "position_initiale", "A.PA", "10", "20")

    def test_reprise_avec_prix(self):
        b = self.bilan(self.INITIALE, op("2024-06-02", "vente", "A.PA", "4", "25", "1"))
        self.assertEqual((b["gain_realise"], b["positions"]["A.PA"]["prix_revient"]), (19, 20))
        self.assertIsNone(b["solde"])  # titres repris sans leur solde
        self.assertIn("position initiale « CASH »", b["avertissements"][0])

    def test_reprise_sans_prix(self):
        initiale = self.INITIALE | {"prix_unitaire": ""}
        vente = op("2024-06-02", "vente", "A.PA", "4", "25")
        b = self.bilan(initiale, op("2024-06-01", "achat", "A.PA", "1", "20"), vente)
        a = b["positions"]["A.PA"]
        self.assertEqual((a["prix_revient"], a["cout"], a["gain_realise"], b["gain_realise"]), (None,) * 4)
        self.assertEqual((a["quantite"], b["ventes_sans_gain"], b["ventes"][0]["gain"]), (7, 1, None))
        # Tout vendu puis racheté : le prix redevient connu, le gain partiel est signalé
        b = self.bilan(initiale, vente | {"quantite": "10"}, op("2024-07-01", "achat", "A.PA", "2", "30"),
                       op("2024-08-01", "vente", "A.PA", "1", "35"))
        self.assertEqual((b["positions"]["A.PA"]["prix_revient"], b["gain_realise"], b["ventes_sans_gain"]), (30, 5, 1))

    def test_operation_avant_la_position_initiale(self):
        self.refus("antérieure à la position initiale", self.INITIALE, op("2024-05-01", "achat", "A.PA", "1", "5"), indice=1)
        self.refus("une seule position initiale", self.INITIALE, self.INITIALE | {"date": "2024-07-01"}, indice=1)
        self.refus("une seule position initiale", self.INITIALE, self.INITIALE)

    def test_solde_repris(self):
        cash = op("2024-06-01", "position_initiale", "CASH", "500")
        lignes = [op("2024-01-01", "achat", "B.PA", "1", "50"), self.INITIALE, op("2024-06-01", "versement", montant="100"), cash,
                  op("2024-06-02", "retrait", montant="30")]
        b = self.bilan(*lignes)
        self.assertEqual((b["solde"], b["avertissements"]), (570, []))  # l'achat antérieur est déjà dans le solde
        self.refus("une seule position initiale", *lignes, cash)
        self.refus("une seule position initiale", *lignes, cash | {"date": "2024-07-01"})

    def test_solde_negatif_signale_en_fin_de_journee(self):
        achat, versement = op("2024-01-01", "achat", "A.PA", "1", "50"), op("2024-01-01", "versement", montant="50")
        self.assertEqual(self.bilan(achat, versement)["avertissements"], [])
        b = self.bilan(achat, versement | {"date": "2024-01-02"})
        self.assertIn("négatives le 01/01/2024 (−50,00 €)", b["avertissements"][0])

    def test_dividende_d_un_titre_inconnu(self):
        b = self.bilan(op("2024-01-01", "dividende", "AAA.PA", montant="5"))
        self.assertIn("AAA.PA", b["avertissements"][0])

    def test_etat_a_une_date(self):
        lignes = self.verifier(op("2024-01-01", "versement", montant="1000"), op("2024-02-01", "achat", "B.PA", "10", "10"),
                               op("2024-03-01", "vente", "B.PA", "4", "12"), op("2024-04-01", "division", "B.PA", "2"))[0]
        for jour, quantite, solde in ((date(2023, 12, 31), 0, None), (date(2024, 1, 31), 0, 1000), (date(2024, 2, 1), 10, 900),
                                      (date(2024, 3, 1), 6, 948), (None, 12, 948)):
            with self.subTest(jour=jour):
                b = tr.calculer(lignes, jour)
                self.assertEqual((b["positions"]["B.PA"]["quantite"], b["solde"]), (quantite, solde))
        # Avant une position initiale : inconnu, et non 0
        lignes = self.verifier(self.INITIALE, op("2024-06-01", "position_initiale", "CASH", "0"))[0]
        b = tr.calculer(lignes, date(2024, 5, 31))
        self.assertEqual((b["positions"]["A.PA"]["quantite"], b["solde"]), (None, None))
        self.assertEqual(tr.calculer(lignes)["solde"], 0)


class RapprochementTest(Base):
    def _rapprocher(self, lignes, positions):
        return {r["ticker"]: r for r in tr.rapprocher(self.bilan(*lignes), positions)}

    def test_ecarts(self):
        lignes = [op("2024-01-01", "versement", montant="5000"), op("2024-01-02", "achat", "OK.PA", "3", "33.33", montant="100"),
                  op("2024-01-02", "achat", "QTE.PA", "10", "10"), op("2024-01-02", "achat", "PRIX.PA", "10", "10"),
                  op("2024-01-02", "achat", "FRAIS.PA", "10", "10", "5"), op("2024-01-02", "achat", "J.PA", "1", "10"),
                  op("2024-01-02", "achat", "VENDU.PA", "1", "10"), op("2024-01-03", "vente", "VENDU.PA", "1", "10")]
        r = self._rapprocher(lignes, [pos("OK.PA", "1", "33.33"), pos("OK.PA", "2", "33.33"), pos("QTE.PA", "12", "10"),
                                      pos("PRIX.PA", "10", "11"), pos("FRAIS.PA", "10", "10"), pos("P.PA", "2", "7"),
                                      pos("BTC-EUR", "1", "5", "crypto"), pos("CASH", "4000", "1", "Liquidités")])
        self.assertEqual({t: x["ecarts"] for t, x in r.items()},
                         {"OK.PA": [], "QTE.PA": ["quantite"], "PRIX.PA": ["prix"], "FRAIS.PA": ["prix"], "J.PA": ["quantite"],
                          "P.PA": ["quantite"], "CASH": ["quantite"]})
        self.assertEqual(list(r)[-1], "CASH")
        self.assertEqual((r["QTE.PA"]["ecart_quantite"], r["PRIX.PA"]["ecart_prix"]), (-2, -1))
        self.assertEqual([t for t, x in r.items() if x["frais_expliquent"]], ["FRAIS.PA"])
        self.assertEqual((r["J.PA"]["absent_de_positions"], r["P.PA"]["absent_du_journal"]), (True, True))
        self.assertEqual(r["CASH"]["quantite_journal"], 5000 - 100 - 100 - 100 - 105 - 10)

    def test_valeur_inconnue_jamais_comparee(self):
        r = self._rapprocher([op("2024-01-01", "position_initiale", "A.PA", "1")], [pos("A.PA", "1", "5"), pos("CASH", "10", "1")])
        self.assertEqual([(x["ecarts"], x["ecart_prix"]) for x in r.values()], [([], None), ([], None)])
        self.assertIsNone(r["CASH"]["quantite_journal"])

    def test_reprise_de_positions_csv_sans_ecart(self):
        positions = [pos("A.PA", "1", "10"), pos("A.PA", "2", "11"), pos("B.PA", "4", ""), pos("CASH", "12.34", "1", "Liquidités"),
                     pos("ETH-EUR", "1", "5", "crypto")]
        lignes = tr.lignes_initiales(positions, "2024-01-01")
        self.assertEqual([l["ticker"] for l in lignes], ["A.PA", "B.PA", "CASH"])
        self.assertEqual([x["ecarts"] for x in self._rapprocher(lignes, positions).values()], [[], [], []])

    def test_etat_pour_l_interface(self):
        achat = op("2024-01-01", "achat", "A.PA", "1", "5")
        self.assertIsNone(tr.etat([], [])["rapprochement"])
        self.assertIsNone(tr.etat([achat], None)["rapprochement"])  # positions.csv illisible
        self.assertEqual(len(tr.etat([achat], [])["rapprochement"]), 2)
        e = tr.etat([achat | {"date": "?"}], [])
        self.assertEqual((e["bilan"], e["rapprochement"]), (None, None))
        self.assertIn("Ligne 1, achat A.PA", e["erreur"])


class FichierTest(unittest.TestCase):
    ACHAT, VENTE = op("2024-01-01", "achat", "A.PA", "2", "5"), op("2024-02-01", "vente", "A.PA", "1", "6")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f, self.s = Path(tmp.name) / "transactions.csv", Path(tmp.name) / "sauvegardes"

    def _enregistrer(self, *lignes, version=None):
        return tr.enregistrer(list(lignes), version_attendue=version, chemin=self.f, dossier_sauvegardes=self.s)

    def test_aller_retour_et_copie_prealable(self):
        lignes, version = tr.lire(self.f)
        self.assertEqual(lignes, [])
        res = self._enregistrer(self.VENTE, self.ACHAT, version=version)
        self.assertTrue(res["success"])
        self.assertEqual(tr.lire(self.f), ([self.ACHAT, self.VENTE], res["version"]))  # rangées par date
        self.assertTrue(self._enregistrer(self.ACHAT, self.VENTE, version=res["version"])["unchanged"])
        self.assertFalse(self.s.exists())
        self.assertTrue(self._enregistrer(self.ACHAT, version=res["version"])["success"])
        self.assertEqual(len(list(self.s.glob("transactions_*.csv"))), 1)

    def test_refus_sans_ecriture(self):
        version = self._enregistrer(self.ACHAT, self.VENTE)["version"]
        avant = self.f.read_bytes()
        res = self._enregistrer(self.VENTE, version=version)  # supprimer l'achat rendrait la vente impossible
        self.assertFalse(res["success"])
        self.assertEqual(res["erreurs"][0]["ligne"], 0)
        self.assertIn("Vente A.PA du 01/02/2024", res["error"])
        self.assertTrue(self._enregistrer(self.ACHAT, version="autre")["conflit"])
        with mock.patch.object(pcsv, "sauvegarder_copie", side_effect=OSError("disque plein")):
            self.assertIn("rien n'a été modifié", self._enregistrer(self.ACHAT, version=version)["error"])
        self.assertEqual(self.f.read_bytes(), avant)

    def test_fichier_inutilisable_jamais_ecrase(self):
        for contenu, fragment in ((b"date;type;ticker\n", "point"), (b"date,type\n", "colonnes manquantes"), (b"\xe9,\n", "UTF-8"),
                                  ((",".join(op("", "")) + "\n2024-01-01,versement,,,,,12,50,x\n").encode(), "trop de colonnes")):
            with self.subTest(fragment=fragment):
                self.f.write_bytes(contenu)
                with self.assertLogs("dashboard.csv") if b"\xe9" in contenu else mock.MagicMock(), \
                        self.assertRaisesRegex(pcsv.PositionsIllisibles, fragment):
                    tr.lire(self.f)
                with self.assertLogs("dashboard.csv") if b"\xe9" in contenu else mock.MagicMock():
                    self.assertIn(fragment, self._enregistrer(self.ACHAT)["error"])
                self.assertEqual(self.f.read_bytes(), contenu)

    def test_colonnes_inconnues_conservees(self):
        self.f.write_text("date,type,ticker,quantite,prix_unitaire,frais,montant,note,ref\n2024-01-01,versement,,,,,5,,R1\n", encoding="utf-8")
        lignes, version = tr.lire(self.f)
        self.assertTrue(self._enregistrer(*lignes, self.ACHAT, version=version)["success"])
        self.assertEqual([l["ref"] for l in tr.lire(self.f)[0]], ["R1", ""])


if __name__ == "__main__":
    unittest.main()
