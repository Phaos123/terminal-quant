# -*- coding: utf-8 -*-
"""Tests hors réseau des défauts corrigés : cours figés, nombres arrondis, ligne récente, cours
périmé, fichier illisible, modification externe, sauvegarde préalable, positions invalides, devises non converties,
rapport abîmé, noms et secteurs vides, baisse maximale, fichiers privés."""
import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import generateur_crypto as gen_crypto
import generateur_rapport as gen
from dashboard import actualites, config
from dashboard import data_loader as dl
from dashboard import dividendes as dv
from dashboard import io_utils
from dashboard import positions_csv as pcsv
from dashboard import risk_module as rm

ENTETE = "ticker,nom,type,quantite,prix_achat,secteur,zone_geo,a_verifier\n"


class CoursFrais(unittest.TestCase):
    """B1 : un rapport ne doit pas reprendre des cours anciens en affichant une heure récente."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "positions.csv").write_text(
            ENTETE + "EWLD.PA,World,etf,10,25,Multi_Sectoriel,Monde,non\n", encoding="utf-8")
        self.niveau, self.appels = 100.0, []

        def faux(ticker, periode, fx_close=None):
            self.appels.append(ticker)
            idx = pd.bdate_range(end="2026-12-23", periods=300)
            serie = pd.Series(self.niveau + np.sin(np.arange(300)), index=idx)
            serie.iloc[-1] = self.niveau
            return serie, pd.Series(dtype=float)

        for p in (mock.patch.multiple(config, ROOT_DIR=self.racine, RAPPORTS_DIR=self.racine / "rapports",
                                      CACHE_DIR=self.racine / "cache", POSITIONS_CSV=self.racine / "positions.csv",
                                      STRATEGIE_FILE=self.racine / "strategie.md", NOTES_FILE=self.racine / "notes_positions.json",
                                      VAR_HISTORY_FILE=self.racine / "rapports" / "historique_var.json"),
                  mock.patch.object(rm, "historique_et_dividendes", faux),
                  mock.patch.object(gen, "notifier_macos")):
            p.start()
            self.addCleanup(p.stop)

    def _generer(self, **options):
        for f in (self.racine / "rapports").glob("data_dashboard_*.json"):
            f.unlink()
        gen.generer(**options)
        return json.loads(dl.trouver_dernier_rapport_json(self.racine).read_text(encoding="utf-8"))

    def _vieillir_cache(self, **duree):
        p = self.racine / "cache" / "market_cache.json"
        brut = json.loads(p.read_text(encoding="utf-8"))
        ancien = (datetime.now() - timedelta(**duree)).isoformat(timespec="seconds")
        for s in brut["series"].values():
            s["charge_le"] = ancien
        p.write_text(json.dumps(brut), encoding="utf-8")
        return ancien

    def test_actualisation_manuelle_ignore_le_cache(self):
        self.assertEqual(self._generer()["metriques_globales"]["valeur_totale"], 1000.0)
        self.niveau = 110.0
        self.assertEqual(self._generer(cours_frais=True)["metriques_globales"]["valeur_totale"], 1100.0)

    def test_cache_recent_reutilise_et_heure_des_cours_exportee(self):
        self._generer()
        self.appels.clear()
        ancien = self._vieillir_cache(minutes=5)
        data = self._generer()
        self.assertEqual(self.appels, [])
        self.assertEqual(data["cours_recuperes_le"], ancien)  # l'heure réelle des cours, pas celle du rapport

    def test_cache_expire_apres_le_delai(self):
        self._generer()
        self._vieillir_cache(seconds=config.CACHE_MARCHE_MAX_S + 60)
        self.niveau = 110.0
        self.assertEqual(self._generer()["metriques_globales"]["valeur_totale"], 1100.0)

    def test_cache_sans_heure_ignore(self):
        """Cache écrit par une version précédente : âge inconnu, donc jamais réutilisé."""
        self._generer()
        p = self.racine / "cache" / "market_cache.json"
        brut = json.loads(p.read_text(encoding="utf-8"))
        for s in brut["series"].values():
            s.pop("charge_le", None)
        p.write_text(json.dumps(brut), encoding="utf-8")
        self.niveau = 110.0
        self.assertEqual(self._generer()["metriques_globales"]["valeur_totale"], 1100.0)

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_bouton_actualiser_demande_des_cours_frais(self):
        from dashboard import app
        with mock.patch.object(app.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1, "", "arrêt du test")) as run:
            app.DashboardAPI().refresh_report()
        self.assertIn("--cours-frais", run.call_args.args[0])


class HistoriquesInegaux(unittest.TestCase):
    """B3 : une ligne récente ne raccourcit pas l'historique du portefeuille.
    B4 : une ligne dont les cours se sont arrêtés est signalée."""

    def _generer(self, series, positions):
        """Génère un rapport avec {ticker: série} (EWLD.PA sert de benchmark). Retourne (json, markdown, avertissements lus
        par le dashboard, alertes de la notification)."""
        def faux(ticker, periode, fx_close=None):
            if ticker not in series:
                raise rm.DonneesIntrouvables(ticker)
            return series[ticker], pd.Series(dtype=float)

        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            (r / "positions.csv").write_text(ENTETE + positions, encoding="utf-8")
            with mock.patch.multiple(config, ROOT_DIR=r, RAPPORTS_DIR=r / "rapports", CACHE_DIR=r / "cache",
                                     POSITIONS_CSV=r / "positions.csv",
                                     STRATEGIE_FILE=r / "strategie.md", NOTES_FILE=r / "notes_positions.json",
                                     VAR_HISTORY_FILE=r / "rapports" / "historique_var.json"), \
                 mock.patch.object(rm, "historique_et_dividendes", faux), \
                 mock.patch.object(gen, "notifier_macos") as notif:
                gen.generer()
                data, avertissements, _ = dl.charger_rapport(dl.trouver_dernier_rapport_json(r))
            md = next((r / "rapports").glob("rapport_*.md")).read_text(encoding="utf-8")
        return data, md, avertissements, notif.call_args.args[2]

    @staticmethod
    def _serie(graine, n=1300, fin=None, calme_a_la_fin=False):
        """Cours simulés jusqu'à `fin` (aujourd'hui par défaut) ; option : 65 derniers jours très calmes."""
        vol = np.full(n, 0.015)
        if calme_a_la_fin:
            vol[-65:] = 0.003
        r = np.random.default_rng(graine).normal(0, 1, n) * vol
        return pd.Series(50 * np.exp(np.cumsum(r)), index=pd.bdate_range(end=fin or date.today(), periods=n))

    LIGNES = ("EWLD.PA,World,etf,100,25,Multi_Sectoriel,Monde,non\n"
              "GTT.PA,Gaztransport,action,{q},50,Energie,France,non\n")

    def test_ligne_recente_ne_raccourcit_pas_l_historique(self):
        monde = self._serie(1, calme_a_la_fin=True)
        vols = []
        for n in (55, 65, 120, 200):
            data, _, avertissements, _ = self._generer(
                {"EWLD.PA": monde, "GTT.PA": self._serie(2, n)}, self.LIGNES.format(q=5))
            self.assertGreater(data["methodologie"]["observations_analyse"], 240)
            self.assertGreater(len(data["courbe_nav"]["dates"]), 240)
            self.assertFalse([a for a in avertissements if "jours" in a])
            vols.append(data["metriques_globales"]["volatilite_portefeuille"])
        self.assertLess(max(vols) / min(vols), 1.15)  # pas de saut selon l'ancienneté de la ligne

    def test_historique_reduit_par_une_ligne_recente_majoritaire_est_signale(self):
        data, _, avertissements, _ = self._generer(
            {"EWLD.PA": self._serie(1), "GTT.PA": self._serie(2, 65)}, self.LIGNES.format(q=1000))
        self.assertLess(data["methodologie"]["observations_analyse"], 70)
        self.assertTrue([a for a in avertissements if "calculés sur" in a])

    def test_historiques_complets_sans_avertissement(self):
        data, _, avertissements, alertes = self._generer(
            {"EWLD.PA": self._serie(1), "GTT.PA": self._serie(2)}, self.LIGNES.format(q=5))
        self.assertEqual(data["avertissements"], [])
        self.assertFalse([a for a in avertissements if "ours" in a])
        self.assertFalse([a for a in alertes if "cours du" in a])
        self.assertIn("communs à toutes les lignes", data["methodologie"]["correlation"])

    def test_cours_arrete_signale_partout(self):
        fin = (pd.Timestamp(date.today()) - pd.offsets.BDay(130)).date()
        data, md, avertissements, alertes = self._generer(
            {"EWLD.PA": self._serie(1), "GTT.PA": self._serie(2, fin=fin)}, self.LIGNES.format(q=5))
        self.assertEqual(data["positions"][1]["date_cours"], fin.isoformat())
        for texte in (" ".join(avertissements), md):
            self.assertIn("Cours périmés", texte)
            self.assertIn(f"{fin:%d/%m/%Y}", texte)
        self.assertTrue([a for a in alertes if "Gaztransport" in a and "cours du" in a])
        # Le reste du portefeuille reste mesuré jusqu'à aujourd'hui, sur un an
        self.assertGreater(date.fromisoformat(data["courbe_nav"]["dates"][-1]), date.today() - timedelta(days=5))
        self.assertGreater(date.fromisoformat(data["courbe_nav"]["dates"][0]), date.today() - timedelta(days=370))

    def test_cours_arrete_depuis_plus_d_un_an(self):
        fin = (pd.Timestamp(date.today()) - pd.offsets.BDay(400)).date()
        data, _, avertissements, _ = self._generer(
            {"EWLD.PA": self._serie(1), "GTT.PA": self._serie(2, fin=fin)}, self.LIGNES.format(q=5))
        self.assertIn("Cours périmés", " ".join(avertissements))
        self.assertGreater(data["methodologie"]["observations_analyse"], 240)

    def test_long_week_end_non_signale(self):
        jour = date(2027, 3, 30)  # mardi de Pâques : dernière clôture le jeudi 25 mars
        self.assertEqual(gen.cours_perimes([{"ticker": "X", "nom": "X", "date_cours": "2027-03-25"},
                                            {"ticker": "CASH", "nom": "Euros", "date_cours": None}], jour), [])


class PrecisionDesNombres(unittest.TestCase):
    """B2 : enregistrer ne doit jamais arrondir une quantité ou un prix."""

    def test_aucun_arrondi(self):
        for saisi, attendu in (("0.12345678", "0.12345678"), ("1234.567", "1234.567"), ("1234567", "1234567"),
                               ("84532,17", "84532.17"), ("12 345,67", "12345.67"), ("0.00000012", "0.00000012"),
                               ("10.0", "10"), ("100", "100"), ("0", "0"), ("1e-7", "0.0000001")):
            with self.subTest(saisi=saisi):
                lignes, erreurs = pcsv.valider_lignes([{"ticker": "X", "quantite": saisi, "prix_achat": saisi}])
                self.assertEqual(erreurs, [])
                self.assertEqual((lignes[0]["quantite"], lignes[0]["prix_achat"]), (attendu, attendu))

    def test_valeurs_invalides_toujours_refusees(self):
        for saisi in ("abc", "-1", "nan", "inf", "-inf", "1.234,56"):
            with self.subTest(saisi=saisi):
                self.assertTrue(pcsv.valider_lignes([{"ticker": "X", "quantite": saisi}])[1])

    def test_enregistrer_une_ligne_ne_modifie_pas_les_autres(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "positions.csv"
            p.write_text(ENTETE + "BTC-EUR,Bitcoin,crypto,0.12345678,84532.17,Crypto,Monde,non\n"
                                  "GLE.PA,GLE,action,1,50,Banque,France,non\n", encoding="utf-8")
            lignes = pcsv.lire_lignes(p)
            lignes[1]["quantite"] = "2"
            self.assertTrue(pcsv.sauvegarder_lignes(lignes, p, Path(tmp) / "s")["success"])
            self.assertIn("0.12345678,84532.17", p.read_text(encoding="utf-8"))


class FichierIllisible(unittest.TestCase):
    """B5 : un positions.csv illisible ne doit ni paraître vide, ni être écrasé."""

    def test_lecture_signalee_et_ecriture_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "positions.csv"
            contenu = (ENTETE + "GLE.PA,Société,action,1,50,Banque,France,non\n").encode("cp1252")
            p.write_bytes(contenu)
            with self.assertRaises(pcsv.PositionsIllisibles) as ctx:
                pcsv.lire_lignes(p)
            self.assertIn("UTF-8", str(ctx.exception))
            res = pcsv.sauvegarder_lignes([{"ticker": "X", "quantite": "1"}], p, Path(tmp) / "s")
            self.assertFalse(res["success"])
            self.assertIn("UTF-8", res["error"])
            self.assertEqual(p.read_bytes(), contenu)

    def test_fichier_absent_reste_une_liste_vide(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "positions.csv"
            self.assertEqual(pcsv.lire_lignes(p), [])
            self.assertTrue(pcsv.sauvegarder_lignes([{"ticker": "X", "quantite": "1"}], p, Path(tmp) / "s")["success"])


LIGNE_GLE = "GLE.PA,GLE,action,1,50,Banque,France,non\n"
LIGNE_COFACE = "COFA.PA,Coface,action,2,30,Assurance,France,non\n"


class ModificationExterne(unittest.TestCase):
    """B6 : l'éditeur n'écrase pas une modification faite hors de l'app."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p, self.s = Path(tmp.name) / "positions.csv", Path(tmp.name) / "s"
        self.p.write_text(ENTETE + LIGNE_GLE, encoding="utf-8")

    def test_enregistrement_refuse_si_le_fichier_a_change(self):
        lignes, version = pcsv.lire_lignes_et_version(self.p)
        self.p.write_text(ENTETE + LIGNE_GLE + LIGNE_COFACE, encoding="utf-8")
        lignes[0]["quantite"] = "3"
        res = pcsv.sauvegarder_lignes(lignes, self.p, self.s, version_attendue=version)
        self.assertFalse(res["success"])
        self.assertTrue(res["conflit"])
        self.assertEqual(self.p.read_text(encoding="utf-8"), ENTETE + LIGNE_GLE + LIGNE_COFACE)

    def test_enregistrements_successifs_acceptes(self):
        lignes, version = pcsv.lire_lignes_et_version(self.p)
        for q in ("3", "3", "4"):  # y compris un enregistrement sans changement
            lignes[0]["quantite"] = q
            res = pcsv.sauvegarder_lignes(lignes, self.p, self.s, version_attendue=version)
            self.assertTrue(res["success"], res)
            version = res["version"]
        self.assertEqual(pcsv.lire_lignes_et_version(self.p), (lignes, version))

    def test_fins_de_ligne_windows_sans_faux_conflit(self):
        self.p.write_bytes((ENTETE + LIGNE_GLE).replace("\n", "\r\n").encode("utf-8-sig"))
        lignes, version = pcsv.lire_lignes_et_version(self.p)
        lignes[0]["quantite"] = "3"
        self.assertTrue(pcsv.sauvegarder_lignes(lignes, self.p, self.s, version_attendue=version)["success"])

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_api_du_dashboard(self):
        from dashboard import app
        with mock.patch.multiple(config, POSITIONS_CSV=self.p, BACKUPS_DIR=self.s):
            api = app.DashboardAPI()
            nouvelle = [{"ticker": "X", "quantite": "1"}]
            self.assertTrue(api.save_positions_rows(nouvelle)["conflit"])  # jamais lu : rien n'est écrasé
            lignes = api.get_positions_rows()
            lignes[0]["quantite"] = "3"
            self.assertTrue(api.save_positions_rows(lignes)["success"])
            lignes[0]["quantite"] = "4"
            self.assertTrue(api.save_positions_rows(lignes)["success"])
            self.p.write_text(ENTETE + LIGNE_COFACE, encoding="utf-8")
            self.assertTrue(api.save_positions_rows(lignes)["conflit"])
            self.assertEqual([l["ticker"] for l in api.get_positions_rows()], ["COFA.PA"])
            self.assertTrue(api.save_positions_rows(nouvelle)["success"])
            # Fichier devenu illisible puis réparé hors de l'app : les lignes en mémoire ne le remplacent pas
            self.p.write_bytes("ticker,nom\nGLE.PA,Société\n".encode("cp1252"))
            with self.assertRaises(pcsv.PositionsIllisibles):
                api.get_positions_rows()
            self.p.write_text(ENTETE + LIGNE_GLE, encoding="utf-8")
            self.assertTrue(api.save_positions_rows(nouvelle)["conflit"])


class SauvegardePrealable(unittest.TestCase):
    """B10 : aucune écriture sans sauvegarde, et aucune sauvegarde écrasée par la suivante."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p, self.s = Path(tmp.name) / "positions.csv", Path(tmp.name) / "s"
        self.p.write_text(ENTETE + LIGNE_GLE, encoding="utf-8")

    def _enregistrer(self, quantite):
        return pcsv.sauvegarder_lignes([{"ticker": "GLE.PA", "quantite": quantite}], self.p, self.s)

    def test_ecriture_annulee_si_sauvegarde_impossible(self):
        self.s.write_text("un fichier à la place du dossier")
        res = self._enregistrer("9")
        self.assertFalse(res["success"])
        self.assertIn("auvegarde", res["error"])
        self.assertEqual(self.p.read_text(encoding="utf-8"), ENTETE + LIGNE_GLE)

    def test_copie_interrompue_sans_reste(self):
        def copie_partielle(_source, cible):
            Path(cible).write_text("tick")
            raise OSError("disque plein")
        with mock.patch.object(io_utils.shutil, "copy2", copie_partielle):
            self.assertFalse(self._enregistrer("9")["success"])
        self.assertEqual(list(self.s.glob("*")), [])

    def test_une_sauvegarde_par_enregistrement(self):
        for q in "234":
            self.assertTrue(self._enregistrer(q)["success"])
        contenus = [pcsv.lire_lignes(f)[0]["quantite"] for f in sorted(self.s.glob("*.csv"))]
        self.assertEqual(contenus, ["1", "2", "3"])

    def test_rotation_garde_les_plus_recentes(self):
        self.s.mkdir()
        for i in range(config.NB_SAUVEGARDES_MAX):  # noms de l'ancien format, sans microsecondes
            (self.s / f"positions_20200101_0000{i:02d}.csv").write_text("ancien")
        self._enregistrer("2")
        noms = sorted(f.name for f in self.s.glob("*.csv"))
        self.assertEqual(len(noms), config.NB_SAUVEGARDES_MAX)
        self.assertNotIn("positions_20200101_000000.csv", noms)
        self.assertEqual(pcsv.lire_lignes(self.s / noms[-1])[0]["quantite"], "1")

    def test_rotation_impossible_ne_bloque_pas(self):
        self.s.mkdir()
        for i in range(config.NB_SAUVEGARDES_MAX):
            (self.s / f"positions_20200101_0000{i:02d}.csv").write_text("ancien")
        with mock.patch.object(Path, "unlink", side_effect=OSError("refusé")):
            self.assertTrue(self._enregistrer("2")["success"])


LIGNE_BTC = "BTC-EUR,Bitcoin,crypto,0.1,50000,Crypto,Monde,non\n"


class CasseDesTickers(unittest.TestCase):
    def test_minuscules_reunies(self):
        """« rms.pa » saisi à la main dans le CSV : même ligne que « RMS.PA », et « cash » reste des liquidités."""
        lignes, erreurs = pcsv.valider_lignes([{"ticker": t, "quantite": "1", "prix_achat": "1"} for t in (" rms.pa ", "RMS.PA", "cash")])
        self.assertEqual((erreurs, [l["ticker"] for l in lignes]), ([], ["RMS.PA", "RMS.PA", "CASH"]))


class PositionsInvalides(unittest.TestCase):
    """B7, B14, B16 : une ligne invalide bloque le rapport en étant désignée, au lieu de fausser le total."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name) / "positions.csv"
        patch = mock.patch.object(config, "POSITIONS_CSV", self.p)
        patch.start()
        self.addCleanup(patch.stop)

    def _charger(self, lignes, entete=ENTETE, charger=gen.charger_positions):
        self.p.write_text(entete + lignes, encoding="utf-8")
        return charger()

    def _erreur(self, lignes, charger=gen.charger_positions):
        with self.assertRaises(SystemExit) as ctx:
            self._charger(lignes, charger=charger)
        return str(ctx.exception)

    def test_virgule_decimale_entre_guillemets_acceptee(self):
        df = self._charger('GTT.PA,Gaztransport,action,"12,5","1 050,25",Energie,France,non\n')
        self.assertEqual((df["quantite"].iloc[0], df["prix_achat"].iloc[0]), (12.5, 1050.25))

    def test_quantite_vide_texte_ou_negative_refusee(self):
        for quantite in ("", "abc", "-3"):
            with self.subTest(quantite=quantite):
                message = self._erreur(LIGNE_GLE + f"GTT.PA,Gaztransport,action,{quantite},50,Energie,France,non\n")
                self.assertIn("Ligne 2 (GTT.PA)", message)

    def test_prix_achat_invalide_refuse_mais_vide_ou_quantite_nulle_acceptes(self):
        self.assertIn("prix d'achat", self._erreur("GTT.PA,Gaztransport,action,1,abc,Energie,France,non\n"))
        df = self._charger("GTT.PA,Gaztransport,action,0,,Energie,France,non\n")
        self.assertEqual(df["quantite"].iloc[0], 0)
        self.assertTrue(np.isnan(df["prix_achat"].iloc[0]))

    def test_numero_de_ligne_exact_malgre_une_crypto_exclue(self):
        self.assertIn("Ligne 3 (COFA.PA)", self._erreur(LIGNE_BTC + LIGNE_GLE + "COFA.PA,Coface,action,,30,Assurance,France,non\n"))

    def test_chaque_rapport_ignore_les_erreurs_de_l_autre(self):
        btc_invalide = "BTC-EUR,Bitcoin,crypto,,50000,Crypto,Monde,non\n"
        self.assertEqual(self._charger(btc_invalide + LIGNE_GLE)["ticker"].tolist(), ["GLE.PA"])
        self.assertIn("Ligne 1 (BTC-EUR)", self._erreur(btc_invalide + LIGNE_GLE, gen_crypto.charger_lignes_crypto))
        df = self._charger(LIGNE_BTC + "GTT.PA,Gaztransport,action,,50,Energie,France,non\n",
                           charger=gen_crypto.charger_lignes_crypto)
        self.assertEqual(df["ticker"].tolist(), ["BTC-EUR"])

    def test_virgule_sans_guillemets_refusee_partout(self):
        decalee = "EWLD.PA,World,etf,12,5,25,Multi_Sectoriel,Monde,non\n"
        for lignes, numero in ((decalee, 2), (LIGNE_GLE + decalee, 3)):
            for charger in (gen.charger_positions, gen_crypto.charger_lignes_crypto):
                with self.subTest(numero=numero, charger=charger.__module__):
                    message = self._erreur(lignes, charger)
                    self.assertIn(f"ligne {numero} du fichier (EWLD.PA)", message)
        with self.assertRaises(pcsv.PositionsIllisibles):  # l'éditeur ne perd plus la dernière colonne en silence
            pcsv.lire_lignes_et_version(self.p)

    def test_espaces_apres_les_virgules_toujours_acceptes(self):
        df = self._charger('GTT.PA, Gaztransport, action, "12,5", 50, Energie, France, non\n', ENTETE.replace(",", ", "))
        self.assertEqual((df["nom"].iloc[0], df["quantite"].iloc[0]), ("Gaztransport", 12.5))

    def test_fichier_absent_ou_colonne_manquante(self):
        with self.assertRaises(SystemExit) as ctx:
            gen.charger_positions()
        self.assertIn("absent ou vide", str(ctx.exception))
        with self.assertRaises(SystemExit) as ctx:
            self._charger("GLE.PA,1\n", "ticker,quantite\n")
        self.assertIn("prix_achat", str(ctx.exception))

    def test_points_virgules_expliques(self):
        for ligne in ("GTT.PA;Gaztransport;action;12;50;Energie;France;non\n", "GTT.PA;Gaztransport;action;12,5;50,1;Energie;France;non\n"):
            with self.subTest(ligne=ligne), self.assertRaisesRegex(SystemExit, "points-virgules"):
                self._charger(ligne, ENTETE.replace(",", ";"))

    def test_cryptos_seules(self):
        vide = pd.DataFrame({c: pd.Series(dtype=float) for c in sorted(gen.COLONNES_REQUISES)})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "RAPPORTS_DIR", Path(tmp)), \
                mock.patch.object(gen, "charger_positions", return_value=vide), \
                mock.patch.object(gen, "telecharger_historiques_et_dividendes", side_effect=AssertionError("rien à télécharger")), \
                self.assertRaisesRegex(SystemExit, "page Crypto"):
            gen.generer()


class DevisesNonConverties(unittest.TestCase):
    """B8 : un cours qui n'a pas pu être converti en euros n'est jamais compté comme des euros."""

    def _yfinance(self, devise, taux=None):
        idx = pd.bdate_range(end="2026-12-23", periods=30)

        def ticker(nom):
            close = taux if nom == "EURUSD=X" else 100.0
            df = pd.DataFrame() if close is None else pd.DataFrame({"Close": [close] * 30}, index=idx)
            return types.SimpleNamespace(history=lambda **_k: df, fast_info=types.SimpleNamespace(currency=devise))
        return mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=ticker)})

    def test_conversion_impossible_signalee(self):
        for devise, attendu in (("USD", "EUR/USD"), ("GBp", "GBp"), ("CHF", "CHF")):
            for lire in (rm.historique_et_dividendes, rm.historique_prix):
                with self.subTest(devise=devise, lire=lire.__name__), self._yfinance(devise):
                    with self.assertRaises(rm.DonneesIntrouvables) as ctx:
                        lire("XYZ", "1y")
                    self.assertIn("XYZ", str(ctx.exception))
                    self.assertIn(attendu, str(ctx.exception))

    def test_euros_et_dollars_convertis_inchanges(self):
        for devise, attendu in (("EUR", 100.0), ("USD", 80.0)):
            with self.subTest(devise=devise), self._yfinance(devise, taux=1.25):
                self.assertAlmostEqual(rm.historique_prix("XYZ", "1y").iloc[-1], attendu)


RAPPORT_VALIDE = {"date": "2026-12-22", "metriques_globales": {"valeur_totale": 100.0},
                  "positions": [{"ticker": "GLE.PA", "valeur": 100.0}]}


class RapportAbime(unittest.TestCase):
    """B9, B15 : un rapport tronqué ou mal structuré ne masque ni le précédent, ni l'historique."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "rapports").mkdir()

    def _ecrire(self, jour, texte):
        (self.racine / "rapports" / f"data_dashboard_2026-12-{jour}_180000.json").write_text(texte, encoding="utf-8")

    def test_repli_sur_le_dernier_rapport_valide(self):
        self._ecrire(21, json.dumps({**RAPPORT_VALIDE, "date": "2026-12-21"}))
        self._ecrire(22, json.dumps(RAPPORT_VALIDE))
        for abime in ("[]", '{"date":', "{}"):
            with self.subTest(abime=abime):
                self._ecrire(23, abime)
                data, avertissements, chemin = dl.charger_dernier_rapport(self.racine)
                self.assertEqual((data["date"], chemin.name), ("2026-12-22", "data_dashboard_2026-12-22_180000.json"))
                self.assertIn("data_dashboard_2026-12-23_180000.json", avertissements[0])

    def test_aucun_avertissement_de_repli_si_le_dernier_est_valide(self):
        self._ecrire(21, "[]")
        self._ecrire(22, json.dumps(RAPPORT_VALIDE))
        _, avertissements, _ = dl.charger_dernier_rapport(self.racine)
        self.assertFalse([a for a in avertissements if "inutilisable" in a])

    def test_erreur_conservee_sans_rapport_valide(self):
        with self.assertRaises(dl.RapportError) as ctx:
            dl.charger_dernier_rapport(self.racine)
        self.assertEqual(ctx.exception.code, "absent")
        self._ecrire(23, '{"date":')
        with self.assertRaises(dl.RapportError) as ctx:
            dl.charger_dernier_rapport(self.racine)
        self.assertEqual(ctx.exception.code, "illisible")

    def test_historique_ignore_un_rapport_mal_structure(self):
        self._ecrire(22, json.dumps(RAPPORT_VALIDE))
        self._ecrire(23, "[]")
        self._ecrire(24, '{"metriques_globales": [], "positions": []}')
        self.assertEqual([r["date"] for r in dl.charger_historique_rapports(self.racine)], ["2026-12-22"])

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_api_affiche_le_rapport_precedent(self):
        from dashboard import app
        self._ecrire(22, json.dumps(RAPPORT_VALIDE))
        self._ecrire(23, '{"date":')
        with mock.patch.multiple(config, ROOT_DIR=self.racine, RAPPORTS_DIR=self.racine / "rapports",
                                 STRATEGIE_FILE=self.racine / "strategie.md", NOTES_FILE=self.racine / "notes_positions.json",
                                 VAR_HISTORY_FILE=self.racine / "rapports" / "historique_var.json"):
            payload = app.DashboardAPI().get_data()
        self.assertTrue(payload["status"]["ok"])
        self.assertEqual(payload["status"]["report_date"], "2026-12-22")
        self.assertIn("inutilisable", payload["status"]["warnings"][0])


class RapportGenere(unittest.TestCase):
    """B9, B11 à B13 : écriture atomique, noms et secteurs vides, perte du premier jour."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine, self.cours = Path(tmp.name), 100.0 + np.sin(np.arange(200))

        def faux(ticker, periode, fx_close=None):
            idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=len(self.cours))
            return pd.Series(self.cours, index=idx), pd.Series(dtype=float)

        self.notif = mock.Mock()
        for p in (mock.patch.multiple(config, ROOT_DIR=self.racine, RAPPORTS_DIR=self.racine / "rapports",
                                      CACHE_DIR=self.racine / "cache", POSITIONS_CSV=self.racine / "positions.csv",
                                      STRATEGIE_FILE=self.racine / "strategie.md", NOTES_FILE=self.racine / "notes_positions.json",
                                      VAR_HISTORY_FILE=self.racine / "rapports" / "historique_var.json"),
                  mock.patch.object(rm, "historique_et_dividendes", faux),
                  mock.patch.object(gen.subprocess, "run", self.notif)):
            p.start()
            self.addCleanup(p.stop)

    def _generer(self, lignes):
        (self.racine / "positions.csv").write_text(ENTETE + lignes, encoding="utf-8")
        gen.generer()
        return dl.charger_dernier_rapport(self.racine)[0]

    def test_nom_vide_remplace_par_le_ticker(self):
        data = self._generer("GTT.PA,,action,3,500,Energie,France,non\n")  # en alerte : perte de 80 %
        self.assertEqual(data["positions"][0]["nom"], "GTT.PA")
        if sys.platform == "darwin":
            self.assertIn("GTT.PA", self.notif.call_args.args[0][-1])

    def test_secteur_et_zone_vides_comptes(self):
        data = self._generer(LIGNE_GLE + "GTT.PA,Gaztransport,action,3,50,,,non\n")
        for exposition in (data["exposition_secteur"], data["exposition_zone"]):
            self.assertIn("Non classé", exposition)
            self.assertAlmostEqual(sum(exposition.values()), data["metriques_globales"]["valeur_totale"], places=2)

    def test_baisse_maximale_compte_le_premier_jour(self):
        self.cours = np.array([100.0] + [80.0] * 60)
        data = self._generer(LIGNE_GLE)
        self.assertAlmostEqual(data["metriques_globales"]["max_drawdown_portefeuille"], -20.0, places=2)

    def test_performance_hors_liquidites(self):
        self.cours = np.full(200, 60.0)  # GLE achetée 50 : +20 %
        for ticker in ("CASH", "cash"):
            with self.subTest(ticker=ticker):
                mg = self._generer(LIGNE_GLE + f"{ticker},Euros,Liquidités,1000,1,Cash,Cash,non\n")["metriques_globales"]
                self.assertEqual((mg["performance_globale"], mg["plus_value"], mg["valeur_achat"]), (20.0, 10.0, 50.0))
                self.assertEqual(mg["valeur_totale"], 1060.0)  # les liquidités restent dans la valeur totale

    def test_portefeuille_de_liquidites_seules(self):
        mg = self._generer("CASH,Euros,Liquidités,1000,1,Cash,Cash,non\n")["metriques_globales"]
        self.assertEqual(mg["valeur_totale"], 1000.0)
        for cle in ("performance_globale", "plus_value", "valeur_achat"):  # aucun placement : rien à mesurer
            self.assertIsNone(mg[cle])

    def test_prix_d_achat_absent(self):
        """BUG-12 : « — » si rien n'est mesurable, et lignes exclues citées."""
        self.cours = np.full(200, 60.0)
        sans_prix = "GTT.PA,Gaztransport,action,3,,Energie,France,non\n"
        data = self._generer(sans_prix)
        self.assertIsNone(data["metriques_globales"]["performance_globale"])
        md = next((self.racine / "rapports").glob("rapport_*.md")).read_text(encoding="utf-8")
        self.assertIn("(hors liquidités)** : —", md)
        self.assertNotIn("| nan |", md)
        data = self._generer(LIGNE_GLE + sans_prix)
        self.assertEqual(data["metriques_globales"]["performance_globale"], 20.0)
        self.assertTrue([a for a in data["avertissements"] if "Prix d'achat absent" in a and "Gaztransport (GTT.PA)" in a])
        self.assertFalse([a for a in data["avertissements"] if "GLE" in a and "Prix d'achat" in a])

    def test_liquidites_dont_le_ticker_n_est_pas_cash(self):
        """BUG-10 : un livret est compté à 1 € l'unité, sans cours à télécharger."""
        self.cours = np.full(200, 60.0)
        for type_ligne in ("Liquidités", "cash"):
            with self.subTest(type=type_ligne):
                data = self._generer(LIGNE_GLE + f"LIVRET A,Livret,{type_ligne},1000,1,Cash,Cash,non\n")
                mg = data["metriques_globales"]
                self.assertEqual((mg["valeur_totale"], mg["performance_globale"]), (1060.0, 20.0))
                self.assertEqual([(p["ticker"], p["nom"]) for p in data["positions"]][1], ("CASH", "Livret"))

    def test_liquidites_avec_un_prix_refusees(self):
        ligne = {"ticker": "LIVRET A", "nom": "Livret", "type": "Liquidités", "quantite": "1", "prix_achat": "1000"}
        self.assertIn("solde en quantité", " ".join(pcsv.valider_lignes([ligne])[1]))
        for correcte in ({"quantite": "1000", "prix_achat": "1.00"}, {"prix_achat": ""}, {"type": "etf"}):
            with self.subTest(correcte=correcte):
                self.assertEqual(pcsv.valider_lignes([{**ligne, **correcte}])[1], [])

    def test_ecriture_interrompue_ne_laisse_aucun_rapport_tronque(self):
        with mock.patch("dashboard.io_utils.os.replace", side_effect=OSError("disque plein")):
            with self.assertRaises(OSError):
                self._generer(LIGNE_GLE)
        self.assertEqual([f.name for f in (self.racine / "rapports").iterdir()], [])


class FichiersPrives(unittest.TestCase):
    """S1 : rapports, journaux et caches ne sont lisibles que par leur propriétaire."""

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))  # droits habituels de macOS, rétablis après le test
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name) / "logs"

    def _creer(self, *_args, **_options):
        self.dossier.mkdir()
        (self.dossier / "journal.log").write_text("x")

    def _verifier(self):
        self.assertEqual(self.dossier.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.dossier / "journal.log").stat().st_mode & 0o777, 0o600)

    def test_generateurs(self):
        for module in (gen, gen_crypto):
            with self.subTest(module=module.__name__), mock.patch.object(module, "configurer_logging", self._creer), \
                    mock.patch.object(module, "verrou_exclusif", contextlib.nullcontext), \
                    mock.patch.object(module, "generer"), mock.patch.object(sys, "argv", ["x"]):
                os.umask(0o022)
                module.main()
                self._verifier()
                shutil.rmtree(self.dossier)

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_application(self):
        from dashboard import app
        with mock.patch.object(config, "configurer_logging", self._creer), \
                mock.patch.object(app, "_identite_macos"), mock.patch.object(app, "webview"):
            app.main()
        self._verifier()


class BenchmarkPerime(unittest.TestCase):
    """BUG-09 : un benchmark dont les cours se sont arrêtés est écarté, ou signalé s'il n'y en a pas d'autre."""

    AUJ = date(2026, 12, 24)

    def _choisir(self, **fins):
        historiques = {t: pd.Series(1.0, index=pd.bdate_range(end=f, periods=5)) if f else rm.DonneesIntrouvables(t)
                       for t, f in fins.items()}
        return gen.choisir_benchmark(historiques, list(fins), self.AUJ)

    def test_choix(self):
        self.assertEqual(self._choisir(A="2026-12-23", B="2026-12-23"), ("A", None))
        self.assertEqual(self._choisir(A="2026-06-25", B="2026-12-23"), ("B", None))
        self.assertEqual(self._choisir(A=None, B="2026-12-23"), ("B", None))
        self.assertEqual(self._choisir(A=None, B=None), (None, None))
        choix, avertissement = self._choisir(A="2026-06-25", B=None)
        self.assertEqual(choix, "A")
        self.assertIn("25/06/2026", avertissement)


class DividendeAnniversaire(unittest.TestCase):
    """BUG-13 : ni double compte ni zéro autour de la date anniversaire d'un versement."""

    def _nb(self, dates, jour):
        return dv.versements_12m([(d, 1.0) for d in dates], jour)[1]

    def test_annuel(self):
        avance = [(date(2025, 5, 28), 4.79), (date(2026, 5, 20), 5.0)]
        self.assertEqual(dv.versements_12m(avance, date(2026, 5, 19))[0], 4.79)
        self.assertEqual(dv.versements_12m(avance, date(2026, 5, 22)), (5.0, 1, "2026-05-20"))
        retard = [(date(2025, 5, 20), 4.79), (date(2026, 5, 28), 5.0)]
        self.assertEqual(dv.versements_12m(retard, date(2026, 5, 24)), (4.79, 1, "2025-05-20"))
        self.assertEqual(dv.versements_12m(retard, date(2026, 5, 28)), (5.0, 1, "2026-05-28"))

    def test_nombre_constant_quel_que_soit_le_jour(self):
        gigue = np.random.default_rng(3)
        for par_an, ecart in ((1, 15), (2, 10), (4, 7), (12, 3)):
            dates = [(pd.Timestamp("2020-01-20") + pd.DateOffset(months=12 // par_an * i)
                      + pd.Timedelta(days=int(gigue.integers(-ecart, ecart + 1)))).date() for i in range(7 * par_an)]
            comptes = {self._nb(dates, date(2023, 3, 1) + timedelta(days=j)) for j in range(1000)}
            with self.subTest(par_an=par_an):
                self.assertEqual(comptes, {par_an})

    def test_versements_arretes(self):
        self.assertEqual(self._nb([date(2024, 5, 20), date(2025, 5, 20)], date(2026, 8, 1)), 0)


class CourbeCrypto(unittest.TestCase):
    """BUG-16 : une crypto récente ne raccourcit pas la courbe des autres."""

    JOURS = pd.bdate_range(end="2026-12-23", periods=260)

    def _series(self, n, final, graine):
        cours = np.exp(np.cumsum(np.random.default_rng(graine).normal(0, 0.03, n)))
        return pd.Series(cours / cours[-1] * final, index=self.JOURS[-n:])

    def test_historiques_complets_inchanges(self):
        panier = pd.DataFrame({"A": self._series(260, 100, 1), "B": self._series(260, 50, 2)})
        pd.testing.assert_series_equal(gen_crypto.valeur_panier(panier), panier.sum(axis=1), check_freq=False)

    def test_ligne_recente(self):
        ancienne, recente = self._series(260, 100, 1), self._series(12, 50, 2)
        courbe = gen_crypto.valeur_panier(pd.DataFrame({"A": ancienne, "B": recente}))
        self.assertEqual(len(courbe), 260)
        np.testing.assert_allclose(courbe.iloc[-12:], ancienne.iloc[-12:] + recente)
        np.testing.assert_allclose(courbe.iloc[:-12].pct_change().dropna(), ancienne.iloc[:-12].pct_change().dropna())

    def test_ligne_recente_majoritaire(self):
        courbe = gen_crypto.valeur_panier(pd.DataFrame({"A": self._series(260, 10, 1), "B": self._series(12, 500, 2)}))
        self.assertEqual((len(courbe), round(courbe.iloc[-1], 6)), (12, 510.0))


class HistoriqueIllisible(unittest.TestCase):
    """BUG-17 : un historique inaccessible n'est pas réécrit ; un historique abîmé est mis de côté."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "rapports").mkdir()
        (self.racine / "rapports" / "data_dashboard_2026-12-22_180000.json").write_text(json.dumps(RAPPORT_VALIDE))

    def _cas(self):
        d = self.racine / "rapports"
        yield d / "historique_var.json", lambda: dl.mettre_a_jour_historique_var("2026-12-23", 1.5, d / "historique_var.json")
        yield d / "historique_rapports.json", lambda: dl.charger_historique_rapports(self.racine)

    def test_abime_mis_de_cote(self):
        for chemin, maj in self._cas():
            for abime in ('{"2020-01-01": 1.2, ', "[]"):
                with self.subTest(fichier=chemin.name, abime=abime):
                    chemin.write_text(abime, encoding="utf-8")
                    self.assertEqual(len(maj()), 1)
                    copies = list(chemin.parent.glob(chemin.name + ".abime-*"))
                    self.assertEqual([c.read_text(encoding="utf-8") for c in copies], [abime])
                    self.assertEqual(len(json.loads(chemin.read_text(encoding="utf-8"))), 1)
                    copies[0].unlink()

    def test_inaccessible_laisse_tel_quel(self):
        lire = Path.read_text
        for chemin, maj in self._cas():
            with self.subTest(fichier=chemin.name):
                chemin.write_text('{"2020-01-01": 1.2}', encoding="utf-8")

                def refus(p, *a, _chemin=chemin, **k):
                    if p == _chemin:
                        raise PermissionError("verrouillé")
                    return lire(p, *a, **k)
                with mock.patch.object(Path, "read_text", refus):
                    maj()
                self.assertEqual(chemin.read_text(encoding="utf-8"), '{"2020-01-01": 1.2}')


class CacheActualites(unittest.TestCase):
    """BUG-15 : le cache du jour dépend des lignes demandées et n'est pas créé si un ticker a échoué."""

    def test_cache_du_jour(self):
        appels, en_panne = [], set()

        def fetch(ticker, _n):
            appels.append(ticker)
            if ticker in en_panne:
                raise RuntimeError("délai")
            return [ticker]

        def analyse(t):
            return {"titre": t, "url": f"https://x/{t}", "date": "2026-12-24"}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.multiple(config, NEWS_CACHE_FILE=Path(tmp) / "news.json", MARKETAUX_API_KEY=""), \
                mock.patch.dict(actualites.FOURNISSEURS, {"yfinance": (fetch, analyse)}):
            def demander(*tickers):
                appels.clear()
                res = actualites.recuperer_actualites(list(tickers))
                return sorted(t for i in res["items"] for t in i["tickers"]), len(appels)
            en_panne.add("B")
            self.assertEqual(demander("A", "B"), (["A"], 2))
            en_panne.clear()
            self.assertEqual(demander("A", "B"), (["A", "B"], 2))  # résultat partiel non conservé
            self.assertEqual(demander("B", "A"), (["A", "B"], 0))  # mêmes lignes : cache
            self.assertEqual(demander("C"), (["C"], 1))


@unittest.skipUnless(sys.platform == "darwin" and Path("/bin/bash").exists(), "script macOS")
class Reparer(unittest.TestCase):
    """BUG-18 : relancer « Réparer » après une interruption ne supprime pas le dernier environnement complet."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name) / "projet"
        (self.r / "outils").mkdir(parents=True)
        self.script = self.r / "outils" / "Réparer (nouveau Mac).command"
        shutil.copy(Path(gen.__file__).parent / "outils" / self.script.name, self.script)
        self.home = Path(tmp.name) / "home"
        # Faux Python : crée un venv factice, dont le pip échoue si le fichier « hors_ligne » existe
        self._executable(self.home / ".homebrew/bin/python3", 'if [ "$2" = venv ]; then mkdir -p "$3/bin"; '
                         'printf \'#!/bin/bash\\n[ ! -e hors_ligne ]\\n\' > "$3/bin/python"; chmod +x "$3/bin/python"; fi')
        self._executable(self.home / "bin/open", "exit 0")

    @staticmethod
    def _executable(chemin, corps):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(f"#!/bin/bash\n{corps}\n", encoding="utf-8")
        chemin.chmod(0o755)

    def _venv(self, nom):
        (self.r / nom).mkdir()
        (self.r / nom / "origine").write_text(nom, encoding="utf-8")

    def _reparer(self, hors_ligne):
        (self.r / "hors_ligne").unlink(missing_ok=True)
        if hors_ligne:
            (self.r / "hors_ligne").touch()
        subprocess.run(["/bin/bash", str(self.script)], stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
                       env={"HOME": str(self.home), "PATH": f"{self.home}/bin:/usr/bin:/bin"})
        origine = self.r / "venv" / "origine"
        return (origine.read_text(encoding="utf-8") if origine.exists() else "neuf" if (self.r / "venv").exists() else None,
                sorted(p.name for p in self.r.glob("venv_*")))

    def test_relance_apres_interruption(self):
        self._venv("venv_ancien")
        self._venv("venv")  # partiel
        self.assertEqual(self._reparer(hors_ligne=True), ("venv_ancien", []))
        self.assertEqual(self._reparer(hors_ligne=False), ("neuf", []))

    def test_cas_courants(self):
        self.assertEqual(self._reparer(hors_ligne=True), (None, []))
        self._venv("venv")
        self._venv("venv_ancien_a_supprimer")  # nettoyage final interrompu
        self.assertEqual(self._reparer(hors_ligne=True), ("venv", []))
        self.assertEqual(self._reparer(hors_ligne=False), ("neuf", []))


class LignesInvalides(unittest.TestCase):
    """BUG-14 : l'éditeur sait quelles lignes sont en cause (position dans la liste, à partir de 0)."""

    def test_indices(self):
        ok = {"ticker": "A", "quantite": "1"}
        res = pcsv.sauvegarder_lignes([ok, {"ticker": "B", "quantite": ""}, ok, {"ticker": "", "quantite": "1"}], "/inexistant.csv")
        self.assertEqual((res["success"], res["lignes_invalides"]), (False, [1, 3]))
        self.assertEqual(pcsv.sauvegarder_lignes("x", "/inexistant.csv")["lignes_invalides"], [])


class MessagesLisibles(unittest.TestCase):
    """UX-04 : une phrase simple et l'action à faire ; le détail technique à part."""

    def test_cours_manquants(self):
        inconnu, devise = rm.CoursIntrouvable("yfinance a échoué"), rm.DonneesIntrouvables("Devise non prise en charge.")
        msg = gen.message_cours_manquants({"GTT.PAA": inconnu, "X.L": devise}, sans_aucun_cours=False)
        self.assertIn("Cours introuvable pour GTT.PAA.", msg)
        self.assertIn("Devise non prise en charge.", msg)
        self.assertNotIn("yfinance", msg)
        self.assertIn("connexion internet", gen.message_cours_manquants({"GTT.PA": inconnu}, sans_aucun_cours=True))

    def test_sections_absentes_regroupees(self):
        _, avertissements = dl.valider_donnees({"date": "2026-12-24", "metriques_globales": {"valeur_totale": 1.0},
                                                "positions": [{"ticker": "A", "valeur": 1.0}]})
        self.assertEqual(len(avertissements), 1)
        self.assertIn("courbe de valeur", avertissements[0])
        self.assertNotIn("courbe_nav", avertissements[0])

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_echec_du_calcul(self):
        from dashboard import app
        cas = [("INFO x\nERREUR : Cours introuvable pour A.", "Cours introuvable pour A.", False),
               ("Une génération de rapport est déjà en cours : réessayez dans un instant.", "Une génération", False),
               ("Traceback (most recent call last):\nKeyError: 'x'", "inattendue", True)]
        for stderr, attendu, avec_detail in cas:
            with mock.patch.object(app.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", stderr)):
                for res in (app.DashboardAPI().refresh_report(), app.DashboardAPI().refresh_crypto()):
                    self.assertIn(attendu, res["error"])
                    self.assertNotIn("Traceback", res["error"])
                    self.assertEqual("KeyError" in (res.get("detail") or ""), avec_detail)

    @unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                         "pywebview absent")
    def test_rapport_absent_ou_abime(self):
        from dashboard import app
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
                config, ROOT_DIR=Path(tmp), RAPPORTS_DIR=Path(tmp) / "rapports", POSITIONS_CSV=Path(tmp) / "positions.csv"):
            (Path(tmp) / "rapports").mkdir()
            premier = app.DashboardAPI().get_data()["status"]  # premier lancement : rien à actualiser tant qu'il n'y a aucune ligne
            config.POSITIONS_CSV.write_text(ENTETE + LIGNE_GLE, encoding="utf-8")
            absent = app.DashboardAPI().get_data()["status"]
            (Path(tmp) / "rapports" / "data_dashboard_2026-12-23_180000.json").write_text('{"date":')
            abime = app.DashboardAPI().get_data()["status"]
        self.assertEqual((absent["error_code"], absent["detail"]), ("absent", None))
        self.assertIn("Nouvelle position", premier["error"])
        self.assertNotIn("Nouvelle position", absent["error"])
        self.assertIn("JSON", abime["detail"])
        for status in (absent, abime):
            self.assertIn("Actualiser le rapport", status["error"])
            self.assertNotIn("json", status["error"].lower())


class RapportDepasse(unittest.TestCase):
    """UX-05 : l'interface signale des positions modifiées depuis le rapport affiché, sans fausse alerte."""

    LIGNES = ("GLE.PA,Société Générale,action,12,50.25,Banque,France,non\n"
              "SANS.PA,,action,2,,,,non\n"
              "LIVRET,Livret A,Liquidités,500,1,Cash,Cash,non\n"
              "BTC-EUR,Bitcoin,crypto,0.1,30000,Crypto,Monde,non\n")
    RAPPORT = [
        {"ticker": "CASH", "nom": "Livret A", "type": "Liquidités", "quantite": 500.0, "prix_achat": 1.0,
         "secteur": "Cash", "zone_geo": "Cash"},
        {"ticker": "GLE.PA", "nom": "Société Générale", "type": "action", "quantite": 12.0, "prix_achat": 50.25,
         "secteur": "Banque", "zone_geo": "France"},
        {"ticker": "SANS.PA", "nom": "SANS.PA", "type": "action", "quantite": 2.0, "prix_achat": None,
         "secteur": "Non classé", "zone_geo": "Non classé"}]

    def _differe(self, lignes):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = Path(tmp) / "positions.csv"
            chemin.write_text(ENTETE + lignes, encoding="utf-8")
            with mock.patch.object(config, "POSITIONS_CSV", chemin):
                return pcsv.differe_du_rapport(self.RAPPORT)

    def test_positions_inchangees(self):
        self.assertFalse(self._differe(self.LIGNES))
        for avant, apres in (("12,50.25", '"12,0",50.250'), ("France,non", "France,oui"), ("BTC-EUR,Bitcoin,crypto,0.1", "BTC-EUR,Bitcoin,crypto,9")):
            self.assertFalse(self._differe(self.LIGNES.replace(avant, apres)), apres)

    def test_positions_modifiees(self):
        for avant, apres in (("12,50.25", "13,50.25"), ("12,50.25", "12,70"), ("Banque", "Luxe"), ("LIVRET,Livret A,Liquidités,500", "LIVRET,Livret A,Liquidités,600")):
            self.assertTrue(self._differe(self.LIGNES.replace(avant, apres)), apres)
        self.assertTrue(self._differe(self.LIGNES + "GLE.PA,Société Générale,action,12,50.25,Banque,France,non\n"))  # second lot
        self.assertTrue(self._differe(self.LIGNES.split("\n", 1)[1]))  # ligne supprimée

    def test_fichier_invalide_signale_ailleurs(self):
        self.assertFalse(self._differe("GLE.PA,Société Générale,action,abc,50.25,Banque,France,non\n"))


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class RapportCryptoAbime(unittest.TestCase):
    """BUG-19 : un rapport crypto abîmé ne masque pas le précédent."""

    def test_repli(self):
        from dashboard import app
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "CRYPTO_RAPPORTS_DIR", Path(tmp)):
            api = app.DashboardAPI()
            (Path(tmp) / "data_crypto_2026-12-22_120000.json").write_text('{"date": "2026-12-22", "positions": []}')
            self.assertNotIn("avertissements", api.get_crypto()["data"])
            for abime in ('{"date": ', "[]"):
                (Path(tmp) / "data_crypto_2026-12-23_120000.json").write_text(abime)
                res = api.get_crypto()
                self.assertEqual((res["ok"], res["data"]["date"]), (True, "2026-12-22"))
                self.assertIn("inutilisable", res["data"]["avertissements"][0])
            (Path(tmp) / "data_crypto_2026-12-22_120000.json").unlink()
            self.assertFalse(app.DashboardAPI().get_crypto()["ok"])

    def test_ecriture_atomique(self):
        cours = pd.Series(10.0, index=pd.bdate_range(end="2026-12-23", periods=60))
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            (r / "positions.csv").write_text(ENTETE + "BTC-EUR,Bitcoin,crypto,1,5,Crypto,Monde,non\n", encoding="utf-8")
            with mock.patch.multiple(config, POSITIONS_CSV=r / "positions.csv", CRYPTO_RAPPORTS_DIR=r / "crypto"), \
                    mock.patch.object(rm, "historique_prix", return_value=cours), \
                    mock.patch("dashboard.io_utils.os.replace", side_effect=OSError("disque plein")), \
                    self.assertRaises(OSError):
                gen_crypto.generer()
            self.assertEqual(list((r / "crypto").iterdir()), [])


class JoursNonCommuns(unittest.TestCase):
    """BUG-02 : un jour sans cours pour une seule ligne ne supprime pas le rendement des autres."""

    JOURS = pd.bdate_range(end="2026-12-23", periods=260)

    def _cumul(self, prix):
        rendements = {t: rm.rendements_quotidiens(s) for t, s in prix.items()}
        serie, _, _ = gen.calculer_rendements_portefeuille(rendements, {t: 1 / len(prix) for t in prix})
        return serie, float((1 + serie).prod() - 1)

    def test_rendement_conserve_quand_l_autre_place_est_fermee(self):
        fermes = self.JOURS[10:250:15]
        hausse = pd.Series(np.where(self.JOURS.isin(fermes), 1.01, 1.0), index=self.JOURS).cumprod() * 100
        serie, cumul = self._cumul({"A": hausse, "B": pd.Series(10.0, index=self.JOURS).drop(fermes)})
        self.assertEqual(len(serie), 259)
        self.assertAlmostEqual(cumul, 1.005 ** len(fermes) - 1, places=9)  # la moitié du portefeuille monte de 1 %

    def test_dernier_jour_manquant(self):
        a = pd.Series(100.0, index=self.JOURS)
        a.iloc[-1] = 90.0
        self.assertAlmostEqual(self._cumul({"A": a, "B": pd.Series(10.0, index=self.JOURS[:-1])})[1], -0.05, places=9)

    def test_variation_apres_le_trou_comptee_une_seule_fois(self):
        b = pd.Series(10.0, index=self.JOURS)
        b.iloc[100:] = 11.0
        _, cumul = self._cumul({"A": pd.Series(100.0, index=self.JOURS), "B": b.drop(self.JOURS[98:101])})
        self.assertAlmostEqual(cumul, 0.05, places=9)

    def test_cours_arrete_ou_recent_non_comble(self):
        df = pd.DataFrame({"arrete": [0.01] * 5 + [np.nan] * 15, "recent": [np.nan] * 10 + [0.01] * 10})
        comble = gen.combler_trous_courts(df)
        self.assertEqual(int(comble["arrete"].isna().sum()), 15 - config.TROU_COURS_MAX_JOURS)
        self.assertEqual(int(comble["recent"].isna().sum()), 10)


class CryptoWeekEnd(unittest.TestCase):
    """BUG-03 : la crypto est valorisée au dernier cours connu, y compris le week-end."""

    def _generer(self, fin):
        idx = pd.date_range(end=fin, periods=300, tz="UTC")
        prix = np.linspace(100.0, 200.0, 300)
        ticker = types.SimpleNamespace(history=lambda **_k: pd.DataFrame({"Close": prix}, index=idx),
                                       fast_info=types.SimpleNamespace(currency="EUR"))
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            (r / "positions.csv").write_text(ENTETE + "BTC-EUR,Bitcoin,crypto,2,100,Crypto,Monde,non\n", encoding="utf-8")
            with mock.patch.multiple(config, POSITIONS_CSV=r / "positions.csv", CRYPTO_RAPPORTS_DIR=r / "crypto"), \
                    mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=lambda _t: ticker)}):
                return json.loads(gen_crypto.generer().read_text(encoding="utf-8"))

    def test_dernier_cours_du_week_end(self):
        for fin in ("2026-12-19", "2026-12-20", "2026-12-21"):  # samedi, dimanche, lundi
            with self.subTest(fin=fin):
                data = self._generer(fin)
                self.assertEqual(data["metriques"]["valeur_totale"], 400.0)
                self.assertEqual((data["date_cours"], data["positions"][0]["date_cours"]), (fin, fin))
                self.assertTrue(all(date.fromisoformat(j).weekday() < 5 for j in data["courbe"]["dates"]))


class CryptoPrixEtPannes(unittest.TestCase):
    """BUG-04 : prix d'achat exact dans les calculs. BUG-05 : une panne de cours n'est pas un rapport réussi."""

    def _generer(self, lignes, cours):
        def historique(ticker, *_a, **_k):
            if ticker not in cours:
                raise rm.DonneesIntrouvables(f"{ticker} absent")
            return pd.Series(cours[ticker], index=pd.date_range(end="2026-12-20", periods=60))
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            (r / "positions.csv").write_text(ENTETE + lignes, encoding="utf-8")
            with mock.patch.multiple(config, POSITIONS_CSV=r / "positions.csv", CRYPTO_RAPPORTS_DIR=r / "crypto"), \
                    mock.patch.object(rm, "historique_prix", historique):
                try:
                    data = json.loads(gen_crypto.generer().read_text(encoding="utf-8"))
                except SystemExit as exc:
                    return str(exc), list((r / "crypto").glob("*"))
                return data, next((r / "crypto").glob("*.md")).read_text(encoding="utf-8")

    def test_petit_prix_exact(self):
        for achat, perf in (("0.006", 0.0), ("0.004", 50.0), ("0.00000123", 487704.88)):
            with self.subTest(achat=achat):
                data, md = self._generer(f"SH-EUR,Petite,crypto,1000000,{achat},Crypto,Monde,non\n", {"SH-EUR": 0.006})
                self.assertEqual(data["metriques"]["performance_pct"], perf)
                self.assertEqual(data["metriques"]["valeur_achat"], round(1e6 * float(achat), 2))
                self.assertEqual(data["positions"][0]["prix_actuel"], 0.006)
                self.assertIn(achat.replace(".", ","), md)

    LIGNES = "BTC-EUR,Bitcoin,crypto,1,100,Crypto,Monde,non\nETH-EUR,Ether,crypto,1,100,Crypto,Monde,non\n"

    def test_panne_totale(self):
        erreur, fichiers = self._generer(self.LIGNES, {})
        self.assertIn("aucun cours crypto", erreur)
        self.assertEqual(fichiers, [])

    def test_panne_partielle_signalee(self):
        data, md = self._generer(self.LIGNES, {"BTC-EUR": 200.0})
        self.assertEqual(data["metriques"]["valeur_totale"], 200.0)
        for texte in (" ".join(data["avertissements"]), md):
            self.assertIn("Ether (ETH-EUR)", texte)
        self.assertEqual(self._generer(self.LIGNES, {"BTC-EUR": 200.0, "ETH-EUR": 1.0})[0]["avertissements"], [])


@unittest.skipUnless(importlib.util.find_spec("webview") and (config.dans_le_venv() or config.venv_python() is None),
                     "pywebview absent")
class ExportCsv(unittest.TestCase):
    """BUG-01 : l'export copie le fichier à l'endroit choisi, sans quitter l'interface."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name)
        self.source, self.cible = self.r / "positions.csv", self.r / "export.csv"

    def _exporter(self, choix):
        from dashboard import app
        fenetre = mock.Mock()
        fenetre.create_file_dialog.return_value = choix
        with mock.patch.object(config, "POSITIONS_CSV", self.source), mock.patch.object(app.webview, "windows", [fenetre]):
            return app.DashboardAPI().export_positions_csv()

    def test_copie_exacte(self):
        contenu = (ENTETE + "GLE.PA,Société,action,1,50,Banque,France,non\r\n").encode("utf-8-sig")
        self.source.write_bytes(contenu)
        for choix in (str(self.cible), (str(self.cible),)):  # selon la version de pywebview
            with self.subTest(choix=choix):
                self.cible.unlink(missing_ok=True)
                self.assertTrue(self._exporter(choix)["success"])
                self.assertEqual(self.cible.read_bytes(), contenu)

    def test_annulation_et_erreurs(self):
        self.assertIn("error", self._exporter(str(self.cible)))  # positions.csv absent
        self.source.write_text(ENTETE, encoding="utf-8")
        self.assertEqual(self._exporter(None), {"success": False, "annule": True})
        self.assertIn("error", self._exporter(str(self.r / "absent" / "x.csv")))
        self.assertFalse(self.cible.exists())


if __name__ == "__main__":
    unittest.main()
