import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from dashboard import actualites as ac
from dashboard import data_loader as dl
from dashboard import dividendes as dv

AUJ = date(2026, 10, 30)


class DividendesTest(unittest.TestCase):
    def test_versements_12m(self):
        serie = [(date(2025, 10, 1), 1.0), (date(2026, 3, 1), 1.5), (date(2026, 9, 1), 1.6), (date(2026, 11, 1), 9.0), (date(2026, 5, 1), -2)]
        total, nb, dernier = dv.versements_12m(serie, AUJ)
        self.assertEqual((round(total, 2), nb, dernier), (3.1, 2, "2026-09-01"))  # hors fenêtre / futur / négatif ignorés

    def test_calcul_statuts_et_lots(self):
        data = {"GTT.PA": [(date(2026, 3, 1), 1.0), (date(2026, 9, 1), 1.0)], "MEUD.PA": []}

        def fetch(t):
            if t == "ERR.PA":
                raise RuntimeError("réseau")
            return data[t]

        pos = [{"ticker": "GTT.PA", "nom": "Gaztransport", "quantite": 10, "prix_achat": 40, "prix_actuel": 50, "valeur": 500},
               {"ticker": "GTT.PA", "nom": "Gaztransport", "quantite": 30, "prix_achat": 60, "prix_actuel": 50, "valeur": 1500},
               {"ticker": "MEUD.PA", "nom": "ETF", "quantite": 5, "prix_achat": 100, "prix_actuel": 100, "valeur": 500},
               {"ticker": "ERR.PA", "nom": "Erreur", "quantite": 1, "prix_achat": 10, "prix_actuel": 10, "valeur": 500},
               {"ticker": "CASH", "nom": "Cash", "quantite": 1, "prix_achat": 1, "prix_actuel": 1, "valeur": 1000}]
        r = dv.calculer_dividendes(pos, 3000.0, fetch, AUJ)
        par = {l["ticker"]: l for l in r["lignes"]}
        self.assertNotIn("CASH", par)
        tte = par["GTT.PA"]
        self.assertEqual(tte["statut"], "verse")
        self.assertEqual(tte["revenu_annuel_eur"], 80.0)             # 2 € x 40 actions (lots regroupés)
        self.assertEqual(tte["yoc_pct"], round(2 / 55 * 100, 2))     # prix d'achat moyen pondéré
        self.assertEqual(par["MEUD.PA"]["statut"], "aucun")
        self.assertEqual(par["MEUD.PA"]["revenu_annuel_eur"], 0.0)
        self.assertEqual(par["ERR.PA"]["statut"], "indisponible")
        self.assertIsNone(par["ERR.PA"]["revenu_annuel_eur"])        # inconnu != 0
        self.assertEqual(r["revenu_annuel_eur"], 80.0)
        self.assertEqual(r["couverture_pct"], round(2500 / 3000 * 100, 1))



class ActualitesTest(unittest.TestCase):
    ANCIEN = {"title": "  Gaztransport  relève son dividende ", "publisher": "Reuters", "link": "https://exemple.fr/a", "providerPublishTime": 1761800000}
    RECENT = {"content": {"title": "GLE résultats", "pubDate": "2026-10-29T08:30:00Z", "summary": "TEXTE LONG À NE PAS GARDER",
                          "provider": {"displayName": "Les Echos"}, "canonicalUrl": {"url": "https://exemple.fr/b"}}}

    def test_les_deux_formats_sans_resume(self):
        a, b = ac.analyser_yfinance(self.ANCIEN), ac.analyser_yfinance(self.RECENT)
        self.assertEqual((a["titre"], a["source"]), ("Gaztransport relève son dividende", "Reuters"))
        self.assertEqual((b["titre"], b["source"], b["url"]), ("GLE résultats", "Les Echos", "https://exemple.fr/b"))
        self.assertNotIn("summary", b)
        self.assertTrue(b["date"].startswith("2026-10-29T08:30"))

    def test_rejette_liens_dangereux_ou_incomplets(self):
        self.assertIsNone(ac.analyser_yfinance({"title": "x", "link": "javascript:alert(1)"}))
        self.assertIsNone(ac.analyser_yfinance({"link": "https://a.fr"}))
        self.assertIsNone(ac.analyser_yfinance("n'importe quoi"))

    def test_agregation_dedoublonnage_et_erreurs_isolees(self):
        def fetch(t, n):
            if t == "KO.PA":
                raise RuntimeError("timeout")
            return [self.ANCIEN, self.RECENT] if t == "A.PA" else [self.ANCIEN]
        r = ac.recuperer_actualites(["A.PA", "B.PA", "KO.PA", "CASH"], fetch=fetch)
        self.assertEqual(len(r["items"]), 2)                          # même lien = une seule dépêche
        liee = next(i for i in r["items"] if i["url"].endswith("/a"))
        self.assertEqual(sorted(liee["tickers"]), ["A.PA", "B.PA"])
        self.assertEqual(len(r["erreurs"]), 1)
        self.assertEqual(r["items"][0]["url"], "https://exemple.fr/b")  # tri : la plus récente d'abord


class HistoriqueTest(unittest.TestCase):
    def _rapport(self, d, nom, valeur, sharpe):
        (d / "rapports").mkdir(exist_ok=True)
        (d / "rapports" / nom).write_text(json.dumps({
            "date": nom[15:25], "genere_le": nom[15:25] + "T" + (nom[26:28] + ":" + nom[28:30] + ":" + nom[30:32] if len(nom) > 30 else "00:00:00"),
            "metriques_globales": {"valeur_totale": valeur, "sharpe_portefeuille": sharpe, "var_95_portefeuille": 1.0},
            "positions": [{"ticker": "A"}, {"ticker": "CASH"}], "dividendes": {"revenu_annuel_eur": 100.0}}))

    def test_index_leger_incremental_et_survit_a_la_suppression(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            self._rapport(d, "data_dashboard_2026-10-20_090000.json", 20000, 0.5)
            self._rapport(d, "data_dashboard_2026-10-24_180000.json", 21000, 0.9)
            h = dl.charger_historique_rapports(d)
            self.assertEqual([x["valeur_totale"] for x in h], [20000, 21000])
            self.assertEqual(h[0]["nb_positions"], 1)
            self.assertEqual(h[1]["revenu_dividendes"], 100.0)
            idx = d / "rapports" / "historique_rapports.json"
            self.assertLess(idx.stat().st_size, 2000)
            # un nouveau rapport s'ajoute ; l'ancien JSON supprimé reste dans l'historique
            self._rapport(d, "data_dashboard_2026-10-28_100000.json", 22000, 1.1)
            (d / "rapports" / "data_dashboard_2026-10-20_090000.json").unlink()
            h = dl.charger_historique_rapports(d)
            self.assertEqual([x["valeur_totale"] for x in h], [20000, 21000, 22000])

    def test_dossier_vide(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "rapports").mkdir()
            self.assertEqual(dl.charger_historique_rapports(t), [])


if __name__ == "__main__":
    unittest.main()
