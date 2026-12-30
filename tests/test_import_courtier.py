# -*- coding: utf-8 -*-
"""Tests hors réseau de dashboard/import_courtier.py : lecture de l'export, frais déduits, doublons, tickers. Données fictives."""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from dashboard import import_courtier as ic
from dashboard import transactions as tr

ENTETE = '"Date opération";"Date valeur";Opération;Valeur;"Code ISIN";Montant;Quantité;Cours\n'
JOUR = date(2026, 12, 24)
TICKERS = {"XX1": "A.PA", "XX2": "B.PA"}


def export(*lignes, encodage="utf-8-sig"):
    return (ENTETE + "".join(l + "\n" for l in lignes)).encode(encodage)


def vente(jour="22/12/2026", montant="995.00", quantite="10", cours="100,0000 €", isin="XX1", type_="VENTE COMPTANT"):
    return f'{jour};24/12/2026;"{type_}";SOCIETE;{isin};{montant};{quantite};"{cours}"'


def journal(date_, type_, ticker="A.PA", quantite="", prix="", frais="", montant=""):
    return {"date": date_, "type": type_, "ticker": ticker, "quantite": quantite, "prix_unitaire": prix, "frais": frais,
            "montant": montant, "note": ""}


class LectureTest(unittest.TestCase):
    def test_vente_et_coupon(self):
        coupon, v = ic.lire_export(export(vente(), '08/12/2026;10/12/2026;COUPONS;"SOCIETE";XX1;23.00;46;"0,0000 €"'))
        self.assertEqual(v["ligne"], {"date": "2026-12-22", "type": "vente", "ticker": "", "quantite": "10", "prix_unitaire": "100",
                                      "frais": "5", "montant": "995", "note": "SOCIETE"})
        self.assertEqual((coupon["ligne"]["type"], coupon["ligne"]["montant"], coupon["ligne"]["quantite"]), ("dividende", "23", ""))
        self.assertEqual((v["probleme"], coupon["probleme"]), (None, None))

    def test_achat_quel_que_soit_le_signe(self):
        for montant in ("1005.00", "-1005.00"):
            ligne = ic.lire_export(export(vente(montant=montant, type_="ACHAT COMPTANT")))[0]["ligne"]
            self.assertEqual((ligne["type"], ligne["frais"], ligne["montant"]), ("achat", "5", "1005"))

    def test_ordre_chronologique_y_compris_le_meme_jour(self):
        lignes = [vente("22/12/2026", quantite="3"), vente("21/12/2026", quantite="2"), vente("21/12/2026", quantite="1")]
        for contenu in (lignes, [lignes[2], lignes[1], lignes[0]]):
            self.assertEqual([o["ligne"]["quantite"] for o in ic.lire_export(export(*contenu))], ["1", "2", "3"])

    def test_jamais_devine(self):
        for ligne, fragment in ((vente(type_="REGUL TVA"), "« REGUL TVA » non reconnu"), (vente("22 déc. 2026"), "illisible"),
                                (vente(montant="-5"), "inattendu"), (vente(montant="x"), "inattendu"), (vente(quantite=""), "Quantité")):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, ic.lire_export(export(ligne))[0]["probleme"])

    def test_formats_de_nombres_et_encodage(self):
        o = ic.lire_export(export(vente(montant="12 340,50", quantite="100", cours="124,0000 €"), encodage="cp1252"))[0]
        self.assertEqual((o["ligne"]["montant"], o["ligne"]["frais"]), ("12340.5", "59.5"))
        self.assertIn("élevés (300,00 €)", ic.lire_export(export(vente(montant="700")))[0]["a_verifier"])

    def test_mauvais_fichier(self):
        for contenu, fragment in ((b"name;isin;quantity;buyingPrice\n", "liste vos positions"), (b"a;b\n1;2\n", "Colonnes manquantes"),
                                  (b"", "Colonnes manquantes"), (export(), "aucune opération"), (b"x" * (ic.TAILLE_MAX + 1), "volumineux")):
            with self.subTest(fragment=fragment), self.assertRaisesRegex(ic.ExportIllisible, fragment):
                ic.lire_export(contenu)


class AutresCourtiersTest(unittest.TestCase):
    """En-têtes réels de chaque courtier, opérations inventées."""
    FORTUNEO = "libellé;Opération;Place;Date;Qté;Prix d'éxé;Montant brut;Courtage/Prélèvement;Montant net;Devise;\r\n"
    TRADE_REPUBLIC = ('"datetime","date","account_type","category","type","asset_class","name","symbol","shares","price","amount","fee","tax",'
                      '"currency","original_amount","original_currency","fx_rate","description","transaction_id"\n')
    DEGIRO = ("Date,Time,Product,ISIN,Reference exchange,Venue,Quantity,Price,,Local value,,Value EUR,Exchange rate,AutoFX Fee,"
              "Transaction and/or third party fees EUR,Total EUR,Order ID\n")
    SIMPLE = "Date,Type,Nom,ISIN,Quantité,Prix,Frais,Montant\n"

    def _champs(self, o, *champs):
        self.assertIsNone(o["probleme"])
        return tuple(o["ligne"][c] for c in champs)

    def _probleme(self, contenu, fragment):
        self.assertIn(fragment, ic.lire_export(contenu.encode())[0]["probleme"])

    def test_fortuneo_sans_isin(self):
        contenu = (self.FORTUNEO + "FONDS  EXEMPLE;Vente Comptant;Euronext Paris;14/10/2026;12.0;10.5;126.0;-1.95;124.05;EUR;\r\n"
                   "FONDS  EXEMPLE;Achat Comptant;Euronext Paris;03/09/2026;20.0;6.02;-120.4;0.0;-120.4;EUR;\r\n").encode("iso-8859-1")
        achat, vente_ = ic.lire_export(contenu)
        self.assertEqual(self._champs(achat, "date", "type", "quantite", "prix_unitaire", "frais", "montant"),
                         ("2026-09-03", "achat", "20", "6.02", "", "120.4"))
        self.assertEqual(self._champs(vente_, "type", "frais", "montant"), ("vente", "1.95", "124.05"))
        self.assertEqual((achat["isin"], achat["nom"]), ("FONDS EXEMPLE", "FONDS EXEMPLE"))
        # Le ticker donné pour le nom est retrouvé, comme pour un ISIN
        tickers = ic.normaliser_tickers({achat["isin"]: "a.pa"})
        self.assertEqual([r["statut"] for r in ic.classer([achat], [], tickers, aujourdhui=JOUR)], ["nouvelle"])

    def _tr(self, type_, titres, prix, montant, frais="", impot="", devise="EUR"):
        return (f'"2026-04-08T14:01:09.111Z","2026-04-08","DEFAULT","X","{type_}","STOCK","Exemple","XX1","{titres}","{prix}","{montant}",'
                f'"{frais}","{impot}","{devise}","","","","x","1"\n')

    def test_trade_republic(self):
        """Montant sans les frais, qui sont à part et négatifs."""
        contenu = self.TRADE_REPUBLIC + self._tr("BUY", "2.5000000000", "100.0000000000", "-250.00", "-1.00")
        self.assertEqual(self._champs(ic.lire_export(contenu.encode())[0], "date", "quantite", "prix_unitaire", "frais", "montant"),
                         ("2026-04-08", "2.5", "100", "1", "251"))
        vente_ = ic.lire_export((self.TRADE_REPUBLIC + self._tr("SELL", "-0.5", "100.0", "50.00", "-0.99")).encode())[0]
        self.assertEqual(self._champs(vente_, "type", "quantite", "frais", "montant"), ("vente", "0.5", "0.99", "49.01"))
        coupon = ic.lire_export((self.TRADE_REPUBLIC + self._tr("DIVIDEND", "10.0", "", "4.560000", "", "-0.680000")).encode())[0]
        self.assertEqual(self._champs(coupon, "type", "quantite", "montant"), ("dividende", "", "3.88"))
        for ligne, fragment in ((self._tr("CARD_TRANSACTION", "", "", "-12.75"), "non reconnu"), (self._tr("DIVIDEND", "1", "", "-0.01"), "inattendu"),
                                (self._tr("BUY", "1", "10", "-10", devise="USD"), "Montant en USD"), (self._tr("BUY", "1", "10", ""), "inattendu"),
                                (self._tr("BUY", "1", "10", "-10", frais="?"), "Frais « ? » illisible")):
            with self.subTest(fragment=fragment):
                self._probleme(self.TRADE_REPUBLIC + ligne, fragment)
        taxee = ic.lire_export((self.TRADE_REPUBLIC + self._tr("SELL", "-10", "100", "1000", "-1", "-5")).encode())[0]
        self.assertIn("Impôt retenu", taxee["a_verifier"])
        self.assertEqual(self._champs(taxee, "montant", "frais"), ("994", "6"))

    def test_degiro(self):
        """Ni type ni devise nommée : le signe de la quantité et la colonne sans titre les donnent."""
        contenu = self.DEGIRO + ('11-06-2026,10:00,Exemple,XX1,EPA,XPAR,-5,"20,00",EUR,"100,00",EUR,"100,00",,"0,00","-1,00","99,00",abc-2\n'
                                 '10-06-2026,10:00,Exemple,XX1,EPA,XPAR,10,"1.020,50",EUR,"-10.205,00",EUR,"-10.205,00",,"0,00","-3,00","-10.208,00",abc-1\n')
        achat, vente_ = ic.lire_export(contenu.encode())
        self.assertEqual(self._champs(achat, "date", "type", "quantite", "prix_unitaire", "frais", "montant"),
                         ("2026-06-10", "achat", "10", "1020.5", "3", "10208"))
        self.assertEqual(self._champs(vente_, "type", "quantite", "frais", "montant"), ("vente", "5", "1", "99"))
        # Cours en dollars : prix en euros déduit de la contre-valeur
        dollars = ic.lire_export((self.DEGIRO + '10-06-2026,10:00,Exemple,XX1,NDQ,XNAS,4,"110,00",USD,"-440,00",USD,"-400,00","1,1","-1,00","-2,00","-403,00",abc\n')
                                 .encode())[0]
        self.assertEqual(self._champs(dollars, "prix_unitaire", "frais", "montant"), ("100", "3", "403"))
        division = '10-06-2026,00:00,Exemple,XX1,EPA,,20,"30,00",EUR,"-600,00",EUR,"-600,00",,"0,00",,"-600,00",\n'
        self._probleme(self.DEGIRO + division, "sans numéro d'ordre")

    def test_fichier_prepare_a_la_main(self):
        lignes = '2026-01-05,Achat,Exemple,XX1,10,"100,00","5,00",{}\n'
        for montant in ('"1 005,00"', '"1000,00"', '"1,005.00"', "-1005.00"):  # frais compris ou non : quantité × prix tranche
            with self.subTest(montant=montant):
                o = ic.lire_export((self.SIMPLE + lignes.format(montant)).encode())[0]
                self.assertEqual(self._champs(o, "frais", "montant"), ("5", "1005"))
                self.assertIsNone(o["a_verifier"])
        o = ic.lire_export((self.SIMPLE + lignes.format('"1001,00"')).encode())[0]
        self.assertIn("différents de ceux de l'export (5,00 €)", o["a_verifier"])
        # Titre avant les en-têtes, tabulations
        contenu = "Compte 123\n\n" + self.SIMPLE + "05/01/2026,Dividende,Exemple,XX1,,,,12.5\n"
        self.assertEqual(self._champs(ic.lire_export(contenu.replace(",", "\t").encode())[0], "type", "montant"), ("dividende", "12.5"))

    def test_refus(self):
        sans_type = "Date,Nom,ISIN,Quantité,Prix,Montant\n05/01/2026,Exemple,XX1,10,100,1000\n"
        americain = self.SIMPLE + "03/04/2026,Achat,E,XX1,1,10,,10\n03/25/2026,Achat,E,XX1,1,10,,10\n"
        for contenu, fragment in ((sans_type, "le type d'opération"), (americain, "format américain"), ("PK\x03\x04", "archive ZIP")):
            with self.subTest(fragment=fragment), self.assertRaisesRegex(ic.ExportIllisible, fragment):
                ic.lire_export(contenu.encode())

    def test_chaque_ligne_lue_passe_les_controles_du_journal(self):
        contenus = [self.FORTUNEO + "E;Achat Comptant;P;03/09/2026;3;6.0215;-18.06;0.0;-18.06;EUR;\n",
                    self.TRADE_REPUBLIC + self._tr("BUY", "1.2345678900", "97.4200000000", "-120.27", "-1.00"),
                    self.DEGIRO + '10-06-2026,10:00,E,XX1,NDQ,XNAS,7,"110,00",USD,"-770,00",USD,"-701,37","1,0978","-1,75","-2,00","-705,12",abc\n']
        for contenu in contenus:
            o = ic.lire_export(contenu.encode())[0]
            self.assertEqual(ic.classer([o], [], {o["isin"]: "A.PA"}, aujourdhui=JOUR)[0]["statut"], "nouvelle", o)


class ClassementTest(unittest.TestCase):
    def _statuts(self, lignes_export, lignes_journal=(), tickers=TICKERS, **options):
        valides, _, erreurs = tr.verifier(list(lignes_journal), aujourdhui=JOUR)
        self.assertEqual(erreurs, [])
        return [r["statut"] for r in ic.classer(ic.lire_export(export(*lignes_export)), valides, tickers, aujourdhui=JOUR, **options)]

    ACHAT = journal("2026-01-01", "achat", quantite="50", prix="80")

    def test_doublons_comptes_un_par_un(self):
        deja = journal("2026-12-22", "vente", quantite="10", prix="100", frais="5")  # saisie sans montant
        self.assertEqual(self._statuts([vente()], [self.ACHAT]), ["nouvelle"])
        self.assertEqual(self._statuts([vente()], [self.ACHAT, deja]), ["doublon"])
        self.assertEqual(self._statuts([vente(), vente()], [self.ACHAT, deja]), ["doublon", "nouvelle"])

    def test_reimporter_le_meme_export_ne_donne_que_des_doublons(self):
        contenu = [vente(), vente(), vente("08/12/2026", "23", "46", "0,0000 €", type_="COUPONS")]
        importees = [r["ligne"] for r in ic.classer(ic.lire_export(export(*contenu)), [], TICKERS, aujourdhui=JOUR)]
        self.assertEqual(self._statuts(contenu, [self.ACHAT, *importees]), ["doublon"] * 3)

    def test_semblable_a_verifier(self):
        sans_frais = journal("2026-12-22", "vente", quantite="10", prix="100")
        date_valeur = journal("2026-12-24", "vente", quantite="10", prix="100", frais="5")
        for proche in (sans_frais, date_valeur):
            self.assertEqual(self._statuts([vente()], [self.ACHAT, proche]), ["a_verifier"])
        # Autre quantité un autre jour, ou trop loin : opération nouvelle
        for autre in (journal("2026-12-21", "vente", quantite="3", prix="100"), journal("2026-12-10", "vente", quantite="10", prix="100")):
            self.assertEqual(self._statuts([vente()], [self.ACHAT, autre]), ["nouvelle"])
        # Le doublon exact l'emporte, quel que soit l'ordre
        self.assertEqual(self._statuts([vente(), vente(montant="990")], [self.ACHAT, date_valeur | {"date": "2026-12-22"}]), ["nouvelle", "doublon"])

    def test_autres_statuts(self):
        self.assertEqual(self._statuts([vente()], tickers={}), ["sans_ticker"])
        self.assertEqual(self._statuts([vente(type_="AUTRE")]), ["erreur"])
        self.assertEqual(self._statuts([vente()], cryptos={"A.PA"}), ["erreur"])
        self.assertEqual(self._statuts([vente(montant="700")]), ["a_verifier"])
        initiale = journal("2026-12-23", "position_initiale", quantite="5", prix="90")
        self.assertEqual(self._statuts([vente(), vente("08/12/2026", "5", "1", "0,0000 €", type_="COUPONS")], [initiale]), ["nouvelle", "incluse"])


class CorrespondancesTest(unittest.TestCase):
    def test_aller_retour(self):
        with tempfile.TemporaryDirectory() as tmp:
            f, s = Path(tmp) / "correspondances_isin.json", Path(tmp) / "s"
            self.assertEqual(ic.lire_correspondances(f), {})
            ic.enregistrer_correspondances({"xx1": " a.pa ", "XX2": ""}, f, s)
            self.assertEqual(ic.lire_correspondances(f), {"XX1": "A.PA"})
            self.assertFalse(s.exists())
            ic.enregistrer_correspondances({"XX2": "B.PA"}, f, s)
            self.assertEqual(ic.lire_correspondances(f), {"XX1": "A.PA", "XX2": "B.PA"})
            self.assertEqual(len(list(s.iterdir())), 1)
            f.write_text("{", encoding="utf-8")
            with self.assertLogs("dashboard.import"):
                self.assertEqual(ic.lire_correspondances(f), {})


if __name__ == "__main__":
    unittest.main()
