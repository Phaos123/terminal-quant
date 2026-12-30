# -*- coding: utf-8 -*-
"""Tests hors réseau du rapport destiné à une IA : plan, stratégie et notes absentes ou illisibles, version sans montants,
relecture de la VaR, copie dans le presse-papiers."""
import copy
import importlib.util
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dashboard import config, io_utils, rapport_ia
from dashboard import data_loader as dl

ANCIEN = Path(__file__).parent / "fixtures" / "donnees_test.json"
CORE = {"CORE_TICKERS": frozenset({"C.PA"}), "CORE_CIBLE_MIN": 45.0, "CORE_CIBLE_MAX": 55.0}
SECTIONS = ["1. Stratégie", "2. Synthèse et alertes", "3. Évolution depuis le mercredi précédent", "4. Positions",
            "5. Répartition et cible Core", "6. Risque", "7. Dividendes",
            "8. Simulation de Monte Carlo (hypothèses, pas des prévisions)", "9. Limites des calculs"]


def ligne(ticker, nom, quantite, prix_achat, prix, **champs):
    return {"ticker": ticker, "nom": nom, "type": "action", "secteur": "Luxe", "zone_geo": "France", "quantite": quantite,
            "prix_achat": prix_achat, "prix_actuel": prix, "valeur": round(quantite * prix, 2), "date_cours": "2026-12-24",
            "performance_pct": None if prix_achat is None else round((prix / prix_achat - 1) * 100, 2), "volatilite_pct": 20.0,
            "beta": 1.0, "correlation": 0.5, "var95_pct": 1.5, "sharpe": 0.4, "max_drawdown": -10.0, "surchauffe": 2.0, **champs}


def rapport(**champs):
    """Montants et quantités reconnaissables, textes libres contenant tous un montant."""
    positions = [ligne("C.PA", "Socle à 4 321 euros", 137, 61.37, 71.39), ligne("A.PA", "Mes 59 titres", 59, 311.13, 211.17),
                 ligne("P.PA", "Vieux cours", 83, None, 17.23, date_cours="2026-11-02", type="mes 83 parts",
                       secteur="secteur de 83 parts", zone_geo="zone à 1 430 €"),
                 {**ligne("CASH", "Livret de 8 765 €", 8765.43, 1.0, 1.0, date_cours=None), "type": "Liquidités",
                  "secteur": "Cash", "zone_geo": "Cash", "performance_pct": 0.0}]
    total = round(sum(p["valeur"] for p in positions), 2)
    return {"date": "2026-12-24", "genere_le": "2026-12-24T18:00:00", "cours_recuperes_le": "2026-12-24T17:58:00",
            "avertissements": ["Cours périmés, valeur à vérifier : Vieux cours (P.PA, dernier cours du 02/11/2026).",
                               "Volatilité, VaR, Sharpe et courbe calculés sur 200 jours au lieu de 255 : historique trop court."],
            "metriques_globales": {"valeur_totale": total, "valeur_achat": 26764.36, "plus_value": -4524.79, "performance_globale": -16.91,
                                   "var_95_portefeuille": 1.23, "volatilite_portefeuille": 12.0, "sharpe_portefeuille": 0.8,
                                   "max_drawdown_portefeuille": -9.0},
            "positions": positions, "methodologie": {"benchmark": "CW8.PA", "periode_analyse": "1y", "observations_analyse": 200},
            "matrice_correlation": {"tickers": ["C.PA", "A.PA"], "valeurs": [[1, 0.71], [0.71, 1]]},
            "courbe_nav": {"dates": ["2026-12-21", "2026-12-22", "2026-12-23"], "valeurs": [31000.0, 29450.0, 32550.0],
                           "benchmark": {"nom": "CW8.PA", "valeurs": [600.0, 630.0, 660.0]}},
            "dividendes": {"lignes": [{"ticker": "C.PA", "nom": "Socle à 4 321 euros", "statut": "verse", "dividende_12m_par_action": 43.19,
                                       "nb_versements_12m": 1, "dernier_versement": "2026-06-01", "rendement_courant_pct": 4.47,
                                       "yoc_pct": 5.2, "revenu_annuel_eur": 437.03}],
                           "revenu_annuel_eur": 437.03, "rendement_portefeuille_pct": 1.3, "couverture_pct": 40.0},
            "monte_carlo": {"parametres": {"valeur_initiale": total, "n_simulations": 10000, "horizon_jours": 252,
                                           "periode_historique": "5y", "observations_historique": 1250},
                            "scenarios": [{"nom": "Central", "rendement_annuel_pct": 5.0, "p10": [28111.0], "p50": [33222.0], "p90": [39333.0],
                                           "probabilites": {"perte_1an_pct": 35.0}, "drawdown": {"seuil_pct": 15.0}}]}, **champs}


def reelle(**champs):
    """Section performance_reelle, aux montants reconnaissables."""
    return {"debut": "2024-01-02", "fin": "2026-12-24", "jours": 1087, "annualisable": True, "valeur_finale": 24533.13, "apports_nets": 20011.0,
            "versements": 21013.0, "retraits": 1002.0, "gain_avant_suivi": 317.19,
            "resultat": {"total": 4522.13, "realise": 1501.07, "latent": 2990.09, "dividendes": 191.03, "frais_isoles": 160.06,
                         "frais_transactions": 27.41, "ecart_controle": 0.0},
            "twr_pct": 21.0, "twr_annuel_pct": 6.6, "tri_pct": 18.0, "tri_annuel_pct": 5.7,
            "indice": {"nom": "CW8.PA", "twr_pct": 33.1, "twr_annuel_pct": 10.1, "ecart_points": -12.1, "valeur_simulee": 26543.21,
                       "ecart_eur": -2010.08, "tri_pct": 31.0, "tri_annuel_pct": 9.5},
            "lignes": [{"ticker": "V.PA", "nom": "Vendue 999 €", "detenue": False, "ventes": 2, "realise": 1501.07, "latent": 0.0, "dividendes": 71.02,
                        "frais": 83.03, "resultat": 1489.06}],
            "hors_lignes": {"dividendes": 120.01, "frais": 77.03}, "courbe": {"dates": ["2024-01-02"], "valeurs": [20123.0], "apports": [20011.0]},
            "messages": ["V.PA : cours introuvable du 01/02/2024 au 05/02/2024."], **champs}


def comparaison(data):
    def l(ticker, avant, apres, liquidites=False):
        return {"ticker": ticker, "nom": f"{ticker} pour 2 468 €", "liquidites": liquidites, "quantite_avant": avant,
                "quantite_apres": apres, "prix_achat_avant": 59.91, "prix_achat_apres": 61.37}
    return {"precedent": {"fichier": "x.json", "moment": "2026-12-17T18:00:00", "valeur_totale": 30123.45},
            "variation_eur": 1357.91, "variation_pct": 4.51, "affiche_exclu": False,
            "lignes": {"ajoutees": [l("A.PA", None, 59)], "retirees": [l("V.PA", 47, None)],
                       "modifiees": [l("C.PA", 131, 137), l("CASH", 9111.0, 8765.43, True)]},
            "alertes": {"nouvelles": dl_alertes(data), "resolues": []}}


def dl_alertes(data):
    return [a for a in rapport_ia.al.alertes_du_rapport(data) if a["type"] == "perte"]


STRATEGIE = "# Ma stratégie\n\n## Objectif\n- Atteindre 123 456 € avec cinquante titres.\n"
NOTES = {"C.PA": {"these": "Acheter\nquarante parts | pas plus de 951 €", "condition_sortie": "Sous 47,11 €", "date_revision": "2026-12-01"}}


def montants(valeur, cle=""):
    """Tous les montants et quantités d'un rapport, quelle que soit leur place."""
    if isinstance(valeur, dict):
        for k, v in valeur.items():
            if k not in ("matrice_correlation", "methodologie"):
                yield from montants(v, k)
    elif isinstance(valeur, list):
        for v in valeur:
            yield from montants(v, cle)
    elif isinstance(valeur, (int, float)) and re.fullmatch(
            r"total|realise|latent|dividendes|frais\w*|resultat|apports\w*|versements|retraits|gain_\w+|valeurs?|valeur_\w+|quantite\w*|prix_\w+|plus_value|p\d0|\w+_eur|dividende_12m_par_action", cle) and abs(valeur) > 1:
        yield valeur


@mock.patch.multiple(config, **CORE)
class RapportCompletTest(unittest.TestCase):
    def test_sans_ligne_core(self):
        with mock.patch.multiple(config, **{**CORE, "CORE_TICKERS": frozenset()}):
            texte = rapport_ia.construire(rapport())
        self.assertIn("aucune désignée", texte)
        self.assertNotIn("sous la cible", texte)
        self.assertNotIn("**Part Core**", texte)

    def test_plan(self):
        for masquer in (False, True):
            with self.subTest(masquer=masquer):
                texte = rapport_ia.construire(rapport(), None, STRATEGIE, NOTES, masquer)
                self.assertEqual(re.findall(r"^## (.*)$", texte, re.MULTILINE), SECTIONS)
                self.assertNotRegex(texte, r"\b(None|nan|N/A|1y|5y)\b")

    def test_contenu(self):
        data = rapport()
        texte = rapport_ia.construire(data, comparaison(data), STRATEGIE, NOTES)
        for attendu in ("- **Date des cours** : du 2026-11-02 au 2026-12-24 selon la ligne", "| 71,39 € | 2026-12-24 |",
                        "+1 372,74 €", "**Volatilité annualisée** : 12,0 %", "**Bêta investi** : 1,00", "**Bêta total** : 0,7",
                        "**Baisse maximale** : -9,0 %", "| C.PA | A.PA | 0,71 | oui |", "437,03 €", "+1 357,91 € (+4,51 %)",
                        "renforcée (quantité 131 → 137, prix d'achat 59,91 € → 61,37 €)", "en baisse (quantité 9 111 → 8 765,43)"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, texte)

    def test_limites(self):
        limites = rapport_ia.construire(rapport(), None, None, {}).split("## 9. Limites des calculs")[1]
        for attendu in ("poids actuels", "Sharpe", "imposé", "Cryptos exclues", "Gains réalisés non comptés"):
            self.assertIn(attendu, limites)

    def test_performance_reelle(self):
        texte = rapport_ia.construire(rapport(performance_reelle=reelle()), None, None, {})
        self.assertEqual(re.findall(r"^## (.*)$", texte, re.MULTILINE), [*SECTIONS[:8], "9. Performance réelle", "10. Limites des calculs"])
        self.assertNotIn("Gains réalisés non comptés", texte)
        for attendu in ("par an** : TWR +6,6 %, TRI +5,7 %", "| TWR annualisé | +6,6 % | +10,1 % | -3,5 points |", "voir section 10)",
                        "| TRI sur la période | +18,0 % | +31,0 % | -13,0 points |", "**Résultat total** : +4 522,13 €",
                        "**Frais isolés, à déduire** : 160,06 €", "valeur finale 24 533,13 € − apports nets 20 011,00 €", "26 543,21 €",
                        "| V.PA | Vendue 999 € | vendue | +1 501,07 € | aucun titre | 71,02 € | 83,03 € | +1 489,06 € |",
                        "**⚠️ Donnée manquante** : V.PA : cours introuvable", "**Acquis avant le suivi** : +317,19 €"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, texte)
        court = rapport_ia.construire(rapport(performance_reelle=reelle(annualisable=False, twr_annuel_pct=None, tri_annuel_pct=None)), None, None, {})
        self.assertIn("non annualisée** : TWR +21,0 %, TRI +18,0 %", court)
        self.assertNotIn("TWR annualisé", court)

    def test_performance_reelle_inconnue_ou_en_erreur(self):
        vide = reelle(valeur_finale=None, apports_nets=None, twr_pct=None, tri_pct=None, indice=None, gain_avant_suivi=None,
                      resultat=dict.fromkeys(reelle()["resultat"]))
        for masquer in (False, True):
            with self.subTest(masquer=masquer):
                texte = rapport_ia.construire(rapport(performance_reelle=vide), None, None, {}, masquer)
                self.assertIn("| TWR sur la période | — | — | — |", texte)
                self.assertNotRegex(texte, r"\b(None|nan)\b")
                texte = rapport_ia.construire(rapport(performance_reelle={"erreur": "SENTINELLE 12 €"}), None, None, {}, masquer)
                self.assertIn("le calcul a échoué", texte)
                self.assertIn("Gains réalisés non comptés", texte)  # toujours vrai : ces chiffres manquent
                self.assertEqual("SENTINELLE" in texte, not masquer)

    def test_comparaison_a_l_indice(self):
        c = rapport_ia.comparer_a_l_indice(rapport())
        part = c["part_investie_pct"] / 100
        self.assertAlmostEqual(c["portefeuille"]["performance_pct"], 5.0)
        self.assertAlmostEqual(c["portefeuille"]["baisse_max_pct"], -5.0)
        self.assertAlmostEqual(c["indice_seul"]["performance_pct"], 10.0)
        self.assertAlmostEqual(c["indice_exposition_egale"]["performance_pct"],
                               ((1 + part * 0.05) * (1 + part * (660 / 630 - 1)) - 1) * 100, places=1)
        self.assertIsNone(rapport_ia.comparer_a_l_indice({**rapport(), "courbe_nav": {}}))

    def test_ancien_rapport_et_portefeuille_de_liquidites(self):
        ancien = json.loads(ANCIEN.read_text(encoding="utf-8"))
        liquidites = {"date": "2026-12-24", "metriques_globales": {"valeur_totale": 8765.43}, "positions": rapport()["positions"][-1:]}
        for data in (ancien, liquidites):
            for masquer in (False, True):
                with self.subTest(positions=len(data["positions"]), masquer=masquer):
                    texte = rapport_ia.construire(data, None, None, {}, masquer)
                    self.assertIn("Indisponibles dans ce rapport.", texte)  # dividendes absents, pas inventés


@mock.patch.multiple(config, **CORE)
class StrategieEtNotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        patch = mock.patch.multiple(config, ROOT_DIR=self.racine, STRATEGIE_FILE=self.racine / "strategie.md",
                                    NOTES_FILE=self.racine / "notes_positions.json")
        patch.start()
        self.addCleanup(patch.stop)

    def test_strategie_absente_ou_vide(self):
        for contenu in (None, "", " \n"):
            with self.subTest(contenu=contenu):
                if contenu is not None:
                    config.STRATEGIE_FILE.write_text(contenu, encoding="utf-8")
                self.assertIsNone(rapport_ia.lire_strategie())
                self.assertIn("Aucune stratégie écrite", rapport_ia.rediger(rapport(), []))

    def test_strategie_illisible_n_est_pas_absente(self):
        config.STRATEGIE_FILE.write_bytes("Stratégie".encode("latin-1"))
        with self.assertLogs("dashboard.rapport_ia", "ERROR"):
            texte = rapport_ia.rediger(rapport(), [])
        self.assertIn("n'a pas pu être lu", texte)
        self.assertNotIn("Aucune stratégie écrite", texte)

    def test_titres_de_la_strategie_decales(self):
        config.STRATEGIE_FILE.write_text(STRATEGIE, encoding="utf-8")
        texte = rapport_ia.rediger(rapport(), [])
        self.assertIn("\n### Ma stratégie\n", texte)
        self.assertIn("\n#### Objectif\n", texte)

    def test_notes_absentes(self):
        texte = rapport_ia.rediger(rapport(), [])
        self.assertIn("- Sans note : A.PA, C.PA, P.PA.", texte)  # par poids, sans les liquidités
        self.assertNotIn("Thèse :", texte)

    def test_notes_presentes(self):
        config.NOTES_FILE.write_text(json.dumps({**NOTES, "V.PA": {"these": "Ligne vendue"}}), encoding="utf-8")
        texte = rapport_ia.rediger(rapport(), [])
        self.assertIn("  - Thèse : Acheter quarante parts | pas plus de 951 €\n  - Condition de sortie : Sous 47,11 €\n"
                      "  - À réviser le : 2026-12-01 (date dépassée)", texte)
        self.assertNotIn("Ligne vendue", texte)

    def test_notes_illisibles_ne_sont_pas_absentes(self):
        config.NOTES_FILE.write_text("{", encoding="utf-8")
        with self.assertLogs("dashboard.notes", "ERROR"):
            texte = rapport_ia.rediger(rapport(), [])
        self.assertIn("fichier des notes est illisible", texte)
        self.assertNotIn("Sans note", texte)

    def test_masque_ne_lit_ni_strategie_ni_notes(self):
        with mock.patch.object(rapport_ia, "lire_strategie") as strategie, mock.patch.object(rapport_ia, "lire_notes") as notes:
            rapport_ia.rediger(rapport(), [], masquer=True)
        strategie.assert_not_called()
        notes.assert_not_called()


@mock.patch.multiple(config, **CORE)
class SansMontantsTest(unittest.TestCase):
    def setUp(self):
        self.data = rapport(performance_reelle=reelle())
        self.comparaison = comparaison(self.data)
        self.texte = rapport_ia.construire(self.data, self.comparaison, STRATEGIE, NOTES, masquer=True)

    @staticmethod
    def _ecritures(v):
        """Un montant tel qu'il pourrait apparaître : arrondi ou non, à la française ou non, avec ou sans espace."""
        brutes = {f"{abs(v):.{d}f}" for d in (0, 1, 2)} | {f"{abs(v):,.{d}f}".replace(",", " ") for d in (0, 1, 2)}
        return {e for b in brutes for e in (b, b.replace(".", ","))}

    def _presents(self, texte):
        attendus = {v for source in (self.data, self.comparaison) for v in montants(source)}
        self.assertGreater(len(attendus), 30)
        # Un nombre entier du texte, pas un fragment (« 59 » dans « 17:59 » ou dans « 0,59 »)
        return {v for v in attendus for e in self._ecritures(v) if re.search(rf"(?<![\d,.:-]){re.escape(e)}(?![\d:-]|[,.]\d)", texte)}

    def test_aucun_montant_ni_quantite(self):
        self.assertNotIn("€", self.texte)
        self.assertEqual(self._presents(self.texte), set())
        complet = rapport_ia.construire(self.data, self.comparaison, STRATEGIE, NOTES)
        self.assertGreater(len(self._presents(complet)), 20)  # le contrôle les verrait (les points des courbes ne sont jamais écrits)

    def test_aucun_texte_libre(self):
        for texte in ("Socle", "Mes 59", "Vieux", "Livret", "parts", "zone à", "pour 2 468", "Ma stratégie", "cinquante", "quarante"):
            with self.subTest(texte=texte):
                self.assertNotIn(texte, self.texte)

    def test_tout_champ_texte_des_positions_est_exclu(self):
        """Un champ de texte ajouté plus tard à la version sans montants doit faire échouer ce test."""
        data = copy.deepcopy(self.data)
        for p in data["positions"]:
            p.update({c: "SENTINELLE" for c in p if isinstance(p[c], str) and c not in ("ticker", "date_cours")}
                     if p["ticker"] != "CASH" else {"nom": "SENTINELLE", "secteur": "SENTINELLE", "zone_geo": "SENTINELLE"})
        data["performance_reelle"]["lignes"][0]["nom"] = "SENTINELLE"
        data["avertissements"] = ["Prix d'achat absent : SENTINELLE (P.PA)."]
        data["dividendes"]["lignes"][0]["nom"] = data["monte_carlo"]["erreur"] = "SENTINELLE"
        data["alertes"] = [{**a, "nom": "SENTINELLE", "message": "SENTINELLE"} for a in dl_alertes(data)]
        self.assertTrue(data["alertes"])
        self.assertNotIn("SENTINELLE", rapport_ia.construire(data, comparaison(data), "SENTINELLE", {"C.PA": {"these": "SENTINELLE"}}, True))

    def test_pourcentages_gardes(self):
        for attendu in ("+16,33 %", "-32,13 %", "| C.PA |", "+4,51 %", "**Performance globale pondérée (hors liquidités)** : -16,91 %",
                        "1,23 %", "4,47 %", "| TWR annualisé | +6,6 %", "**Résultat total** : +22,6 %",
                        "A.PA : -32,1 % depuis l'achat", "C.PA : renforcée", "CASH : en baisse"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, self.texte)

    def test_avertissements_refaits_avec_les_tickers(self):
        self.assertIn("Cours périmés, poids à vérifier : P.PA (2026-11-02).", self.texte)
        self.assertIn("Prix d'achat absent, exclus de la performance : P.PA.", self.texte)
        self.assertIn("calculés sur 200 jours", self.texte)

    def test_dernier_filet(self):
        with mock.patch.object(rapport_ia, "_section_limites", return_value=["12 €"]), self.assertRaises(RuntimeError):
            rapport_ia.construire(self.data, None, masquer=True)


@mock.patch.multiple(config, **CORE)
class RelectureDeLaVarTest(unittest.TestCase):
    def _relire(self, texte):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "rapports").mkdir()
            (Path(tmp) / "rapports" / "rapport_2026-12-24_180000.md").write_text(texte, encoding="utf-8")
            return dl._vars_depuis_markdown(Path(tmp))

    def test_valeur_relue(self):
        for masquer in (False, True):
            self.assertEqual(self._relire(rapport_ia.construire(rapport(), None, STRATEGIE, NOTES, masquer)), [1.23])

    def test_strategie_qui_cite_la_meme_ligne(self):
        self.assertEqual(self._relire(rapport_ia.construire(rapport(), None, "VaR 95% Portefeuille Global : 9 %", {})), [1.23])

    def test_var_absente(self):
        data = rapport()
        data["metriques_globales"]["var_95_portefeuille"] = None
        self.assertEqual(self._relire(rapport_ia.construire(data, None, None, {})), [])


class CopieTest(unittest.TestCase):
    def test_pbcopy_recoit_de_l_utf8(self):
        with mock.patch.object(io_utils.subprocess, "run") as run:
            io_utils.copier_presse_papiers("été — 5 €")
        self.assertEqual(run.call_args.kwargs["input"].decode("utf-8"), "été — 5 €")
        self.assertEqual(run.call_args.kwargs["env"], {"LC_CTYPE": "UTF-8"})  # sans langue, pbcopy abîmerait les accents
        self.assertTrue(run.call_args.kwargs["check"])

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_api(self):
        from dashboard import app
        api = app.DashboardAPI()
        ok = {"data": rapport(), "status": {"ok": True, "error": None}}
        with mock.patch.object(api, "get_data", return_value=ok), mock.patch.object(app, "_historique", return_value=[]), \
             mock.patch.object(app.rapport_ia, "rediger", return_value="texte") as rediger, \
             mock.patch.object(app, "copier_presse_papiers") as copier:
            for demande, masque in ((False, False), (True, True), (None, True), ("false", True)):  # au moindre doute : masqué
                with self.subTest(demande=demande):
                    self.assertEqual(api.copy_report_for_ai(demande), {"success": True, "masque": masque})
                    self.assertIs(rediger.call_args.args[2], masque)
            copier.assert_called_with("texte")
            copier.side_effect = subprocess.CalledProcessError(1, "pbcopy")
            with self.assertLogs("dashboard.app", "ERROR"):
                self.assertFalse(api.copy_report_for_ai(True)["success"])
        vide = {"data": {}, "status": {"ok": False, "error": "Aucun rapport."}}
        with mock.patch.object(api, "get_data", return_value=vide), mock.patch.object(app, "copier_presse_papiers") as copier:
            self.assertEqual(api.copy_report_for_ai(False), {"success": False, "error": "Aucun rapport."})
            copier.assert_not_called()



@mock.patch.multiple(config, **CORE)
class ScenariosEtRejeuTest(unittest.TestCase):
    REJEU = {"debut": "2021-12-31", "fin": "2022-12-30", "part_substituts_pct": 22.2, "part_substituts_placements_pct": 33.3,
             "part_exclue_pct": 4.4, "effet_eur": -1234.56, "effet_pct": -5.5,
             "baisse_max": {"pct": -12.3, "eur": -2345.67, "pic": "2022-02-09", "creux": "2022-09-29"},
             "lignes": [{"ticker": "C.PA", "nom": "Socle à 4 321 euros", "valeur": 9780.43, "statut": "substitut",
                         "substitut": {"ticker": "SUB.DE", "nom": "Indice proche"}, "variation_pct": -6.3, "baisse_max_pct": -19.3, "effet_eur": -616.17},
                        {"ticker": "A.PA", "nom": "Mes 59 titres", "valeur": 12459.03, "statut": "absent", "substitut": None,
                         "variation_pct": None, "baisse_max_pct": None, "effet_eur": None}]}

    def textes(self, data):
        return (rapport_ia.construire(data, masquer=m) for m in (False, True))

    def test_scenarios(self):
        data = rapport()
        total = data["metriques_globales"]["valeur_totale"]
        placements = sum(p["valeur"] for p in data["positions"][:3])  # tous de bêta 1
        attendu = f"{-20 * placements / total:.1f} %".replace(".", ",")
        complet, masque = self.textes(data)
        for texte in (complet, masque):
            self.assertIn(f"| Marché -20 %, transmis par le bêta de chaque ligne | {attendu} |", texte)
            self.assertIn("| Banque + Assurance + Services financiers -30 %", texte)
            self.assertIn("peut sous-estimer une crise", texte)
        self.assertIn(f"| {rapport_ia._eur(-0.2 * placements, 0, True)} |", complet)
        self.assertNotIn("€", masque)

    def test_beta_negatif_et_beta_absent(self):
        data = rapport()
        data["positions"][0]["beta"], data["positions"][1]["beta"] = -0.5, None
        for texte in self.textes(data):
            self.assertIn("**Bêta négatif**", texte)
            self.assertIn("**⚠️ Effet inconnu**, hors du total : A.PA", texte)

    def test_rejeu(self):
        complet, masque = self.textes(rapport(rejeu_2022=self.REJEU))
        for texte in (complet, masque):
            for attendu in ("**Sur l'année** : -5,5 %", "**Baisse maximale** : -12,3 %", "(du 2022-02-09 au 2022-09-29)", "Indice proche (SUB.DE)",
                            "22,2 % de la valeur totale", "**⚠️ Exclu du calcul** : A.PA, 4,4 %", "| A.PA | aucun, ligne exclue | — | — |"):
                self.assertIn(attendu, texte)
        self.assertIn("soit -1 235 €", complet)
        for interdit in ("€", "1 235", "2 346", "616", "4 321", "59 titres"):
            self.assertNotIn(interdit, masque)

    def test_ancien_rapport(self):
        for texte in self.textes(rapport()):
            self.assertIn("### Rejeu de 2022\n\nIndisponible dans ce rapport.", texte)
            self.assertIn("Ancienne méthode : le rendement imposé s'applique aussi aux liquidités", texte)
            self.assertNotIn("Rendement total obtenu", texte)

    def test_monte_carlo_nouvelle_methode(self):
        data = rapport()
        mc = data["monte_carlo"]
        mc["parametres"].update(part_investie_pct=66.0, rendement_liquidites_pct=1.5)
        mc["scenarios"][0]["rendement_total_pct"] = 3.8
        for texte in self.textes(data):
            self.assertIn("| Rendement annuel imposé aux placements | +5 % |", texte)
            self.assertIn("| Rendement total obtenu, liquidités comprises | +3,8 % |", texte)
            self.assertIn("Liquidités (34,0 % du total) : poche à part, à +1,5 % par an, sans volatilité.", texte)
            self.assertNotIn("Ancienne méthode", texte)

if __name__ == "__main__":
    unittest.main()
