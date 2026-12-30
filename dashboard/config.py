# -*- coding: utf-8 -*-
"""
Configuration centralisée du dashboard : chemins, constantes métier, logging.

La liste des tickers Core et les bornes de leur cible peuvent être surchargées
sans toucher au code via un fichier optionnel `config_dashboard.json` à la racine
du projet (voir README.md). Ce module n'utilise que la bibliothèque standard.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

log = logging.getLogger("dashboard.config")

# --- Chemins ---------------------------------------------------------------
DASHBOARD_DIR = Path(__file__).resolve().parent
ROOT_DIR = DASHBOARD_DIR.parent
RAPPORTS_DIR = ROOT_DIR / "rapports"
POSITIONS_CSV = ROOT_DIR / "positions.csv"
TRANSACTIONS_CSV = ROOT_DIR / "transactions.csv"   # journal des opérations, hors crypto (transactions.py)
CORRESPONDANCES_FILE = ROOT_DIR / "correspondances_isin.json"  # ISIN -> ticker, pour l'import (import_courtier.py)
NOTES_FILE = ROOT_DIR / "notes_positions.json"  # thèse, condition de sortie et date de révision par ticker
CIBLES_FILE = ROOT_DIR / "cibles.json"          # poids cibles, liquidités, frais et taille minimale des ordres (cibles.py)
STRATEGIE_FILE = ROOT_DIR / "strategie.md"      # objectif, cibles et règles, repris en tête du rapport Markdown
THESES_FILE = ROOT_DIR / "theses.json"          # document des thèses : seuils actés, calendrier, conditions (previsions.py)
PREVISIONS_FILE = ROOT_DIR / "previsions.json"  # avis hebdomadaires de l'IA, jamais modifiés une fois enregistrés
BACKUPS_DIR = ROOT_DIR / "sauvegardes"
LOGS_DIR = ROOT_DIR / "logs"
CACHE_DIR = ROOT_DIR / "cache"
FICHIER_LOG = LOGS_DIR / "generateur.log"
VERROU_GENERATEUR = CACHE_DIR / "generateur.lock"
VAR_HISTORY_FILE = RAPPORTS_DIR / "historique_var.json"
RAPPORTS_EXCLUS_FILE = RAPPORTS_DIR / "rapports_exclus.json"  # rapports écartés de la courbe et des comparaisons
SUIVI_PREVISIONS_FILE = RAPPORTS_DIR / "suivi_previsions.json"  # positions et fourchette de chaque rapport (prevu_realise.py)
AVIS_DEPOT_DIR = RAPPORTS_DIR / "avis_ia"  # avis_AAAA-MM-JJ.json déposés par une tâche automatique (previsions.py)
SUIVI_AVIS_FILE = RAPPORTS_DIR / "suivi_avis.json"  # résultat des avis arrivés à échéance (previsions.py)
MACRO_CACHE_FILE = CACHE_DIR / "macro_cache.json"  # dernières réponses des sources macro (macro.py), reprises si l'une ne répond pas
CONFIG_FILE = ROOT_DIR / "config_dashboard.json"
VENV_DIR = ROOT_DIR / "venv"
GENERATEUR = ROOT_DIR / "generateur_rapport.py"
INDEX_HTML = DASHBOARD_DIR / "index.html"
CRYPTO_RAPPORTS_DIR = RAPPORTS_DIR / "crypto"       # rapports crypto, séparés et générés à la demande
GENERATEUR_CRYPTO = ROOT_DIR / "generateur_crypto.py"

# --- Paramètres financiers & analyse (générateur de rapport) ---------------
BENCHMARK_TICKER = "CW8.PA"
BENCHMARKS_SECOURS = ["EWLD.PA"]  # même indice, utilisé si CW8.PA est indisponible
BENCHMARK_INDICE = "MSCI World"  # indice suivi par ces ETF, nommé dans le rapport Markdown
# Indices de l'accueil (marches.py). en_points : variation en points et non en % ; hausse_favorable : colorée en vert ou en rouge
INDICES_MARCHE: list[dict] = [
    {"nom": "CAC 40", "symbole": "^FCHI", "decimales": 0, "unite": "", "en_points": False, "hausse_favorable": True},
    {"nom": "Stoxx 600", "symbole": "^STOXX", "decimales": 1, "unite": "", "en_points": False, "hausse_favorable": True},
    {"nom": "S&P 500", "symbole": "^GSPC", "decimales": 0, "unite": "", "en_points": False, "hausse_favorable": True},
    {"nom": "Volatilité (VIX)", "symbole": "^VIX", "decimales": 1, "unite": "", "en_points": True, "hausse_favorable": False},
    {"nom": "Taux US 10 ans", "symbole": "^TNX", "decimales": 2, "unite": " %", "en_points": True, "hausse_favorable": False},
    {"nom": "Euro / dollar", "symbole": "EURUSD=X", "decimales": 3, "unite": " $", "en_points": False, "hausse_favorable": False},
    {"nom": "Pétrole Brent", "symbole": "BZ=F", "decimales": 1, "unite": " $", "en_points": False, "hausse_favorable": False},
    {"nom": "Or (once)", "symbole": "GC=F", "decimales": 0, "unite": " $", "en_points": False, "hausse_favorable": False},
]
HISTORIQUE_PERIODE = "1y"
HISTORIQUE_RISQUE = "5y"
TAUX_SANS_RISQUE = 0.02
FENETRE_MM = 50  # moyenne mobile (MM50), en jours de cours : surchauffe et courbe de la fiche
MC_COUVERTURE_MIN = 0.6
MC_N_SIMULATIONS = 10000
MC_HORIZON_JOURS = 252
MC_TAILLE_BLOC = 20
MC_GRAINE = 42
MC_QUANTILE_REGIME_AGITE = 0.75
MC_SEUIL_DRAWDOWN = 0.15
MC_SCENARIOS = [  # rendement imposé aux placements ; liquidités : RENDEMENT_LIQUIDITES_PCT
    {"id": "prudent", "nom": "Prudent", "rendement_annuel": 0.0},
    {"id": "central", "nom": "Central", "rendement_annuel": 0.05},
    {"id": "favorable", "nom": "Favorable", "rendement_annuel": 0.08},
]

# --- Scénarios de choc (stress_tests.py) -------------------------------------
CHOC_MARCHE_PCT = -20.0  # transmis à chaque ligne par son bêta
CHOC_BANQUE_PCT = -30.0
CHOC_BANQUE_OPTIONS = ["Assurance", "Services_Financiers"]  # secteurs que l'on peut ajouter à « Banque »
# Rejeu de 2022 (rejeu_2022.py) : indice de substitution d'un ETF qui n'existait pas encore, à choisir vous-même. Exemple :
#     "MON-ETF.PA": {"ticker": "INDICE.DE", "nom": "Nom de l'indice proche"},
# Une ligne sans cours en 2022 et absente de cette liste est exclue du calcul et signalée.
SUBSTITUTS_2022: dict[str, dict[str, str]] = {}

SECTEURS_AUTORISES = [
    "Energie", "Assurance", "Banque", "Luxe", "Industrie", "Sante",
    "Ressources_Base", "Defense", "Multi_Sectoriel", "Services_Financiers",
    "Consommation_Base", "Consommation_Discretionnaire", "Technologie", "Telecoms",
    "Immobilier", "Services_Publics", "Cash", "Crypto"
]

ZONES_AUTORISEES = [
    "France", "Europe", "Allemagne", "Royaume_Uni", "Etats_Unis", "Japon", "Monde", "Marches_Emergents", "Cash"
]

# Écriture affichée d'un secteur, d'une zone ou d'un type. positions.csv et les rapports gardent leurs valeurs ; l'interface reçoit cette
# table avec les données du rapport (libelleClasse, core.js).
LIBELLES = {
    "Energie": "Énergie", "Sante": "Santé", "Defense": "Défense", "Ressources_Base": "Ressources de base",
    "Multi_Sectoriel": "Multisectoriel", "Services_Financiers": "Services financiers",
    "Consommation_Base": "Consommation de base", "Marches_Emergents": "Marchés émergents",
    "Consommation_Discretionnaire": "Consommation discrétionnaire", "Telecoms": "Télécoms", "Services_Publics": "Services publics",
    "Royaume_Uni": "Royaume-Uni", "Etats_Unis": "États-Unis",
    "action": "Action", "etf": "ETF", "crypto": "Crypto",
}


def libelle(valeur) -> str:
    return LIBELLES.get(str(valeur)) or str(valeur).replace("_", " ")

# --- Seuils d'alerte ---------------------------------------------------------
# Seule définition : utilisés par alertes.py (JSON, Markdown, notification) et transmis à l'interface par le JSON du rapport
# (methodologie.seuils_alerte), pour qu'une même alerte ait partout la même limite. La cible Core est plus bas.
# « grave » : au-delà, l'alerte passe de gravité moyenne à haute.
SEUILS_ALERTE: dict[str, float] = {
    "surchauffe_pct": 15,                    # ligne : écart à la MM50 au-delà duquel elle est « en surchauffe »
    "perte_pct": -15,                        # ligne : performance depuis l'achat
    "volatilite_pct": 40,                    # ligne : volatilité annualisée
    "correlation_forte": 0.65,               # deux lignes redondantes (corrélation arrondie à 2 décimales, comme affichée)
    "surchauffe_grave_pct": 30,
    "perte_grave_pct": -30,
    "volatilite_grave_pct": 60,
    "correlation_grave": 0.85,
    "liquidites_max_pct": 20,                # liquidités, en % de la valeur totale ; une cible plus haute dans cibles.json l'emporte
    "liquidites_max_grave_pct": 30,
    "core_ecart_grave_points": 10,           # part Core : distance à la borne la plus proche de la cible
    "volatilite_portefeuille_moderee_pct": 25,
    "volatilite_portefeuille_elevee_pct": 35,
    "beta_agressif": 1.2,                    # portefeuille : bêta (en valeur absolue)
}

# --- Paramètres techniques -------------------------------------------------
REFRESH_TIMEOUT_S = 300          # durée max du générateur de rapport
RAPPORT_PERIME_JOURS = 4         # au-delà, l'interface signale un rapport ancien
CACHE_MARCHE_MAX_S = 900         # âge max des cours réutilisés (15 min) ; ignorés par « Actualiser le rapport »
COURS_PERIME_JOURS = 7           # dernier cours plus ancien : ligne signalée (tolère un week-end de Pâques)
DIVISION_ECART_JOURS = 30        # performance réelle : écart de date admis entre une division du journal et celle de Yahoo
DECOUVERT_TOLERE = 0.01          # performance réelle : liquidités négatives tolérées, en part des titres (décalage de dates)
TROU_COURS_MAX_JOURS = 5         # jours ouvrés sans cours (place fermée, cours manquant) comblés par le dernier cours connu
COUVERTURE_COMMUNE_MIN = 0.9     # part minimale de la période commune à toutes les lignes (sinon poids renormalisés)
NB_SAUVEGARDES_MAX = 10          # sauvegardes conservées pour chacun : positions, transactions, notes, cibles, thèses et avis
NB_RAPPORTS_MAX = 10             # conservation glissante des rapports générés (évite saturation disque)
TREEMAP_LARGEUR_DEFAUT = 1000.0  # repli si la taille réelle du conteneur est inconnue
TREEMAP_HAUTEUR_DEFAUT = 310.0
POSITIONS_FIELDS = ["ticker", "nom", "type", "quantite", "prix_achat",
                    "secteur", "zone_geo", "a_verifier"]
TRANSACTIONS_FIELDS = ["date", "type", "ticker", "quantite", "prix_unitaire", "frais", "montant", "note"]

# --- Paramètres Actualités / Marketaux ------------------------------------
NEWS_CACHE_FILE = CACHE_DIR / "news_cache.json"
NEWS_FOURNISSEUR = "marketaux"
NEWS_PAR_TICKER = 3
NEWS_MAX_TOTAL = 30
NEWS_CACHE_S = 1800  # 30 min en mémoire (en plus du cache fichier quotidien)

# --- Valeurs métier par défaut (surchargeables) ----------------------------
_CORE_DEFAUT: list[str] = []  # facultatif : sans ligne Core, ni jauge, ni alerte, ni cible
_CORE_CIBLE_DEFAUT = (50.0, 70.0)
_RENDEMENT_LIQUIDITES_DEFAUT = 0.0  # % par an : les espèces d'un PEA ne sont pas rémunérées


def _nombre(valeur) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur) if math.isfinite(valeur) else None


def _lire_surcharge() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            contenu = json.load(f)
    except (OSError, ValueError) as exc:
        log.warning("config_dashboard.json ignoré (illisible) : %s", exc)
        return {}
    if not isinstance(contenu, dict):
        log.warning("config_dashboard.json ignoré : l'objet racine doit être un dictionnaire.")
        return {}
    return contenu


def _liste_tickers(surcharge: dict, cle: str, defaut: list[str]) -> frozenset[str]:
    valeur = surcharge.get(cle)
    if valeur is None:
        return frozenset(defaut)
    if isinstance(valeur, list) and all(isinstance(t, str) and t.strip() for t in valeur):
        return frozenset(t.strip().upper() for t in valeur)
    log.warning("config_dashboard.json : '%s' invalide, valeurs par défaut utilisées.", cle)
    return frozenset(defaut)


def _bornes_core(surcharge: dict) -> tuple[float, float]:
    mn = _nombre(surcharge.get("core_cible_min"))
    mx = _nombre(surcharge.get("core_cible_max"))
    if mn is None and mx is None:
        return _CORE_CIBLE_DEFAUT
    mn = _CORE_CIBLE_DEFAUT[0] if mn is None else mn
    mx = _CORE_CIBLE_DEFAUT[1] if mx is None else mx
    if not (0 <= mn <= mx <= 100):
        log.warning("config_dashboard.json : bornes Core incohérentes, valeurs par défaut utilisées.")
        return _CORE_CIBLE_DEFAUT
    return mn, mx


def _rendement_liquidites(surcharge: dict) -> float:
    brut = surcharge.get("rendement_liquidites_pct")
    if brut is None:
        return _RENDEMENT_LIQUIDITES_DEFAUT
    valeur = _nombre(brut)
    if valeur is None or not -5 <= valeur <= 20:
        log.warning("config_dashboard.json : 'rendement_liquidites_pct' invalide (-5 à 20 attendu), valeur par défaut utilisée.")
        return _RENDEMENT_LIQUIDITES_DEFAUT
    return valeur


_SURCHARGE = _lire_surcharge()
CORE_TICKERS: frozenset[str] = _liste_tickers(_SURCHARGE, "core_tickers", _CORE_DEFAUT)
CORE_CIBLE_MIN, CORE_CIBLE_MAX = _bornes_core(_SURCHARGE)
RENDEMENT_LIQUIDITES_PCT: float = _rendement_liquidites(_SURCHARGE)  # Monte Carlo seulement
# Clé d'API hors du code : variable d'environnement ou config_dashboard.json (sans clé : repli yfinance).
MARKETAUX_API_KEY: str = (
    os.environ.get("MARKETAUX_API_KEY")
    or str(_SURCHARGE.get("marketaux_api_key") or "")
).strip()


NON_CLASSE = "Non classé"  # secteur ou zone vide dans positions.csv


# --- Crypto (hors stratégie) -------------------------------------------------
def est_crypto(type_ligne, secteur) -> bool:
    """Ligne crypto de positions.csv (type « crypto » ou secteur « Crypto ») : exclue du portefeuille
    et du rapport principal, suivie à part dans la page Crypto."""
    return (str(type_ligne or "").strip().lower() == "crypto"
            or str(secteur or "").strip().lower() == "crypto")


# --- Liquidités --------------------------------------------------------------
def est_liquidites(ticker, type_ligne) -> bool:
    """Ligne de liquidités (ticker « CASH », ou type « Liquidités » / « cash ») : 1 unité = 1 €, sans cours à télécharger."""
    return (str(ticker or "").strip().upper() == "CASH"
            or str(type_ligne or "").strip().lower() in ("cash", "liquidités", "liquidites"))


# --- Environnement virtuel -------------------------------------------------
def venv_python() -> Path | None:
    """Interpréteur du venv du projet, s'il existe."""
    for relatif in (("bin", "python3"), ("Scripts", "python.exe")):
        p = VENV_DIR.joinpath(*relatif)
        if p.exists():
            return p
    return None


def dans_le_venv() -> bool:
    """Vrai si le processus courant tourne dans le venv du projet (basé sur sys.prefix,
    car l'exécutable d'un venv est un lien vers le Python système)."""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def relancer_dans_le_venv() -> None:
    """Relance le script dans le venv si nécessaire (sans boucle infinie)."""
    if os.environ.get("TQ_VENV_RELANCE") == "1":
        return
    py = venv_python()
    if py is None and VENV_DIR.is_dir():
        # venv copié depuis un autre Mac : son Python (lien absolu) n'existe pas ici.
        sys.stderr.write("⚠️  Le venv du projet est cassé (créé sur un autre Mac ou avec un autre Python).\n"
                         "   Lancez « outils/Réparer (nouveau Mac).command ».\n")
    if py is None or dans_le_venv():
        return
    os.environ["TQ_VENV_RELANCE"] = "1"
    os.execv(str(py), [str(py)] + sys.argv)


# --- Confidentialité -------------------------------------------------------
def rendre_fichiers_prives() -> None:
    """Fichiers et dossiers créés ensuite lisibles par leur seul propriétaire (rapports, journaux, caches)."""
    os.umask(0o077)


# --- Logging ---------------------------------------------------------------
def configurer_logging(niveau: int = logging.INFO) -> None:
    """Journal fichier tournant + console (utile : l'app desktop n'a pas de terminal)."""
    racine = logging.getLogger("dashboard")
    if racine.handlers:
        return
    racine.setLevel(niveau)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s : %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    racine.addHandler(console)
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        fichier = RotatingFileHandler(LOGS_DIR / "dashboard.log", maxBytes=512_000,
                                      backupCount=3, encoding="utf-8")
        fichier.setFormatter(fmt)
        racine.addHandler(fichier)
    except OSError as exc:
        racine.warning("Journal fichier indisponible : %s", exc)
