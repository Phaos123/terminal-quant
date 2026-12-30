# -*- coding: utf-8 -*-
"""Tests hors réseau de outils/apercu.py : API simulée complète, données fictives, vraies données jamais touchées."""
import importlib.util
import json
import re
import tempfile
import unicodedata
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from dashboard import alertes, config, import_courtier, previsions, reequilibrage
from outils import apercu


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class ApercuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chemins = {n: v for n, v in vars(config).items() if isinstance(v, Path)}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "MARKETAUX_API_KEY", "CLE-SECRETE"), \
                mock.patch.object(apercu.logging.lastResort, "level", 100):  # avertissements attendus (ligne sans cours)
            cls.html = apercu.generer_apercu(Path(tmp) / "apercu.html").read_text(encoding="utf-8")
        cls.donnees = json.loads(re.search(r"const D = (\{.*\});\n", cls.html).group(1))

    def test_toutes_les_methodes_de_l_api_sont_simulees(self):
        from dashboard import app
        reelles = {n for n in dir(app.DashboardAPI) if not n.startswith("_")}
        simulees = set(re.findall(r"^    (\w+): \(", apercu.API_SIMULEE, re.MULTILINE))
        self.assertEqual(simulees, reelles)

    def test_donnees_completes_et_fictives(self):
        data = self.donnees["donnees"]["data"]
        fixture = json.loads((apercu.FIXTURES / "apercu.json").read_text(encoding="utf-8"))
        self.assertLessEqual({p["ticker"] for p in data["positions"]}, set(fixture["marche"]) | {"CASH"})
        self.assertEqual(self.donnees["donnees"]["status"]["warnings"], [])
        self.assertEqual(len(data["monte_carlo"]["scenarios"]), 4)
        self.assertGreater(len(self.donnees["historique"]), 2)
        self.assertEqual(sum(r["exclu"] for r in self.donnees["historique"]), 1)
        comparaison = self.donnees["donnees"]["derived"]["comparaison"]  # chaque cas reste visible dans l'aperçu
        self.assertTrue(all([*comparaison["lignes"].values(), *comparaison["alertes"].values()]))
        self.assertIsNone(self.donnees["derived_sans_compare"]["comparaison"]["lignes"])
        self.assertTrue(self.donnees["crypto"]["data"]["positions"])
        statuts = {l["statut"] for l in data["dividendes"]["lignes"]}
        self.assertEqual(statuts, {"verse", "aucun", "indisponible"})  # le cas « — » reste visible dans l'aperçu
        self.assertNotIn("CLE-SECRETE", self.html)

    def test_macro(self):
        macro = self.donnees["macro"]
        par_id = {i["id"]: i for i in macro["indicateurs"]}
        self.assertTrue(macro["disponible"])
        self.assertIsNone(par_id["croissance_chine"]["actuel"])  # les cas « — » restent visibles
        self.assertIsNone(par_id["taux_longs"]["prevision"]["sondage"])
        self.assertIsNone(par_id["taux_courts"]["choc"])
        self.assertIsNotNone(par_id["petrole"]["portefeuille"])
        self.assertEqual({i["prevision"]["sondage"]["type"] for i in macro["indicateurs"] if i["prevision"]["sondage"]}, {"experts", "probabilite"})
        chances = [o["chances"] for o in self.donnees["previsions"]["avant"]["theses"]["ordres"]]
        self.assertTrue(any(chances) and not all(chances))

    def test_accueil(self):
        donnees = self.donnees["donnees"]
        indices = donnees["data"]["marches"]["indices"]
        self.assertEqual([i["nom"] for i in indices if i["valeur"] is None], ["Or (once)"])  # le cas « — » reste visible
        d = donnees["derived"]
        c = d["comparaison"]["contributions"]
        self.assertAlmostEqual(c["cours"] + c["mouvements"], d["comparaison"]["variation_eur"], places=1)
        self.assertGreater(len(d["prevu_realise"]["fourchette"]["realise"]), 2)
        self.assertIsNotNone(d["prevu_realise"]["var"])
        self.assertIsNotNone(d["ecart_indice"])
        self.assertEqual((d["performances"]["semaine"]["jours"], d["performances"]["semaine"]["estimee"]), (7, False))
        self.assertTrue(d["performances"]["mois"]["estimee"])  # suivi trop court : le cas reste visible
        self.assertEqual(datetime.fromisoformat(d["comparaison"]["precedent"]["moment"]).weekday(), 2)
        self.assertIsNone(self.donnees["derived_sans_compare"]["comparaison"]["contributions"])

    def test_periodes_independantes(self):
        """Les deux choix de période partagent leur style : chaque script ne doit toucher que ses boutons."""
        js = (config.DASHBOARD_DIR / "js" / "page-performance.js").read_text(encoding="utf-8")
        self.assertNotRegex(js, r"\.time-btn(?!\[data-per)")

    def test_lignes_et_notes(self):
        donnees = self.donnees["donnees"]
        lignes = {l["ticker"]: l for l in donnees["derived"]["lignes"]}
        self.assertEqual(lignes["GTT.PA"]["lots"], 2)
        # Le tableau et l'accueil donnent la même plus-value
        self.assertAlmostEqual(sum(l["plus_value"] or 0 for l in lignes.values()),
                               donnees["data"]["metriques_globales"]["plus_value"], places=1)
        for ticker, l in lignes.items():
            with self.subTest(ticker=ticker):
                self.assertEqual(l["courbe"] is None, l["liquidites"])
        self.assertIn("DEMO.PA", self.donnees["notes"]["notes"])  # ligne vendue : sa note reste
        self.assertNotIn("DEMO.PA", lignes)

    def test_journal(self):
        journal = self.donnees["journal"]
        self.assertEqual((journal["erreurs"], journal["illisible"], journal["erreur_positions"]), ([], False, None))
        self.assertEqual({l["type"] for l in journal["lignes"]}, set(journal["types"]) - {"position_initiale", "retrait"})
        r = {x["ticker"]: x for x in journal["rapprochement"]}  # chaque cas reste visible dans l'aperçu
        self.assertEqual((r["AD.AS"]["ecarts"], r["CASH"]["ecarts"], r["RMS.PA"]["frais_expliquent"], r["GTT.PA"]["ecarts"]),
                         (["quantite"], ["quantite"], True, []))
        self.assertTrue(self.donnees["reprise"]["success"])
        js = (config.DASHBOARD_DIR / "js" / "journal.js").read_text(encoding="utf-8")
        for type_ in journal["types"]:
            self.assertRegex(js, rf"\b{type_}: \[")  # libellé et couleur de chaque type

    def test_performance_reelle(self):
        r = self.donnees["donnees"]["data"]["performance_reelle"]
        self.assertEqual(r["journal_version"], self.donnees["journal"]["version"])
        self.assertEqual(r["resultat"]["ecart_controle"], 0)
        self.assertAlmostEqual(r["resultat"]["total"], r["valeur_finale"] - r["apports_nets"], places=2)
        self.assertEqual(len(r["messages"]), 1)  # ligne vendue sans cours : le cas reste visible dans l'aperçu
        self.assertIn("DEMO.PA : cours introuvable", r["messages"][0])
        self.assertIn(None, r["courbe"]["valeurs"])
        for bloc in (r, r["indice"]):
            for cle in ("twr_pct", "twr_annuel_pct", "tri_pct", "tri_annuel_pct"):
                self.assertIsNotNone(bloc[cle])

    def test_scenarios_et_rejeu(self):
        data, stress = self.donnees["donnees"]["data"], self.donnees["donnees"]["derived"]["stress"]
        self.assertLess(stress["marche"]["effet_pct"], 0)
        self.assertEqual(len(stress["banque"]), 4)
        self.assertEqual({l["statut"] for l in data["rejeu_2022"]["lignes"]}, {"reel", "substitut", "absent"})  # cas visibles
        for s in data["monte_carlo"]["scenarios"]:
            self.assertLess(s["rendement_total_pct"], s["rendement_annuel_pct"] or 0.01)

    def test_import(self):
        d = self.donnees["import"]
        self.assertEqual([l["statut"] for l in d["avec_tickers"]["lignes"]],  # chaque cas reste visible dans l'aperçu
                         ["a_verifier", "doublon", "nouvelle", "nouvelle", "erreur", "nouvelle"])
        self.assertEqual({l["statut"] for l in d["sans_tickers"]["lignes"]}, {"sans_ticker", "erreur"})
        self.assertIsNone(d["avec_tickers"]["blocage"])
        js = (config.DASHBOARD_DIR / "js" / "import-courtier.js").read_text(encoding="utf-8")
        for statut in (import_courtier.NOUVELLE, import_courtier.DOUBLON, import_courtier.A_VERIFIER, import_courtier.INCLUSE,
                       import_courtier.SANS_TICKER, import_courtier.ERREUR):
            self.assertRegex(js, rf"\b{statut}: \[")

    def test_reequilibrage(self):
        d, js = self.donnees, (config.DASHBOARD_DIR / "js" / "reequilibrage.js").read_text(encoding="utf-8")
        self.assertEqual(d["cibles"]["erreurs"], [])
        self.assertIn("Core incohérent", d["cibles"]["avertissements"][0])  # chaque cas reste visible dans l'aperçu
        plan, apport = d["reequilibrage"]["complet"], d["reequilibrage"]["apport"]
        self.assertLessEqual({"achat", "vente", "dans_tolerance"}, {l["statut"] for l in plan["lignes"]})
        self.assertTrue(any(l["partiel"] for l in apport["1000"]["lignes"]))
        self.assertFalse(apport["0"]["calcule"])
        self.assertEqual({a["ticker"] for a in d["donnees"]["derived"]["alertes"] if a["type"] == "cible"},
                         {l["ticker"] for l in plan["lignes"] if l["hors_tolerance"]})
        for statut in set(reequilibrage.STATUTS) - {"achat", "vente"}:
            self.assertRegex(js, rf"\b{statut}: '")

    def test_previsions(self):
        d, js = self.donnees["previsions"], (config.DASHBOARD_DIR / "js" / "page-prevision.js").read_text(encoding="utf-8")
        avant, apres = d["avant"], d["apres"]
        self.assertEqual((avant["erreurs"], apres["erreurs"], d["examen"]["erreurs"]), ([], [], []))
        ordres = avant["theses"]["ordres"]  # chaque cas reste visible dans l'aperçu
        self.assertEqual({o["declenche"] for o in ordres}, {True, False})
        self.assertEqual({o["sens"] for o in ordres}, {"vente", "achat"})
        self.assertTrue(any(o["ecart_quantite"] for o in ordres))
        self.assertTrue(avant["theses"]["propositions"] and avant["theses"]["avertissements"] and d["examen"]["avertissements"])
        self.assertEqual({e["source"] for e in avant["calendrier"]}, {"theses", "avis"})
        self.assertIsNone(avant["calendrier"][-1]["jours"])  # date illisible
        bilan = avant["bilan"]
        self.assertGreater(bilan["mesures"], 100)
        self.assertEqual((bilan["non_mesurables"], bilan["verdict"] is None), (1, False))
        self.assertAlmostEqual(bilan["brier"], 0.25, delta=0.04)  # avis tirés au sort : aucun talent
        self.assertGreater(apres["prevision"]["date"], avant["prevision"]["date"])
        self.assertFalse(d["refus"]["success"] or d["doublon"]["success"])
        for statut in previsions.STATUTS_THESE:
            self.assertRegex(js, rf"\b{statut}: \[")

    def test_rapport_pour_une_ia(self):
        complet, masque = (self.donnees["rapport_ia"][k] for k in ("complet", "masque"))
        for montant in ("98 765 €", "777 €"):  # stratégie et note fictives
            self.assertIn(montant, complet)
        for interdit in ("€", "98 765", "777", "Gaztransport"):
            self.assertNotIn(interdit, masque)

    def test_seuils_transmis_par_le_rapport(self):
        donnees = self.donnees["donnees"]
        self.assertEqual(donnees["data"]["methodologie"]["seuils_alerte"], config.SEUILS_ALERTE)
        self.assertEqual(donnees["derived"]["seuils_alerte"], config.SEUILS_ALERTE)

    def test_page_autonome(self):
        self.assertNotRegex(self.html, r'\b(src|href)="(assets|css|js|https?:)')
        for script in config.DASHBOARD_DIR.glob("js/*.js"):
            self.assertIn(f"sourceURL=js/{script.name}\n", self.html)

    def test_pages_blocs_et_recherche(self):
        html = config.INDEX_HTML.read_text(encoding="utf-8")
        recherche = (config.DASHBOARD_DIR / "js" / "recherche.js").read_text(encoding="utf-8")
        ids, titres = re.findall(r'\bid="([^"]+)"', html), re.findall(r"<h2>(.*?)</h2>", html)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(titres), len(set(titres)))  # un bloc n'existe que dans une page
        self.assertEqual(sorted(re.findall(r'data-tab="([^"]+)"', html)),
                         sorted(re.findall(r'<section id="([^"]+)" class="tab-content', html)))
        ordre = ["accueil", "performance", "risque", "prevision", "positions", "simulateur", "crypto", "reglages"]  # choisi par l'utilisateur
        self.assertEqual(re.findall(r'data-tab="page-([^"]+)"', html), ordre)
        self.assertEqual(re.findall(r'<section id="page-([^"]+)"', html), ordre)

        def norme(texte):  # comme normSearch (recherche.js)
            sans_accent = "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if not unicodedata.combining(c))
            return " ".join(re.sub(r"[_'’/-]+", " ", sans_accent).split())

        accueil = (config.DASHBOARD_DIR / "js" / "page-accueil.js").read_text(encoding="utf-8")
        cibles = re.findall(r"^  (\w+): \{ libelle: '[^']+', (?:bloc: '([^']+)'|fiche: true) \}", accueil, re.MULTILINE)
        self.assertEqual({t for t, _ in cibles}, set(alertes.TYPES))  # chaque alerte ouvre un bloc ou une fiche
        for fragment in {f for _, f in cibles if f}:
            with self.subTest(alerte=fragment):
                self.assertEqual(sum(fragment in norme(t) for t in titres + re.findall(r'data-titre="([^"]+)"', html)), 1)

        fragments = re.findall(r"\badd\('([^']+)', ", recherche)  # blocs où ⌘K situe un actif
        self.assertGreater(len(fragments), 5)
        for fragment in fragments:
            with self.subTest(fragment=fragment):
                self.assertEqual(sum(fragment in norme(t) for t in titres), 1)

    def test_chemins_rediriges_puis_retablis(self):
        self.assertEqual({n: v for n, v in vars(config).items() if isinstance(v, Path)}, self.chemins)
        with tempfile.TemporaryDirectory() as tmp, apercu.environnement_fictif(Path(tmp), {}):
            for nom in set(self.chemins) - apercu.CHEMINS_CODE:
                with self.subTest(chemin=nom):
                    self.assertTrue(getattr(config, nom).is_relative_to(tmp))
            self.assertEqual(config.MARKETAUX_API_KEY, "")


if __name__ == "__main__":
    unittest.main()
