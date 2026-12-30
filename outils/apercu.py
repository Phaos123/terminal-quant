# -*- coding: utf-8 -*-
"""
Aperçu de l'interface dans un navigateur, avec un portefeuille FICTIF : écrit cache/apercu.html.

    venv/bin/python outils/apercu.py            # puis ouvrir cache/apercu.html
    venv/bin/python outils/apercu.py --ouvrir   # l'ouvre dans le navigateur par défaut

Les vrais générateurs et la vraie DashboardAPI sont exécutés sur tests/fixtures/apercu_*.csv, avec des cours
simulés (tests/fixtures/apercu.json) : l'aperçu suit donc le format réel du rapport. Tous les chemins de données sont
redirigés vers un dossier temporaire : ni positions.csv, ni config_dashboard.json (clé d'API, préférences), ni rapports/,
ni sauvegardes/ ne sont lus ou modifiés, et rien n'est téléchargé. L'interface (index.html, css/, js/) est celle du projet,
copiée dans la page : relancer ce script après chaque modification, puis recharger.
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from dashboard import config  # noqa: E402  (stdlib uniquement : importable avant le venv)

if __name__ == "__main__":
    config.relancer_dans_le_venv()

import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import webbrowser  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest import mock  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import generateur_crypto  # noqa: E402
import generateur_rapport  # noqa: E402
from dashboard import data_loader as dl  # noqa: E402
from dashboard import dividendes as dv  # noqa: E402
from dashboard import import_courtier  # noqa: E402
from dashboard import macro  # noqa: E402
from dashboard import marches  # noqa: E402
from dashboard import previsions  # noqa: E402
from dashboard import prevu_realise  # noqa: E402
from dashboard import rapport_ia  # noqa: E402
from dashboard import risk_module as rm  # noqa: E402
from dashboard.io_utils import ecrire_atomique  # noqa: E402

FIXTURES = _ROOT / "tests" / "fixtures"
SORTIE = config.CACHE_DIR / "apercu.html"
# Chemins de config.py qui désignent du code et non des données : seuls à ne pas être redirigés
CHEMINS_CODE = {"DASHBOARD_DIR", "INDEX_HTML", "VENV_DIR", "GENERATEUR", "GENERATEUR_CRYPTO"}
APPORTS = (0, 100, 1000, 5000, 20000)  # montants simulés dans le rééquilibrage ; 0 : message d'erreur
JOURS_COURS = 1300  # environ 5 ans de jours ouvrés (HISTORIQUE_RISQUE)

# Doit couvrir toutes les méthodes publiques de DashboardAPI (vérifié par tests/test_apercu.py)
API_SIMULEE = """
window.pywebview = { api: (() => {
  const D = __DONNEES__;
  let lignes = D.lignes, depasse = false, historique = D.historique, notes = D.notes.notes, journal = D.journal, cibles = D.cibles, previsions = D.previsions.avant;
  // Sans le rapport du mercredi, l'accueil compare à celui d'avant, dont seule la valeur est connue
  const derives = () => historique.some(r => r.exclu && r.fichier === D.rapport_compare) ? D.derived_sans_compare : D.donnees.derived;
  // Copie et délai : comme le vrai pont Python, chaque réponse est asynchrone et indépendante
  const repondre = (valeur, ms = 0) => new Promise(r => setTimeout(() => r(JSON.parse(JSON.stringify(valeur))), ms));
  return {
    get_data: () => repondre({ ...D.donnees, derived: derives() }),
    get_treemap: () => repondre(D.donnees.derived.treemap),
    refresh_report: () => { depasse = false; return repondre({ success: true, payload: { ...D.donnees, derived: derives() } }, 1500); },
    get_crypto: () => repondre(D.crypto),
    refresh_crypto: () => repondre(D.crypto, 1500),
    get_history: () => repondre(historique),
    // Le presse-papiers n'est pas touché : le texte est gardé dans window.rapportCopie
    copy_report_for_ai: (masquer) => {
      window.rapportCopie = masquer === false ? D.rapport_ia.complet : D.rapport_ia.masque;
      return repondre({ success: true, masque: masquer !== false }, 200);
    },
    set_report_excluded: (fichier, exclu) => {
      historique = historique.map(r => r.fichier === fichier ? { ...r, exclu } : r);
      return repondre({ success: true, historique, derived: derives() });
    },
    get_news: () => repondre(D.actualites, 300),
    open_url: (url) => { console.info('[Aperçu] lien ouvert :', url); return repondre(true); },
    export_positions_csv: () => repondre({ success: true, fichier: 'apercu.csv' }),
    get_positions_rows: () => repondre(lignes),
    // Journal : en mémoire aussi, rangé par date mais ni validé ni recalculé (« — » pour les lignes modifiées)
    get_journal: () => repondre(journal),
    save_journal: (rows) => {
      const cles = journal.lignes.map(l => JSON.stringify(l)), rang = l => ({ position_initiale: 0, division: 1 }[l.type] ?? 2);
      const lignes = [...rows].sort((a, b) => a.date.localeCompare(b.date) || rang(a) - rang(b));
      const avant = lignes.map(l => cles.indexOf(JSON.stringify(l)));
      const ventes = lignes.flatMap((l, i) => journal.bilan.ventes.filter(v => v.ligne === avant[i]).map(v => ({ ...v, ligne: i })));
      journal = { ...journal, version: 'modifiee', lignes, flux: avant.map(i => i < 0 ? null : journal.flux[i]), bilan: { ...journal.bilan, ventes } };
      return repondre({ success: true, version: 'apercu', erreurs: [], journal }, 200);
    },
    get_positions_initiales: (jour) => repondre({ success: true, lignes: D.reprise.lignes.map(l => ({ ...l, date: jour })) }),
    // Import : export fictif, statuts calculés par Python avec aucun ou avec tous les tickers
    open_import: () => repondre({ success: true, fichier: 'export-fictif.csv', operations: D.import.operations, tickers: {} }, 200),
    prepare_import: (operations, tickers) => repondre(D.import[Object.values(tickers).every(t => !t) ? 'sans_tickers' : 'avec_tickers']),
    save_import: (lignes) => window.pywebview.api.save_journal([...journal.lignes, ...lignes]),
    // Notes : gardées en mémoire elles aussi, sans les contrôles de Python (fichier abîmé, modification extérieure)
    get_notes: () => repondre({ notes, error: null }),
    save_note: (ticker, champs) => {
      notes = { ...notes, [ticker]: { ...champs, modifie_le: new Date().toLocaleString('sv-SE').replace(' ', 'T') } };
      if (!champs.these && !champs.condition_sortie && !champs.date_revision) delete notes[ticker];
      return repondre({ success: true, notes }, 200);
    },
    // Cibles : gardées en mémoire, ni validées ni recalculées ; ordres calculés par Python pour les cibles de la fixture, et pour
    // quelques apports seulement (le plus proche est affiché)
    get_cibles: () => repondre(cibles),
    save_cibles: (nouvelles) => { cibles = { ...cibles, cibles: nouvelles }; return repondre({ success: true, etat: cibles, derived: derives() }, 200); },
    calculer_reequilibrage: (mode, apport) => {
      const montants = Object.keys(D.reequilibrage.apport).map(Number);
      const proche = apport > 0 ? montants.filter(m => m > 0).sort((a, b) => Math.abs(a - apport) - Math.abs(b - apport))[0] : 0;
      return repondre(mode === 'apport' ? D.reequilibrage.apport[proche] : D.reequilibrage.complet, 100);
    },
    // Prévision : seul l'avis fictif du jour, donné par « Choisir un fichier », est accepté ; tout autre texte est refusé
    get_macro: (actualiser) => repondre(actualiser ? D.macro : { ...D.macro, recupere_le: null }, actualiser ? 700 : 0),
    get_previsions: () => repondre(previsions),
    open_prevision: () => repondre({ success: true, fichier: 'avis-fictif.json', texte: D.previsions.texte }, 200),
    check_prevision: (texte) => repondre(texte.trim() !== D.previsions.texte ? D.previsions.refus : previsions === D.previsions.apres ? D.previsions.doublon : D.previsions.examen, 100),
    save_prevision: () => { previsions = D.previsions.apres; return repondre({ success: true, type: 'avis', etat: previsions }, 200); },
    copy_forecast_prompt: () => { window.consigneCopiee = D.previsions.consigne; return repondre({ success: true }, 200); },
    rapport_depasse: () => repondre(depasse),
    // Gardé en mémoire jusqu'au rechargement de la page ; la validation faite par Python n'est pas simulée
    save_positions_rows: (rows) => { lignes = JSON.parse(JSON.stringify(rows)); depasse = true; return repondre({ success: true, version: 'apercu' }); },
  };
})() };
"""


def serie_simulee(ticker: str, marche: dict, jours: pd.DatetimeIndex) -> pd.Series:
    """Cours reproductibles (graine fixe) : facteur de marché commun x bêta + part propre, terminés au cours de la fixture."""
    if ticker not in marche:
        raise rm.CoursIntrouvable(f"Cours introuvable pour {ticker} (aperçu).")
    m, n = marche[ticker], len(jours)
    commun = np.random.default_rng(1).normal(0, 0.13 / math.sqrt(252), n)
    propre = np.random.default_rng(sum(map(ord, ticker))).normal(0, m["volatilite"] / math.sqrt(252), n)
    # Bruit centré : le rendement de la période est celui de la fixture, pas celui du tirage
    bruit = m["beta"] * commun + propre
    cumul = np.cumsum(bruit - bruit.mean() + m["rendement"] / 252)
    return pd.Series(m["cours"] * np.exp(cumul - cumul[-1]), index=jours)


def dividendes_simules(montant: float | None, aujourdhui: pd.Timestamp) -> pd.Series | None:
    if montant is None:
        return None
    if not montant:
        return pd.Series(dtype=float)
    dates = [aujourdhui - pd.Timedelta(days=j) for j in (565, 200)]  # un versement par an
    return pd.Series([round(montant * 0.95, 2), montant], index=dates)


@contextlib.contextmanager
def environnement_fictif(racine: Path, marche: dict, indices: dict | None = None, previsions_macro: dict | None = None):
    """Redirige vers `racine` TOUS les chemins de données de config.py (y compris ceux ajoutés plus tard), rétablit les
    préférences par défaut et remplace les téléchargements par des cours simulés."""
    remplacements = {nom: racine / valeur.relative_to(config.ROOT_DIR) for nom, valeur in vars(config).items()
                     if isinstance(valeur, Path) and nom not in CHEMINS_CODE}
    remplacements.update(
        CORE_TICKERS=frozenset({"EWLD.PA", "AEEM.PA"}),
        CORE_CIBLE_MIN=config._CORE_CIBLE_DEFAUT[0],
        CORE_CIBLE_MAX=config._CORE_CIBLE_DEFAUT[1],
        RENDEMENT_LIQUIDITES_PCT=config._RENDEMENT_LIQUIDITES_DEFAUT, MARKETAUX_API_KEY="",
        SUBSTITUTS_2022={"AEEM.PA": {"ticker": "SUBSTITUT.DE", "nom": "Indice de substitution fictif"}})
    aujourdhui = pd.Timestamp.today().normalize()

    def cours_et_dividendes(ticker, periode, fx_close=None):
        return (serie_simulee(ticker, marche, pd.bdate_range(end=aujourdhui, periods=JOURS_COURS)),
                dividendes_simules(marche[ticker]["dividende"], aujourdhui))

    def cours_non_ajustes(ticker, debut):
        """DEMO.PA, vendue, reste sans cours exprès : le trou de la courbe réelle et son message sont visibles. La division de
        LR.PA est celle du journal fictif ; comme chez Yahoo, les cours simulés en sont déjà ajustés."""
        serie = serie_simulee(ticker, marche, pd.bdate_range(end=aujourdhui, periods=JOURS_COURS))[lambda s: s.index >= pd.Timestamp(debut)]
        divisions = pd.Series({pd.Timestamp("2024-09-02"): 5.0} if ticker == "LR.PA" else {}, dtype=float)
        return rm.CoursBruts(serie, divisions, serie)

    def cours_entre(ticker, debut, fin):  # rejeu de 2022 : une ligne sans cours ni substitut, une autre avec un substitut
        if ticker in ("AD.AS", "AEEM.PA"):
            raise rm.CoursIntrouvable(f"{ticker} n'existait pas en 2022 (aperçu).")
        return serie_simulee({"SUBSTITUT.DE": "AEEM.PA"}.get(ticker, ticker), marche, pd.bdate_range(debut, fin))

    def cours_crypto(ticker, periode, fx_close=None, semaine_complete=False):
        return serie_simulee(ticker, marche, pd.date_range(end=aujourdhui, periods=366))

    def cours_indice(symbole):  # l'or est absent de la fixture : le cas « — » reste visible
        return serie_simulee(symbole, indices or {}, pd.bdate_range(end=aujourdhui, periods=65))

    sources_macro = macro.sources() if previsions_macro else {}
    m = previsions_macro or {}

    def publie(cle, *periodes):  # dernière valeur, puis la précédente
        return macro._actuel(list(zip(periodes, m["actuels"][cle])))

    def ocde():
        annees = [str(aujourdhui.year + n) for n in (-1, 0, 1, 2)]
        return {"edition": 99, **{cle: {i: dict(zip(annees, v)) for i, v in m[cle].items()} for cle in ("projections", "precedentes")}}

    def enquete(cle):
        v = m["enquete"][cle]
        detail = {"tranches": v, "n": 12, "moyenne": None} if isinstance(v[0], list) else {"valeurs": v, "n": len(v), "moyenne": sum(v) / len(v)}
        return {"annee": macro.annee_cible(aujourdhui), "periode": trimestres[0], **detail}

    mois = pd.period_range(end=aujourdhui, periods=3, freq="M")
    trimestres = [f"{p.year}-Q{p.quarter}" for p in reversed(pd.period_range(end=aujourdhui, periods=3, freq="Q"))]
    sources_macro.update({
        "ocde": ocde, "enquete_bce": lambda: {c: enquete(c) for c in m["enquete"] if c != "croissance_us"},
        "enquete_fed": lambda: {**enquete("croissance_us"), "n": None},
        "taux_bce": lambda: {**publie("taux_bce", *(f"{aujourdhui - pd.Timedelta(days=n):%Y-%m-%d}" for n in (10, 190))), "depuis": True},
        "taux_longs": lambda: publie("taux_longs", str(mois[1]), str(mois[0])), "inflation": lambda: publie("inflation", str(mois[1]), str(mois[0])),
        "pib": lambda: {c: publie(c, *trimestres[1:]) for c in ("croissance_euro", "croissance_us")}})

    def serie_macro(symbole):
        return serie_simulee(symbole, {**(indices or {}), **m.get("taux", {})}, pd.bdate_range(end=aujourdhui, periods=JOURS_COURS))

    with mock.patch.multiple(config, **remplacements), \
         mock.patch.multiple(macro, sources=lambda: sources_macro, taux_allemand=serie_macro, cours_yahoo=serie_macro), \
         mock.patch.object(marches, "cours_indice", cours_indice), \
         mock.patch.object(rm, "historique_et_dividendes", cours_et_dividendes), \
         mock.patch.object(rm, "historique_prix", cours_crypto), \
         mock.patch.object(rm, "cours_non_ajustes", cours_non_ajustes), \
         mock.patch.object(rm, "cours_entre", cours_entre), \
         mock.patch.object(rm, "telecharger_taux_fx", return_value=None), \
         mock.patch.object(dv, "_fetch_yfinance", side_effect=RuntimeError("dividende absent de la fixture")), \
         mock.patch.object(generateur_rapport, "notifier_macos"):
        yield


def cours_passe(data: dict, ticker: str, moment: datetime) -> float | None:
    """Cours simulé d'une ligne à une date passée, lu dans la section `cours` du rapport."""
    dates, valeurs = data["cours"]["dates"], data["cours"]["valeurs"].get(ticker) or []
    return next((v for d, v in zip(reversed(dates), reversed(valeurs)) if d <= f"{moment:%Y-%m-%d}" and v is not None), None)


def rapport_anterieur(data: dict, moment: datetime) -> dict:
    """Rapport antérieur, sans liste « alertes » (ancien format) : une ligne vendue depuis, une achetée, une renforcée, des
    liquidités dépensées, une perte apparue et une autre disparue."""
    positions = []
    for p in data["positions"]:
        if p["ticker"] == "AD.AS":
            continue  # achetée depuis
        ancienne = {**p, "quantite": {"AIR.PA": 20, "CASH": 8200}.get(p["ticker"], p["quantite"]),
                    "prix_actuel": cours_passe(data, p["ticker"], moment) or p["prix_actuel"], "date_cours": f"{moment:%Y-%m-%d}"}
        if p["ticker"] == "RMS.PA":
            ancienne.update(prix_actuel=640.0, performance_pct=-11.11)
        ancienne["valeur"] = round(ancienne["quantite"] * ancienne["prix_actuel"], 2)
        positions.append(ancienne)
    vendue = next(p for p in data["positions"] if p["ticker"] == "SAN.PA")
    positions.append({**vendue, "ticker": "DEMO.PA", "nom": "Société fictive", "quantite": 12, "prix_achat": 50.0,
                      "prix_actuel": 38.0, "valeur": 456.0, "performance_pct": -24.0, "date_cours": f"{moment:%Y-%m-%d}"})
    ancien = {k: v for k, v in data.items() if k != "alertes"}
    total = round(sum(p["valeur"] for p in positions), 2)
    return {**ancien, "genere_le": moment.isoformat(timespec="seconds"), "date": f"{moment:%Y-%m-%d}", "positions": positions,
            "metriques_globales": {**data["metriques_globales"], "valeur_totale": total, "var_95_portefeuille": round(
                data["metriques_globales"]["var_95_portefeuille"] * 1.04, 2)}}


def ajouter_rapports_precedents(ecarts_jours: tuple[int, ...] = (75, 61, 47, 40, 26, 12, 7)) -> None:
    """Rapports irrégulièrement espacés avant celui qui vient d'être généré, pour que les courbes d'évolution aient un
    passé : le plus récent, du mercredi précédent, a son fichier JSON, les autres seulement leur ligne d'index ; l'un d'eux, généré pendant une
    saisie incomplète, est exclu."""
    mercredi = (datetime.now().weekday() - 2) % 7 or 7
    ecarts_jours = (*(j for j in ecarts_jours if j != mercredi), mercredi)
    index = config.RAPPORTS_DIR / "historique_rapports.json"
    suivi = prevu_realise.mettre_a_jour_suivi()
    donnees_du_jour, _, _ = dl.charger_rapport()
    rapports = json.loads(index.read_text(encoding="utf-8"))
    courant = next(iter(rapports.values()))
    variables = {}
    for jours in ecarts_jours:
        moment, i = datetime.fromisoformat(courant["genere_le"]) - timedelta(days=jours), jours / 7
        facteur = 1 - 0.006 * i + 0.01 * math.sin(i)
        nom = f"data_dashboard_{moment:%Y-%m-%d_%H%M%S}.json"
        if jours == ecarts_jours[-1]:  # indexé par l'application, comme un vrai fichier
            ancien = rapport_anterieur(donnees_du_jour, moment)
            (config.RAPPORTS_DIR / nom).write_text(json.dumps(ancien), encoding="utf-8")
            variables[ancien["genere_le"]] = ancien["metriques_globales"]["var_95_portefeuille"]
            continue
        if jours == 26:
            facteur *= 0.55
            config.RAPPORTS_EXCLUS_FILE.write_text(json.dumps({nom: moment.isoformat(timespec="seconds")}), encoding="utf-8")
        rapports[nom] = {
            **{k: round(v * facteur, 2) if isinstance(v, float) else v for k, v in courant.items()},
            "genere_le": moment.isoformat(timespec="seconds"), "date": f"{moment:%Y-%m-%d}"}
        variables[moment.isoformat(timespec="seconds")] = round(courant["var95"] * facteur, 2)
        # Suivi des prévisions : le rapport tel qu'il aurait été, avec les cours simulés de ce jour-là
        ancien = rapport_anterieur(donnees_du_jour, moment)
        suivi[nom] = {**(prevu_realise.resumer_rapport(ancien, nom) or {}), "moment": moment.isoformat(timespec="seconds")}
    index.write_text(json.dumps(rapports), encoding="utf-8")
    config.SUIVI_PREVISIONS_FILE.write_text(json.dumps(suivi), encoding="utf-8")
    config.VAR_HISTORY_FILE.write_text(json.dumps(variables), encoding="utf-8")


def previsions_fictives(api, data: dict) -> dict:
    """Document de thèses de la fixture, un an d'avis tirés au sort (aucun talent : le bilan doit rester proche de 0,25), puis l'avis du jour."""
    aujourdhui, tirage = datetime.now(), np.random.default_rng(7)
    theses = re.sub(r"\{JOUR\+(\d+)\}", lambda m: f"{aujourdhui + timedelta(days=int(m[1])):%Y-%m-%d}",
                    (FIXTURES / "apercu_theses.json").read_text(encoding="utf-8"))
    config.THESES_FILE.write_text(theses, encoding="utf-8")
    tickers = [t for t in dict.fromkeys(p["ticker"] for p in data["positions"]) if t != "CASH"]

    def avis(jours: int, lignes: list[str]) -> dict:
        return {"version": 1, "date": f"{aujourdhui - timedelta(days=jours):%Y-%m-%d}", "synthese": "Avis fictif : rien de déclenché cette semaine.",
                "lignes": [{"ticker": t, "these": {"RMS.PA": "fragilisee", "GLE.PA": "invalidee"}.get(t, "intacte"), "horizon_jours": 30,
                            "proba_battre_indice_pct": int(tirage.integers(6, 15)) * 5, "raison": "Raison fictive, tirée au sort pour l'aperçu.",
                            "invalidation": "Condition fictive."} for t in lignes],
                "evenements": [{"date": f"{aujourdhui - timedelta(days=jours - 12):%Y-%m-%d}", "nom": "Réunion fictive de la BCE",
                                "attendu": "Statu quo", "tickers": ["GLE.PA", "ALV.DE"]}]}

    anciens = [avis(j, [*tickers[:-1], "DEMO.PA"] if j == 98 else tickers[:-1]) for j in range(301, 6, -7)]  # DEMO.PA : vendue, non mesurable
    config.PREVISIONS_FILE.write_text(json.dumps({"previsions": anciens}), encoding="utf-8")
    texte = json.dumps(avis(0, tickers[:-1]), indent=1, ensure_ascii=False)
    res = {"texte": texte, "avant": api.get_previsions(), "examen": api.check_prevision(texte), "refus": api.check_prevision("texte sans JSON"),
           "apres": api.save_prevision(texte)["etat"], "doublon": api.check_prevision(texte), "consigne": previsions.consigne(data)}
    return res


def construire_donnees() -> dict:
    """Réponses de la vraie DashboardAPI pour le portefeuille fictif."""
    from dashboard import app  # import tardif : demande pywebview, sans ouvrir de fenêtre

    fixture = json.loads((FIXTURES / "apercu.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp, environnement_fictif(Path(tmp), fixture["marche"], fixture["indices"], fixture["macro"]):
        shutil.copyfile(FIXTURES / "apercu_positions.csv", config.POSITIONS_CSV)
        shutil.copyfile(FIXTURES / "apercu_transactions.csv", config.TRANSACTIONS_CSV)
        config.NOTES_FILE.write_text(json.dumps(fixture["notes"]), encoding="utf-8")
        config.CIBLES_FILE.write_text(json.dumps(fixture["cibles"]), encoding="utf-8")
        config.STRATEGIE_FILE.write_text(fixture["strategie"], encoding="utf-8")
        generateur_rapport.generer(cours_frais=True)
        generateur_crypto.generer()
        ajouter_rapports_precedents()
        api = app.DashboardAPI()
        donnees = {"donnees": api.get_data(), "crypto": api.get_crypto(), "historique": api.get_history(),
                   "lignes": api.get_positions_rows(), "notes": api.get_notes(), "journal": api.get_journal(),
                   "reprise": api.get_positions_initiales(f"{datetime.now():%Y-%m-%d}")}
        operations = import_courtier.lire_export((FIXTURES / "apercu_export_operations.csv").read_bytes())
        donnees["import"] = {"operations": operations, "sans_tickers": api.prepare_import(operations, {}),
                             "avec_tickers": api.prepare_import(operations, fixture["isin"])}
        donnees["rapport_ia"] = {nom: rapport_ia.rediger(donnees["donnees"]["data"], donnees["historique"], masquer)
                                 for nom, masquer in (("complet", False), ("masque", True))}
        donnees["cibles"] = api.get_cibles()
        donnees["macro"] = api.get_macro(True)
        donnees["previsions"] = previsions_fictives(api, donnees["donnees"]["data"])
        donnees["reequilibrage"] = {"complet": api.calculer_reequilibrage("complet"),
                                    "apport": {a: api.calculer_reequilibrage("apport", a) for a in APPORTS}}
        compare = donnees["donnees"]["derived"]["comparaison"]["precedent"]["fichier"]
        sans = api.set_report_excluded(compare, True)
        donnees.update(rapport_compare=compare, derived_sans_compare=sans["derived"])
    if not donnees["donnees"]["status"]["ok"]:
        raise SystemExit(f"ERREUR : {donnees['donnees']['status']['error']}")
    maintenant = datetime.now()
    items = [{**{k: v for k, v in a.items() if k != "age_heures"},
              "date": (maintenant - timedelta(hours=a["age_heures"])).astimezone().isoformat(timespec="seconds")}
             for a in fixture["actualites"]]
    donnees["actualites"] = {"success": True, "items": items, "erreurs": [], "source": "aperçu",
                             "recupere_le": maintenant.isoformat(timespec="seconds")}
    return donnees


def construire_html(donnees: dict) -> str:
    """index.html du projet en un seul fichier : css/, js/ et assets/ intégrés (certains navigateurs refusent de charger des
    fichiers voisins depuis une page locale), API simulée placée avant les scripts."""
    html = config.INDEX_HTML.read_text(encoding="utf-8")

    def contenu(chemin: str) -> str:
        return (config.DASHBOARD_DIR / chemin).read_text(encoding="utf-8")

    def script(chemin: str) -> str:  # sourceURL : la console cite js/core.js, et non apercu.html
        code = contenu(chemin).replace("</script", "<\\/script")
        return f"<script>{code}\n//# sourceURL={chemin}\n</script>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', lambda m: f"<style>{contenu(m.group(1))}</style>", html)
    html = re.sub(r'<script src="([^"]+)"></script>', lambda m: script(m.group(1)), html)
    oublie = re.search(r'\b(?:src|href)="((?:assets|css|js)/[^"]*)"', html)
    if oublie:
        raise SystemExit(f"ERREUR : {oublie.group(1)} n'est pas intégré à l'aperçu (balise d'une forme inconnue).")
    json_js = json.dumps(donnees, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    api = f"<script>{API_SIMULEE.replace('__DONNEES__', json_js)}</script>"
    return html.replace("<head>", f"<head>\n{api}", 1).replace("<title>", "<title>Aperçu (données fictives) — ", 1)


def generer_apercu(sortie: Path = SORTIE) -> Path:
    ecrire_atomique(sortie, construire_html(construire_donnees()))
    return sortie


def main() -> None:
    config.rendre_fichiers_prives()
    logging.getLogger().addHandler(logging.NullHandler())  # avertissements attendus (ligne sans cours, dividende absent)
    sortie = generer_apercu()
    print(f"✅ Aperçu écrit : {sortie}")
    if "--ouvrir" in sys.argv[1:]:
        webbrowser.open(sortie.as_uri())


if __name__ == "__main__":
    main()
