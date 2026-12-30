import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dashboard import config
from dashboard import data_loader as dl

FIXTURE = Path(__file__).parent / "fixtures" / "donnees_test.json"


def _donnees():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


class ChargementTest(unittest.TestCase):
    def test_fixture_valide(self):
        data, avertissements, _ = dl.charger_rapport(FIXTURE)
        self.assertEqual(data["date"], "2026-10-24")
        self.assertIsInstance(avertissements, list)

    def test_json_illisible(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "data_dashboard_2026-01-01.json"
            p.write_text("{pas du json", encoding="utf-8")
            with self.assertRaises(dl.RapportError) as cm:
                dl.charger_rapport(p)
            self.assertEqual(cm.exception.code, "illisible")

    def test_structure_invalide(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "data_dashboard_2026-01-01.json"
            p.write_text(json.dumps({"positions": []}), encoding="utf-8")
            with self.assertRaises(dl.RapportError) as cm:
                dl.charger_rapport(p)
            self.assertEqual(cm.exception.code, "invalide")

    def test_absent(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(dl.trouver_dernier_rapport_json(d))

    def test_dernier_rapport_selon_la_date_du_nom_pas_mtime(self):
        with tempfile.TemporaryDirectory() as d:
            dossier = Path(d) / "rapports"
            dossier.mkdir()
            ancien = dossier / "data_dashboard_2026-10-20.json"
            recent = dossier / "data_dashboard_2026-10-24.json"
            recent.write_text("{}")
            ancien.write_text("{}")  # modifié en dernier : mtime plus récent
            self.assertEqual(dl.trouver_dernier_rapport_json(d), recent)

    def test_avertissement_somme_incoherente(self):
        data = _donnees()
        data["metriques_globales"]["valeur_totale"] = 99999
        _, avertissements = dl.valider_donnees(data)
        self.assertTrue(any("diffère" in a for a in avertissements))


class CalculsTest(unittest.TestCase):
    def setUp(self):
        self.data = _donnees()
        self.pos = self.data["positions"]
        self.vt = self.data["metriques_globales"]["valeur_totale"]

    def test_indice_a_exposition_egale(self):
        def data(cours, cash=25.0, dates=None):
            return {"metriques_globales": {"valeur_totale": 100.0},
                    "positions": [{"ticker": "X", "valeur": 100.0 - cash}, {"ticker": "CASH", "valeur": cash}],
                    "courbe_nav": {"dates": dates or ["j"] * len(cours), "benchmark": {"nom": "CW8.PA", "valeurs": cours}}}
        r = dl.indice_exposition_egale(data([200.0, 220.0, 198.0]))  # +10 % puis -10 %, investi à 75 %
        self.assertEqual((r["nom"], r["part_investie_pct"]), ("CW8.PA", 75.0))
        self.assertEqual(r["valeurs"], [100.0, 107.5, round(107.5 * 0.925, 4)])
        self.assertEqual(dl.indice_exposition_egale(data([50.0, 60.0], cash=0.0))["valeurs"], [100.0, 120.0])  # l'indice
        self.assertEqual(dl.indice_exposition_egale(data([50.0, 60.0], cash=100.0))["valeurs"], [100.0, 100.0])
        # Jour sans cours : absent (jamais 0), sa variation est comptée au cours suivant
        self.assertEqual(dl.indice_exposition_egale(data([None, 100.0, None, 120.0]))["valeurs"], [None, 100.0, None, 115.0])
        for absent in ({}, data([100.0]), data([1.0, 2.0], dates=["j"]), {**data([1.0, 2.0]), "metriques_globales": {}}):
            self.assertIsNone(dl.indice_exposition_egale(absent))

    def test_seuils_du_rapport_completes_par_la_configuration(self):
        self.assertEqual(dl.seuils_alerte({}), dl.config.SEUILS_ALERTE)
        ancien = {"methodologie": {"seuils_alerte": {"surchauffe_pct": 20, "perte_pct": "abîmé"}}}  # sans correlation_forte
        self.assertEqual(dl.seuils_alerte(ancien), {**dl.config.SEUILS_ALERTE, "surchauffe_pct": 20})

    def test_surchauffe_toutes_les_lignes_triees(self):
        def ligne(ticker, surchauffe, valeur=100.0, type_="action"):
            return {"ticker": ticker, "nom": ticker, "type": type_, "valeur": valeur, "quantite": 1.0, "surchauffe": surchauffe}
        positions = [ligne("NEUVE", None), ligne("A", -4.0), ligne("B", 18.5), ligne("A", -4.0), ligne("ZERO", 0.0),
                     ligne("CASH", None, type_="Liquidités"), ligne("SOLDEE", 30.0, valeur=0.0)]
        self.assertEqual([(l["ticker"], l["surchauffe"]) for l in dl.classer_surchauffe(positions)],
                         [("B", 18.5), ("ZERO", 0.0), ("A", -4.0), ("NEUVE", None)])
        self.assertEqual(dl.classer_surchauffe([]), [])

    def test_core_satellite_valeur_attendue(self):
        core = {"EWLD.PA", "AEEM.PA"}
        attendu = round(sum(p["valeur"] for p in self.pos if p["ticker"] in core) / self.vt * 100, 1)
        with mock.patch.object(dl.config, "CORE_TICKERS", frozenset(core)):
            self.assertEqual(dl.calculer_core_satellite(self.pos, self.vt)["pct_core"], attendu)

    def test_core_ecart_en_points_et_non_detenus(self):
        def core(pct, tickers=("X",)):
            positions = [{"ticker": "X", "valeur": pct}, {"ticker": "Y", "valeur": 100.0 - pct}, {"ticker": "SOLDEE", "valeur": 0.0}]
            with mock.patch.multiple(dl.config, CORE_TICKERS=frozenset(tickers), CORE_CIBLE_MIN=45.0, CORE_CIBLE_MAX=55.0):
                return dl.calculer_core_satellite(positions, 100.0)
        for pct, ecart in ((40.0, -5.0), (45.0, 0.0), (50.0, 0.0), (55.0, 0.0), (58.5, 3.5)):
            with self.subTest(pct=pct):
                self.assertEqual(core(pct)["ecart_points"], ecart)
        self.assertEqual(core(50.0)["non_detenus"], [])
        self.assertEqual(core(50.0, ("X", "Z", "SOLDEE"))["non_detenus"], ["SOLDEE", "Z"])
        vide = dl.calculer_core_satellite([], 0)  # sans rapport : rien à signaler
        self.assertEqual((vide["ecart_points"], vide["non_detenus"]), (None, []))

    def test_core_facultatif(self):
        with mock.patch.object(dl.config, "CORE_TICKERS", frozenset()):  # ni part ni écart : « 45 points sous la cible » serait faux
            core = dl.calculer_core_satellite(self.pos, self.vt)
        self.assertEqual((core["pct_core"], core["ecart_points"], core["non_detenus"]), (None, None, []))

    def test_core_satellite_none_si_donnees_absentes(self):
        self.assertIsNone(dl.calculer_core_satellite([], 1000)["pct_core"])
        self.assertIsNone(dl.calculer_core_satellite(self.pos, 0)["pct_core"])
        self.assertIsNone(dl.calculer_core_satellite(self.pos, None)["pct_core"])

    def test_concentrations_hors_cash_sur_valeur_totale(self):
        actifs = sorted((p["valeur"] for p in self.pos if p["ticker"] != "CASH"), reverse=True)
        t3, t5 = dl.calculer_top_concentrations(self.pos, self.vt)
        self.assertEqual(t3, round(sum(actifs[:3]) / self.vt * 100, 1))
        self.assertEqual(t5, round(sum(actifs[:5]) / self.vt * 100, 1))
        self.assertEqual(dl.calculer_poids_max(self.pos, self.vt), round(actifs[0] / self.vt * 100, 1))
        self.assertEqual(dl.calculer_top_concentrations([], self.vt), (None, None))
        self.assertEqual(dl.calculer_top_concentrations(self.pos, 0), (None, None))

    def test_lots_agreges_dans_les_concentrations(self):
        pos = [{"ticker": "A", "valeur": 100}, {"ticker": "A", "valeur": 100},
               {"ticker": "B", "valeur": 100}, {"ticker": "CASH", "valeur": 700}]
        self.assertEqual(dl.calculer_poids_max(pos, 1000), 20.0)

    def test_beta_renormalise_et_couverture(self):
        pos = [{"ticker": "A", "valeur": 600, "beta": 1.0},
               {"ticker": "B", "valeur": 200, "beta": 2.0},
               {"ticker": "C", "valeur": 200, "beta": None},
               {"ticker": "CASH", "valeur": 500, "beta": 0.0}]
        beta, couverture = dl.calculer_beta_pondere(pos)
        self.assertEqual(beta, 1.25)          # (600*1 + 200*2) / 800
        self.assertEqual(couverture, 80.0)    # 800 / 1000 investis
        self.assertEqual(dl.calculer_beta_pondere([{"ticker": "A", "valeur": 10}]), (None, None))
        profil = dl.calculer_profil_risque({"positions": pos, "metriques_globales": {"valeur_totale": 1500}})
        self.assertEqual((profil["beta"], profil["beta_total"]), (1.25, 0.83))  # 1,25 x 1000 / 1500 (liquidités à 0)
        self.assertIsNone(dl.calculer_profil_risque({"positions": pos})["beta_total"])

    def test_correlation_moyenne(self):
        self.assertEqual(dl.calculer_correlation_moyenne([[1, 0.2, None], [0.2, 1, 0.4], [None, 0.4, 1]]), 0.3)
        self.assertIsNone(dl.calculer_correlation_moyenne([[1]]))
        self.assertIsNone(dl.calculer_correlation_moyenne([[1, None], [None, 1]]))

    def test_profil_risque_valeurs_absentes(self):
        profil = dl.calculer_profil_risque({"metriques_globales": {}, "positions": []})
        self.assertTrue(all(v is None for v in profil.values()))


class TreemapTest(unittest.TestCase):
    def test_treemap_fixture(self):
        data = _donnees()
        items = dl.construire_treemap(data["positions"], data["metriques_globales"]["valeur_totale"], 800, 310)
        self.assertTrue(all(i["full_ticker"] != "CASH" for i in items))
        valeurs = [i["valeur"] for i in items]
        self.assertEqual(valeurs, sorted(valeurs, reverse=True))
        surface = sum(i["rect"]["dx"] * i["rect"]["dy"] for i in items) / 100
        attendu = sum(valeurs) / sum(valeurs) * 100  # tout l'espace est occupé
        self.assertAlmostEqual(surface, attendu, delta=0.05)

    def test_collision_de_noms_courts(self):
        pos = [{"ticker": "GLE.PA", "valeur": 100}, {"ticker": "GLE.MI", "valeur": 50}, {"ticker": "RMS.PA", "valeur": 30}]
        noms = {i["full_ticker"]: i["ticker"] for i in dl.construire_treemap(pos, 180)}
        self.assertEqual(noms["GLE.PA"], "GLE.PA")
        self.assertEqual(noms["RMS.PA"], "RMS")

    def test_dimensions_invalides_utilisent_le_defaut(self):
        pos = [{"ticker": "A", "valeur": 1}, {"ticker": "B", "valeur": 1}]
        self.assertEqual(len(dl.construire_treemap(pos, 2, 0, None)), 2)
        self.assertEqual(dl.construire_treemap([], 100), [])

    def test_performance_des_lots_reunis_ou_inconnue(self):
        pos = [{"ticker": "A.PA", "valeur": 120, "quantite": 1, "prix_achat": 100, "performance_pct": 20},
               {"ticker": "A.PA", "valeur": 290, "quantite": 3, "prix_achat": 100, "performance_pct": -10 / 3},
               {"ticker": "B.PA", "valeur": 50}]
        perf = {i["full_ticker"]: i["performance_pct"] for i in dl.construire_treemap(pos, 460)}
        self.assertEqual(perf, {"A.PA": 2.5, "B.PA": None})  # B : couleur neutre, jamais 0 %


class LibellesTest(unittest.TestCase):
    def test_aucun_tiret_bas_a_l_affichage(self):
        for valeur in config.SECTEURS_AUTORISES + config.ZONES_AUTORISEES + ["Valeur_Inconnue"]:
            self.assertNotIn("_", config.libelle(valeur))
        self.assertEqual(config.libelle("Marches_Emergents"), "Marchés émergents")

    def test_les_valeurs_du_csv_ne_changent_pas(self):
        self.assertTrue({"Marches_Emergents"} <= set(config.ZONES_AUTORISEES))
        self.assertTrue({"Energie", "Sante", "Multi_Sectoriel", "Technologie", "Immobilier"} <= set(config.SECTEURS_AUTORISES))


class TendanceVarTest(unittest.TestCase):
    def test_historique_et_precedente(self):
        with tempfile.TemporaryDirectory() as d:
            hist = Path(d) / "historique_var.json"
            hist.write_text(json.dumps({"2026-10-10": 0.9, "2026-10-17": 1.2}))
            data = {"date": "2026-10-24", "metriques_globales": {"var_95_portefeuille": 1.01}}
            actuelle, prec = dl.extraire_tendance_var(data, d, hist)
            self.assertEqual((actuelle, prec), (1.01, 1.2))
            self.assertEqual(json.loads(hist.read_text())["2026-10-24"], 1.01)
            # relancer le même rapport ne change rien : la précédente reste celle d'avant
            self.assertEqual(dl.extraire_tendance_var(data, d, hist), (1.01, 1.2))

    def test_plusieurs_rapports_le_meme_jour_ne_s_ecrasent_pas(self):
        with tempfile.TemporaryDirectory() as d:
            hist = Path(d) / "historique_var.json"
            matin = {"date": "2026-10-24", "genere_le": "2026-10-24T09:00:00", "metriques_globales": {"var_95_portefeuille": 1.00}}
            soir = {"date": "2026-10-24", "genere_le": "2026-10-24T18:30:00", "metriques_globales": {"var_95_portefeuille": 1.20}}
            dl.extraire_tendance_var(matin, d, hist)
            self.assertEqual(dl.extraire_tendance_var(soir, d, hist), (1.20, None))  # aucun rapport d'un autre jour
            self.assertEqual(len(json.loads(hist.read_text())), 2)
            lendemain = {"date": "2026-10-25", "genere_le": "2026-10-25T09:00:00", "metriques_globales": {"var_95_portefeuille": 1.10}}
            self.assertEqual(dl.extraire_tendance_var(lendemain, d, hist), (1.10, 1.20))  # le dernier de la veille

    def test_dernier_rapport_avec_horodatage_dans_le_nom(self):
        with tempfile.TemporaryDirectory() as d:
            dossier = Path(d) / "rapports"
            dossier.mkdir()
            for nom in ("data_dashboard_2026-10-24.json", "data_dashboard_2026-10-24_093000.json", "data_dashboard_2026-10-24_183000.json"):
                (dossier / nom).write_text("{}")
            self.assertEqual(dl.trouver_dernier_rapport_json(d).name, "data_dashboard_2026-10-24_183000.json")

    def test_amorcage_depuis_markdown_virgule_decimale(self):
        with tempfile.TemporaryDirectory() as d:
            arch = Path(d) / "archives"
            arch.mkdir()
            (arch / "rapport_2026-10-10.md").write_text("VaR 95% Portefeuille Global : 0,85 %")
            (arch / "rapport_2026-10-17.md").write_text("VaR 95% Portefeuille Global : -1.10 %")
            data = {"date": "2026-10-24", "metriques_globales": {"var_95_portefeuille": 1.01}}
            actuelle, prec = dl.extraire_tendance_var(data, d, Path(d) / "h.json")
            self.assertEqual(prec, 0.85)  # md[-2] : le dernier md correspond au rapport courant

    def test_aucune_source(self):
        with tempfile.TemporaryDirectory() as d:
            data = {"date": "2026-10-24", "metriques_globales": {}}
            self.assertEqual(dl.extraire_tendance_var(data, d, Path(d) / "h.json"), (None, None))


if __name__ == "__main__":
    unittest.main()
