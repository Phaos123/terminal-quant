# -*- coding: utf-8 -*-
"""Page Prévision : document des thèses, avis hebdomadaires (contrôles, écriture protégée) et bilan. Données fictives."""
import copy
import json
import os
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from dashboard import config
from dashboard import previsions as pv

JOUR = date(2026, 12, 30)


def jours(debut, n):
    return [(date.fromisoformat(debut) + timedelta(days=i)).isoformat() for i in range(n)]


def rapport(a=100.0, cours=None, indice=None, dates=None):
    dates = dates or jours("2026-12-01", 29)
    return {"positions": [{"ticker": "A.PA", "nom": "Alpha", "type": "action", "quantite": 10, "prix_actuel": a, "valeur": 10 * a},
                          {"ticker": "B.PA", "nom": "Bêta", "type": "action", "quantite": 5, "prix_actuel": 40.0, "valeur": 200.0},
                          {"ticker": "CASH", "nom": "Liquidités", "type": "Liquidités", "quantite": 100, "prix_actuel": 1, "valeur": 100}],
            "metriques_globales": {"valeur_totale": 10 * a + 300},
            "cours": {"dates": dates, "valeurs": cours or {}},
            "courbe_nav": {"dates": dates, "valeurs": [], "benchmark": {"nom": "I", "valeurs": indice or [100.0] * len(dates)}}}


def avis(jour="2026-12-30", **champs):
    ligne = {"ticker": "A.PA", "these": "intacte", "horizon_jours": 30, "proba_battre_indice_pct": 60, "raison": "Exemple."}
    return {"version": 1, "date": jour, "synthese": "Rien.", "lignes": [{**ligne, **champs}]}


THESES = {
    "document": {"version": "2026-12-25"},
    "regles_generales": {"core": {"lignes": ["A.PA"]}},
    "plan_execution": {
        "ordres_a_seuil_actifs": [
            {"ticker": "A.PA", "statut": "acte", "sens": "vente", "seuil_eur": 110.0, "quantite": 5, "quantite_detenue": 12},
            {"ticker": "B.PA", "statut": "acte", "sens": "achat", "seuil_eur": 41, "quantite": "1 à 2", "destination": "a_completer"},
            {"ticker": "Z.PA", "statut": "acte", "sens": "vente", "seuil_eur": 5},
            {"ticker": "A.PA", "statut": "propose_non_valide", "sens": "vente", "seuil_eur": 90}],
        "propositions_non_validees": [{"ticker": ["A.PA", "B.PA"], "vente": "Cours >= 120 €", "rachat": None}]},
    "calendrier": [{"ticker": "A.PA", "evenement": "Passé", "date": "2026-12-29"},
                   {"ticker": "A.PA", "evenement": "Illisible", "date": "un jour"},
                   {"ticker": "A.PA", "evenement": "Mai", "date": "≈ mai 2027"},
                   {"ticker": "A.PA", "evenement": "Demain", "date": "2026-12-31", "note": "Note"}],
    "positions": [{"ticker": "A.PA", "nom": "Alpha", "these": "Exemple", "horizon": "a_completer"}, {"ticker": "Z.PA", "nom": "Zeta"}]}


class PrevisionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        p = mock.patch.multiple(config, THESES_FILE=self.racine / "theses.json", PREVISIONS_FILE=self.racine / "previsions.json",
                                SUIVI_AVIS_FILE=self.racine / "suivi_avis.json", BACKUPS_DIR=self.racine / "s",
                                CORE_TICKERS=frozenset({"B.PA"}))
        p.start()
        self.addCleanup(p.stop)

    def _examiner(self, brut, data=None):
        return pv.examiner(json.dumps(brut), data or rapport(), JOUR)


class LectureTest(PrevisionsTest):
    def test_json_dans_une_analyse(self):
        bloc = json.dumps(avis(), indent=1)
        for texte in (bloc, f"```json\n{bloc}\n```", f"Analyse {{sic}}.\n\n```json\n{bloc}\n```\nFin.", f"Voici : {bloc} Fin."):
            self.assertEqual(pv.extraire_json(texte)["date"], "2026-12-30")
        for texte in ("", None, "aucun", "[1, 2]", '{"a": NaN}', "{ tronqué", "x" * (pv.TAILLE_MAX + 1)):
            with self.assertRaises(ValueError):
                pv.extraire_json(texte)

    def test_dates_approximatives(self):
        cas = {"2027-02-02": ("2027-02-02", "2027-02-02"), "2027-05-11 (assemblée)": ("2027-05-11", "2027-05-11"),
               "≈ 25-27 janvier 2027": ("2027-01-25", "2027-01-27"), "≈ début février 2027": ("2027-02-01", "2027-02-10"),
               "≈ mi août 2027": ("2027-08-11", "2027-08-20"), "≈ fin avril 2027": ("2027-04-21", "2027-04-30"),
               "juin 2027": ("2027-06-01", "2027-06-30"), "1er mars 2027": ("2027-03-01", "2027-03-01")}
        for texte, attendu in cas.items():
            with self.subTest(texte=texte):
                self.assertEqual(tuple(d.isoformat() for d in pv.periode(texte)), attendu)
        for texte in (None, "", "bientôt", "2027-13-01", "31 février 2027"):
            self.assertIsNone(pv.periode(texte))


class AvisTest(PrevisionsTest):
    def test_erreurs(self):
        self.assertTrue(self._examiner(avis())["success"])
        for champs, mot in (({"these": "bonne"}, "these"), ({"proba_battre_indice_pct": 100}, "proba"), ({"proba_battre_indice_pct": "60"}, "proba"),
                            ({"proba_battre_indice_pct": True}, "proba"), ({"horizon_jours": 30.5}, "horizon"), ({"horizon_jours": 400}, "horizon"),
                            ({"raison": " "}, "raison"), ({"ticker": ""}, "ticker")):
            with self.subTest(champs=champs):
                res = self._examiner(avis(**champs))
                self.assertFalse(res["success"])
                self.assertIn(mot, res["erreurs"][0])
        for brut in ({**avis(), "version": 2}, avis("2026-12-31"), avis("2026-12-22"), avis("30/12/2026"), {**avis(), "lignes": []},
                     {**avis(), "lignes": avis()["lignes"] * 2}, {**avis(), "evenements": [{"nom": "X", "date": "bientôt"}]},
                     {**avis(), "evenements": "X"}):
            self.assertFalse(self._examiner(brut)["success"])
        self.assertTrue(self._examiner(avis("2026-12-23"))["success"])

    def test_avertissements(self):
        res = self._examiner({**avis(ticker="z.pa", objectif=12), "seuils": []})
        self.assertTrue(res["success"])
        texte = " ".join(res["avertissements"])
        for mot in ("objectif", "Les seuils viennent seulement", "Hors du rapport affiché : Z.PA", "sans avis : A.PA, B.PA"):
            self.assertIn(mot, texte)

    def test_enregistrement_definitif(self):
        self.assertEqual(pv.enregistrer(json.dumps(avis()), rapport(), JOUR), {"success": True, "type": "avis"})
        contenu = config.PREVISIONS_FILE.read_bytes()
        res = pv.enregistrer(json.dumps(avis(proba_battre_indice_pct=90)), rapport(), JOUR)
        self.assertIn("déjà enregistré", res["error"])
        self.assertEqual(config.PREVISIONS_FILE.read_bytes(), contenu)
        self.assertTrue(pv.enregistrer(json.dumps(avis("2026-12-24")), rapport(), JOUR)["success"])
        self.assertEqual([p["date"] for p in pv.lire_previsions()], ["2026-12-24", "2026-12-30"])
        self.assertEqual(len(list(config.BACKUPS_DIR.glob("previsions_*.json"))), 1)
        self.assertEqual(pv.etat(rapport(), JOUR)["prevision"], {"date": "2026-12-30", "synthese": "Rien.", "age_jours": 0})

    def test_fichier_abime_jamais_ecrase(self):
        for contenu in ("{", "[]", '{"previsions": 3}', json.dumps({"previsions": [{**avis(), "date": None}]})):
            config.PREVISIONS_FILE.write_text(contenu, encoding="utf-8")
            self.assertFalse(pv.enregistrer(json.dumps(avis()), rapport(), JOUR)["success"])
            self.assertEqual(config.PREVISIONS_FILE.read_text(encoding="utf-8"), contenu)
            self.assertIn("previsions.json", pv.etat(rapport(), JOUR)["erreurs"][0])

    def test_consigne_acceptee_par_les_controles(self):
        texte = pv.consigne(rapport(), JOUR)
        exemple = pv.extraire_json(texte)
        exemple["evenements"][0]["date"] = "2027-01-15"
        res = self._examiner(exemple)
        self.assertTrue(res["success"], res["erreurs"])
        self.assertIn("A.PA, B.PA", texte)
        self.assertNotIn("CASH", texte)
        self.assertNotIn("€", texte)


class ThesesTest(PrevisionsTest):
    def _etat(self, theses=THESES, data=None):
        config.THESES_FILE.write_text(json.dumps(theses), encoding="utf-8")
        return pv.etat(data or rapport(), JOUR)

    def test_seuls_les_ordres_actes_ont_une_distance(self):
        t = self._etat()["theses"]
        self.assertEqual([(o["ticker"], o["seuil"], o["distance_pct"], o["declenche"]) for o in t["ordres"]],
                         [("B.PA", 41.0, 2.5, True), ("A.PA", 110.0, 10.0, False), ("Z.PA", 5.0, None, None)])
        self.assertEqual([o["ecart_quantite"] for o in t["ordres"]], [None, [12.0, 10.0], None])
        self.assertEqual((t["ordres"][0]["quantite"], t["ordres"][0]["destination"]), ("1 à 2", None))
        self.assertEqual(t["propositions"][0]["tickers"], ["A.PA", "B.PA"])
        self.assertTrue(self._etat(data=rapport(a=110.0))["theses"]["ordres"][1]["declenche"])  # seuil atteint : inclus

    def test_calendrier(self):
        config.PREVISIONS_FILE.write_text(json.dumps({"previsions": [
            {**avis(), "evenements": [{"date": "2027-01-05", "nom": "BCE", "attendu": "Statu quo"}]}]}), encoding="utf-8")
        self.assertEqual([(e["nom"], e["jours"], e["source"]) for e in self._etat()["calendrier"]],
                         [("Demain", 1, "theses"), ("BCE", 6, "avis"), ("Mai", 122, "theses"), ("Illisible", None, "theses")])

    def test_avertissements_et_lignes(self):
        e = self._etat()
        texte = " ".join(e["theses"]["avertissements"])
        for mot in ("sans thèse dans le document : B.PA", "absentes du rapport : Z.PA", "Core différent : A.PA dans le document, B.PA"):
            self.assertIn(mot, texte)
        self.assertEqual([(l["ticker"], l["avis"], l["fiche"] is None) for l in e["lignes"]], [("A.PA", None, False), ("B.PA", None, True)])
        self.assertIsNone(e["lignes"][0]["fiche"]["horizon"])  # « a_completer »

    def test_document_incomplet(self):
        for theses in ({"positions": []}, {"positions": [{}]}, {"positions": THESES["positions"], "plan_execution": {
                "ordres_a_seuil_actifs": [{"ticker": "A.PA", "sens": "vente", "seuil_eur": "110"}]}}):
            self.assertFalse(self._examiner(theses)["success"])
        e = self._etat({"positions": [{"ticker": "A.PA"}], "document": 3, "calendrier": {}, "plan_execution": [], "regles_generales": {"core": 1}})
        self.assertEqual((e["erreurs"], e["theses"]["ordres"], e["calendrier"]), ([], [], []))

    def test_remplacement_avec_copie(self):
        self.assertEqual(self._examiner(THESES)["resume"],
                         {"version": "2026-12-25", "remplace": False, "positions": 2, "ordres": 3, "propositions": 1, "evenements": 4})
        self.assertEqual(pv.enregistrer(json.dumps(THESES), rapport(), JOUR), {"success": True, "type": "theses"})
        self.assertEqual(json.loads(config.THESES_FILE.read_text(encoding="utf-8")), THESES)  # gardé tel quel
        ancien = copy.deepcopy(THESES)
        ancien["document"]["version"] = "2026-12-21"
        self.assertIn("plus ancienne", self._examiner(ancien)["avertissements"][0])
        self.assertTrue(pv.enregistrer(json.dumps(ancien), rapport(), JOUR)["success"])
        self.assertEqual(len(list(config.BACKUPS_DIR.glob("theses_*.json"))), 1)

    def test_rien_encore(self):
        for data in (rapport(), {}):
            e = pv.etat(data, JOUR)
            self.assertEqual((e["erreurs"], e["theses"], e["prevision"], e["calendrier"]), ([], None, None, []))
            self.assertIsNone(e["bilan"]["brier"])


class BilanTest(PrevisionsTest):
    DATES = jours("2026-12-01", 29)

    def _data(self, final=110.0, n=29, **champs):
        """A.PA vaut 100 jusqu'au 10, puis `final` ; l'indice gagne 5 %."""
        d = self.DATES[:n]
        return rapport(cours={"A.PA": [100.0 if j <= "2026-12-10" else final for j in d]},
                       indice=[100.0 if j <= "2026-12-10" else 105.0 for j in d], dates=d, **champs)

    def test_mesure_a_l_echeance(self):
        p = avis("2026-12-05", horizon_jours=14)
        self.assertEqual(pv.mesurer(p, p["lignes"][0], self._data()),
                         {"du": "2026-12-05", "au": "2026-12-19", "ligne_pct": 10.0, "indice_pct": 5.0, "battu": True})
        self.assertFalse(pv.mesurer(p, p["lignes"][0], self._data(104.0))["battu"])
        self.assertIsNone(pv.mesurer(p, p["lignes"][0], self._data(n=19)))  # échéance le dernier jour : cours pas forcément définitif
        self.assertIsNotNone(pv.mesurer(p, p["lignes"][0], self._data(n=20)))
        self.assertIsNone(pv.mesurer(avis("2026-11-20", horizon_jours=20), p["lignes"][0], self._data()))  # pas de cours au départ

    def test_resultat_garde_apres_la_vente(self):
        previsions = [avis("2026-12-05", horizon_jours=14)]
        attendu = pv._resultats(previsions, self._data())
        self.assertEqual(pv._resultats(previsions, rapport()), attendu)  # plus de cours dans le rapport
        self.assertEqual(pv._resultats(previsions, self._data(90.0)), attendu)  # jamais recalculé

    def test_compte_et_brier(self):
        previsions = [avis("2026-12-05", horizon_jours=14), avis("2026-12-06", horizon_jours=14, proba_battre_indice_pct=20),
                      avis("2026-12-07", horizon_jours=14, ticker="VENDUE.PA"), avis("2026-12-20")]
        data = self._data()
        b = pv.bilan(previsions, pv._resultats(previsions, data), "2026-12-29", {})
        self.assertEqual((b["mesures"], b["en_cours"], b["non_mesurables"], b["prochaine_echeance"]), (2, 1, 1, "2027-01-19"))
        self.assertEqual((b["brier"], b["justes"], b["tranches"]), (0.4, 1, 2))  # (0,4² + 0,8²) / 2
        self.assertEqual((b["periodes"], b["verdict"]), (1, None))  # deux avis qui se chevauchent : une seule période

    def test_verdict_apres_assez_de_periodes(self):
        def resultats(proba):
            previsions = [avis(f"2026-{m:02d}-01", proba_battre_indice_pct=proba) for m in range(1, 1 + pv.PERIODES_MIN)]
            r = {f"{p['date']}|A.PA": {"du": p["date"], "au": f"2026-{i + 2:02d}-01", "ligne_pct": 1, "indice_pct": 0, "battu": True}
                 for i, p in enumerate(previsions)}
            return pv.bilan(previsions, r, "2026-12-29", {})["verdict"]
        self.assertEqual([resultats(p) for p in (80, 50, 20)], ["mieux", "pas_mieux", "pas_mieux"])


class PortefeuilleQuiChangeTest(PrevisionsTest):
    """Lignes ajoutées ou retirées, nouvel avis, casse des tickers : la page suit sans réglage."""

    def _minuscules(self, valeur):
        if isinstance(valeur, dict):
            return {k: ([t.lower() for t in v] if isinstance(v, list) else v.lower()) if k == "ticker" else self._minuscules(v) for k, v in valeur.items()}
        return [self._minuscules(v) for v in valeur] if isinstance(valeur, list) else valeur

    def test_casse_sans_effet(self):
        pv.enregistrer(json.dumps(THESES), rapport(), JOUR)
        pv.enregistrer(json.dumps(avis()), rapport(), JOUR)
        attendu = pv.etat(rapport(), JOUR)
        config.THESES_FILE.write_text(json.dumps(self._minuscules(THESES)), encoding="utf-8")
        config.PREVISIONS_FILE.write_text(json.dumps({"previsions": [avis(ticker="a.pa", these="Intacte")]}), encoding="utf-8")
        self.assertEqual(pv.etat(rapport(), JOUR), attendu)

    def test_statut_avec_accent(self):
        prevision, erreurs = pv._verifier_prevision(avis(these="Fragilisée"), JOUR)
        self.assertEqual((erreurs, prevision["lignes"][0]["these"]), ([], "fragilisee"))

    def test_ligne_ajoutee_puis_retiree(self):
        pv.enregistrer(json.dumps(THESES), rapport(), JOUR)
        pv.enregistrer(json.dumps(avis()), rapport(), JOUR)
        data = rapport()
        data["positions"][1] = {**data["positions"][1], "ticker": "N.PA", "nom": "Nouvelle"}  # B.PA vendue, N.PA achetée
        etat = pv.etat(data, JOUR)
        lignes = {l["ticker"]: l for l in etat["lignes"]}
        self.assertEqual((lignes["N.PA"]["detenue"], lignes["N.PA"]["avis"], "B.PA" in lignes), (True, None, False))
        self.assertIsNone(next(o for o in etat["theses"]["ordres"] if o["ticker"] == "B.PA")["declenche"])  # vendue : plus de cours, pas d'ordre
        data["positions"] = data["positions"][1:]  # A.PA vendue : son avis reste, signalé hors du rapport
        self.assertFalse({l["ticker"]: l for l in pv.etat(data, JOUR)["lignes"]}["A.PA"]["detenue"])

    def test_le_dernier_avis_remplace_l_affichage(self):
        pv.enregistrer(json.dumps(avis("2026-12-23")), rapport(), date(2026, 12, 23))
        pv.enregistrer(json.dumps(avis(these="invalidee")), rapport(), JOUR)
        etat = pv.etat(rapport(), JOUR)
        self.assertEqual((etat["prevision"]["date"], etat["lignes"][0]["avis"]["these"]), ("2026-12-30", "invalidee"))


class DepotTest(PrevisionsTest):
    """rapports/avis_ia : enregistré sans clic, avec les mêmes contrôles ; jamais un document de thèses."""

    def setUp(self):
        super().setUp()
        self.depot = self.racine / "rapports" / "avis_ia"
        self.depot.mkdir(parents=True)
        p = mock.patch.object(config, "AVIS_DEPOT_DIR", self.depot)
        p.start()
        self.addCleanup(p.stop)

    def _deposer(self, contenu, jour="2026-12-30", depose=None):
        f = self.depot / f"avis_{jour}.json"
        f.write_text(contenu if isinstance(contenu, str) else json.dumps(contenu), encoding="utf-8")
        instant = datetime.fromisoformat(f"{depose or jour}T19:17:00").timestamp()
        os.utime(f, (instant, instant))
        return f

    def _importer(self, jour=JOUR):
        return pv.importer_depot(rapport(), jour)

    def test_enregistre_une_seule_fois(self):
        f = self._deposer(avis())
        self.assertEqual(self._importer(), {"importes": ["2026-12-30"], "erreur": None})
        contenu = config.PREVISIONS_FILE.read_bytes()
        self._deposer(avis(these="invalidee"))  # réécrit après coup : l'avis enregistré ne change pas
        self.assertEqual(self._importer(), {"importes": [], "erreur": None})
        self.assertEqual(config.PREVISIONS_FILE.read_bytes(), contenu)
        self.assertTrue(f.exists())

    def test_application_ouverte_tard(self):
        self._deposer(avis())
        self.assertEqual(self._importer(date(2027, 1, 20))["importes"], ["2026-12-30"])
        self._deposer(avis("2026-12-23"), "2026-12-23", depose="2027-01-15")  # écrit trois semaines après sa date : refusé
        self.assertEqual(self._importer(date(2027, 1, 20))["importes"], [])

    def test_plusieurs_semaines(self):
        self._deposer(avis("2026-12-23"), "2026-12-23")
        self._deposer(avis())
        self.assertEqual(self._importer()["importes"], ["2026-12-23", "2026-12-30"])
        self.assertEqual(pv.etat(rapport(), JOUR)["prevision"]["date"], "2026-12-30")

    def test_refus(self):
        for contenu in (THESES, "{ tronqué", {**avis(), "date": ["2026-12-30"]}, avis(these="douteuse"), "x" * (4 * pv.TAILLE_MAX + 1)):
            self._deposer(contenu)
            res = self._importer()
            self.assertEqual(res["importes"], [])
            self.assertIn("avis_2026-12-30.json", res["erreur"])
        (self.depot / "avis_2026-12-30.json").write_bytes(b"\xff\xfe\x00")
        self.assertIn("fichier illisible", self._importer()["erreur"])
        self.assertFalse(config.THESES_FILE.exists() or config.PREVISIONS_FILE.exists())

    def test_ancien_refus_oublie(self):
        self._deposer("abîmé", "2026-12-23")
        self._deposer(avis())
        self.assertEqual(self._importer(), {"importes": ["2026-12-30"], "erreur": None})
        self.assertIsNone(self._importer()["erreur"])

    def test_dossier_cree_ou_absent(self):
        self.depot.rmdir()
        self.assertEqual(self._importer(), {"importes": [], "erreur": None})
        self.assertTrue(self.depot.is_dir())
        with mock.patch.object(config, "AVIS_DEPOT_DIR", self.racine / "nulle_part" / "avis_ia"):
            self.assertEqual(self._importer(), {"importes": [], "erreur": None})

    def test_previsions_abimees_intactes(self):
        config.PREVISIONS_FILE.write_text("{ abîmé", encoding="utf-8")
        self._deposer(avis())
        self.assertEqual(self._importer()["importes"], [])
        self.assertEqual(config.PREVISIONS_FILE.read_text(encoding="utf-8"), "{ abîmé")


class ChancesTest(unittest.TestCase):
    def data(self, n=300):
        hasard, cours = random.Random(5), [100.0]
        for _ in range(n - 1):
            cours.append(cours[-1] * (1 + hasard.gauss(0, 0.012)))
        return {"cours": {"valeurs": {"A.PA": [None, *cours]}}}, cours[-1]

    def ordre(self, cours, facteur, **champs):
        return {"ticker": "A.PA", "cours": cours, "seuil": cours * facteur, "declenche": False, **champs}

    def test_plus_proche_ou_plus_long_plus_probable(self):
        data, cours = self.data()
        proche, loin, bas = pv._avec_chances([self.ordre(cours, f) for f in (1.03, 1.15, 0.9)], data)
        self.assertEqual(list(proche["chances"]), ["1", "3", "6"])
        for o in (proche, loin, bas):
            self.assertLessEqual(o["chances"]["1"], o["chances"]["3"])
            self.assertLessEqual(o["chances"]["3"], o["chances"]["6"])
        self.assertGreater(proche["chances"]["3"], loin["chances"]["3"])
        self.assertGreater(bas["chances"]["6"], 0)  # un seuil d'achat, sous le cours, se touche à la baisse

    def test_inconnues(self):
        data, cours = self.data()
        ordres = [self.ordre(cours, 1.1, declenche=True), {**self.ordre(1.0, 1.1), "cours": None, "declenche": None}, self.ordre(cours, 1.1, ticker="B.PA")]
        self.assertEqual([o["chances"] for o in pv._avec_chances(ordres, data)], [None] * 3)
        court, dernier = self.data(100)
        self.assertIsNone(pv._avec_chances([self.ordre(dernier, 1.1)], court)[0]["chances"])


if __name__ == "__main__":
    unittest.main()
