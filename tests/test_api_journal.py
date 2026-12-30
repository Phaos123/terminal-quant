# -*- coding: utf-8 -*-
"""DashboardAPI et transactions.csv : version connue, conflit, et positions.csv jamais modifié."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dashboard import config

POSITIONS = "ticker,nom,type,quantite,prix_achat,secteur,zone_geo,a_verifier\nA.PA,A,action,2,5,Luxe,France,non\n" \
            "TOKEN,T,crypto,1,5,Crypto,Monde,non\nCASH,L,Liquidités,10,1,Cash,Cash,non\n"
ACHAT = {"date": "2024-01-02", "type": "achat", "ticker": "A.PA", "quantite": "2", "prix_unitaire": "5", "frais": "", "montant": "", "note": ""}


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class ApiJournalTest(unittest.TestCase):
    def setUp(self):
        from dashboard import app
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        p = mock.patch.multiple(config, POSITIONS_CSV=d / "positions.csv", TRANSACTIONS_CSV=d / "transactions.csv", BACKUPS_DIR=d / "s",
                                CORRESPONDANCES_FILE=d / "correspondances_isin.json")
        p.start()
        self.addCleanup(p.stop)
        config.POSITIONS_CSV.write_text(POSITIONS, encoding="utf-8")
        self.api = app.DashboardAPI()

    def tearDown(self):
        self.assertEqual(config.POSITIONS_CSV.read_text(encoding="utf-8"), POSITIONS)

    def test_enregistrer(self):
        self.assertTrue(self.api.save_journal([ACHAT])["conflit"])  # jamais lu
        self.assertEqual(self.api.get_journal()["lignes"], [])
        res = self.api.save_journal([ACHAT])
        self.assertTrue(res["success"])
        self.assertEqual([x["ticker"] for x in res["journal"]["rapprochement"]], ["A.PA", "CASH"])
        self.assertEqual(res["journal"]["flux"], [-10.0])
        self.assertEqual(self.api.get_journal()["version"], res["version"])
        self.assertEqual(res["journal"]["version"], res["version"])
        self.assertIn("cryptos", self.api.save_journal([{**ACHAT, "ticker": "TOKEN"}])["error"])
        with config.TRANSACTIONS_CSV.open("a", encoding="utf-8") as f:
            f.write("2024-01-03,versement,,,,,5,\n")
        self.assertTrue(self.api.save_journal([ACHAT])["conflit"])
        self.assertEqual(len(self.api.get_journal()["lignes"]), 2)

    def test_journal_illisible(self):
        config.TRANSACTIONS_CSV.write_text("a;b\n1;2\n", encoding="utf-8")
        journal = self.api.get_journal()
        self.assertTrue(journal["illisible"])
        self.assertIn("colonnes manquantes", journal["erreur"])
        self.assertFalse(self.api.save_journal([ACHAT])["success"])
        self.assertEqual(config.TRANSACTIONS_CSV.read_text(encoding="utf-8"), "a;b\n1;2\n")

    def _import(self):
        export = config.BACKUPS_DIR.parent / "export.csv"
        export.write_text("Date opération;Opération;Valeur;Code ISIN;Montant;Quantité;Cours\n"
                          "05/02/2024;VENTE COMPTANT;A;XX1;11.94;2;6,0000 €\n", encoding="utf-8")
        fenetre = mock.Mock()
        fenetre.create_file_dialog.return_value = (str(export),)
        with mock.patch("dashboard.app.webview.windows", [fenetre]):
            return self.api.open_import()

    def test_importer(self):
        self.api.get_journal()
        self.api.save_journal([ACHAT])
        res = self._import()
        self.assertEqual((res["success"], res["tickers"]), (True, {}))
        self.assertEqual(self.api.prepare_import(res["operations"], {})["lignes"][0]["statut"], "sans_ticker")
        apercu = self.api.prepare_import(res["operations"], {"XX1": "a.pa"})
        self.assertEqual((apercu["lignes"][0]["statut"], apercu["blocage"]), ("nouvelle", None))
        self.assertEqual(len(self.api.get_journal()["lignes"]), 1)  # l'aperçu n'écrit rien
        fait = self.api.save_import([apercu["lignes"][0]["ligne"]], {"XX1": "a.pa"})
        self.assertEqual((fait["success"], fait["journal"]["bilan"]["gain_realise"]), (True, 1.94))
        res = self._import()
        self.assertEqual(res["tickers"], {"XX1": "A.PA"})
        self.assertEqual(self.api.prepare_import(res["operations"], res["tickers"])["lignes"][0]["statut"], "doublon")

    def test_import_impossible(self):
        self.api.get_journal()
        res = self._import()
        apercu = self.api.prepare_import(res["operations"], {"XX1": "A.PA"})
        self.assertIn("supérieure à la quantité détenue", apercu["blocage"])  # achat absent de l'export
        self.assertFalse(self.api.save_import([apercu["lignes"][0]["ligne"]], {"XX1": "A.PA"})["success"])
        self.assertFalse(config.TRANSACTIONS_CSV.exists() or config.CORRESPONDANCES_FILE.exists())
        config.TRANSACTIONS_CSV.write_text("date,type,ticker,quantite,prix_unitaire,frais,montant,note\n?,achat,,,,,,\n", encoding="utf-8")
        self.assertIn("Corrigez d'abord", self.api.prepare_import(res["operations"], {})["error"])
        with mock.patch("dashboard.app.webview.windows", [mock.Mock(**{"create_file_dialog.return_value": None})]):
            self.assertTrue(self.api.open_import()["annule"])

    def test_reprise_sans_ecriture(self):
        lignes = self.api.get_positions_initiales("2024-01-01")["lignes"]
        self.assertEqual([l["ticker"] for l in lignes], ["A.PA", "CASH"])
        self.assertFalse(config.TRANSACTIONS_CSV.exists())

    def test_positions_illisibles(self):
        with mock.patch.object(config, "POSITIONS_CSV", Path(config.POSITIONS_CSV.parent, "p2.csv")):
            config.POSITIONS_CSV.write_text(POSITIONS.replace(",2,5", ",deux,5"), encoding="utf-8")
            self.api.get_journal()
            journal = self.api.save_journal([ACHAT])["journal"]
            self.assertIsNone(journal["rapprochement"])
            self.assertIn("quantité", journal["erreur_positions"])
            self.assertFalse(self.api.get_positions_initiales("2024-01-01")["success"])


if __name__ == "__main__":
    unittest.main()
