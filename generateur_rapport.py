# -*- coding: utf-8 -*-
"""
Générateur du rapport quant : lit positions.csv, télécharge les cours (yfinance), calcule les métriques
et écrit dans rapports/ un rapport Markdown + le JSON lu par le dashboard (un jeu de fichiers par exécution).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard import config  # noqa: E402  (stdlib uniquement : importable avant le venv)

if __name__ == "__main__":  # relance dans ./venv (pas lors d'un import, ex. par les tests)
    config.relancer_dans_le_venv()

import json  # noqa: E402
import logging  # noqa: E402
import subprocess  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import date, datetime  # noqa: E402
from logging.handlers import RotatingFileHandler  # noqa: E402

import pandas as pd  # noqa: E402

from dashboard import alertes as al  # noqa: E402
from dashboard import cibles  # noqa: E402
from dashboard import comparaison  # noqa: E402
from dashboard import data_loader as dl  # noqa: E402
from dashboard import dividendes as dv  # noqa: E402
from dashboard import macro  # noqa: E402
from dashboard import marches  # noqa: E402
from dashboard import monte_carlo as mc  # noqa: E402
from dashboard import performance_reelle  # noqa: E402
from dashboard import positions_csv as pcsv  # noqa: E402
from dashboard import prevu_realise  # noqa: E402
from dashboard import rapport_ia  # noqa: E402
from dashboard import rejeu_2022  # noqa: E402
from dashboard import risk_module as rm  # noqa: E402
from dashboard.io_utils import ecrire_atomique, json_propre  # noqa: E402

log = logging.getLogger("generateur_rapport")

SEUILS = config.SEUILS_ALERTE
TELECHARGEMENTS_PARALLELES = 6
NON_CLASSE = config.NON_CLASSE
COLONNES_REQUISES = {"ticker", "nom", "type", "quantite", "prix_achat", "secteur", "zone_geo"}


def configurer_logging() -> None:
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    handlers: list[logging.Handler] = [RotatingFileHandler(config.FICHIER_LOG, maxBytes=512_000, backupCount=2, encoding="utf-8"),
                logging.StreamHandler(sys.stdout)]
    for h in handlers:
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=handlers)


@contextmanager
def verrou_exclusif():
    """Empêche deux générations simultanées (double-clic, bouton + tâche planifiée…)."""
    try:
        import fcntl
    except ImportError:  # Windows : pas de verrou, comportement inchangé
        yield
        return
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.VERROU_GENERATEUR, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Une génération de rapport est déjà en cours : réessayez dans un instant.") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# Données
# ---------------------------------------------------------------------------
def charger_positions() -> pd.DataFrame:
    """Lignes hors crypto (rapport séparé : generateur_crypto.py). Arrête la génération si une ligne est invalide."""
    try:
        lignes = pcsv.lire_positions(COLONNES_REQUISES, crypto=False)
    except pcsv.PositionsIllisibles as exc:
        raise SystemExit(f"ERREUR : {exc}") from exc
    for ligne in lignes:  # sinon la valeur de la ligne manquerait dans les totaux par secteur et par zone
        ligne["secteur"] = ligne["secteur"] or NON_CLASSE
        ligne["zone_geo"] = ligne["zone_geo"] or NON_CLASSE
    df = pd.DataFrame(lignes, columns=None if lignes else sorted(COLONNES_REQUISES))
    df["quantite"] = pd.to_numeric(df["quantite"])
    df["prix_achat"] = pd.to_numeric(df["prix_achat"], errors="coerce")  # prix d'achat vide : NaN

    for ligne in df.itertuples(index=False):
        if ligne.secteur not in config.SECTEURS_AUTORISES:
            log.warning("Secteur inconnu '%s' pour %s", ligne.secteur, ligne.nom)
        if ligne.zone_geo not in config.ZONES_AUTORISEES:
            log.warning("Zone inconnue '%s' pour %s", ligne.zone_geo, ligne.nom)
        if ligne.quantite == 0:
            log.warning("Quantité nulle pour %s : vérifie positions.csv", ligne.nom)
    return df


def telecharger_historiques_et_dividendes(tickers: list[str], periode: str,
                                          cours_frais: bool = False) -> tuple[dict, dict, str]:
    """Télécharge prix ET dividendes en une seule passe parallèle. Les cours de moins de CACHE_MARCHE_MAX_S sont
    réutilisés, sauf si `cours_frais`. Retourne aussi l'heure de téléchargement des cours les plus anciens."""
    uniques = list(dict.fromkeys(tickers))
    cache_path = config.CACHE_DIR / "market_cache.json"
    cache = {} if cours_frais else rm.charger_cache_marche(cache_path, periode, age_max_s=config.CACHE_MARCHE_MAX_S)
    maintenant = datetime.now().isoformat(timespec="seconds")
    a_charger = [t for t in uniques if t not in cache]
    if cache and not a_charger:
        log.info("Historiques chargés depuis le cache récent (%d tickers).", len(uniques))
    elif cache:
        log.info("Cache récent : %d réutilisés, %d à télécharger.", len(uniques) - len(a_charger), len(a_charger))

    fx_close = rm.telecharger_taux_fx(periode) if any(t.endswith("-USD") for t in a_charger) else None

    def un(t):
        try:
            serie, div = rm.historique_et_dividendes(t, periode, fx_close=fx_close)
            return t, serie, div
        except rm.DonneesIntrouvables as exc:
            return t, exc, None

    nouveaux = []
    if a_charger:
        with ThreadPoolExecutor(max_workers=TELECHARGEMENTS_PARALLELES) as pool:
            nouveaux = list(pool.map(un, a_charger))

    historiques, dividendes = {}, {}
    for t in uniques:
        if t in cache:
            historiques[t], dividendes[t], _ = cache[t]
    nouveaux_valides = {}
    for t, s, d in nouveaux:
        historiques[t] = s
        if not isinstance(s, Exception) and d is not None:
            dividendes[t] = d
            nouveaux_valides[t] = (s, d, maintenant)
    if nouveaux_valides:
        fusion = {**cache, **nouveaux_valides}
        rm.sauvegarder_cache_marche(cache_path, periode, fusion)
    return historiques, dividendes, min([maintenant, *(cache[t][2] or maintenant for t in uniques if t in cache)])


def construire_rendements_risque(historiques_longs: dict, tickers: list[str], rendements_courts: dict) -> pd.DataFrame:
    """Rendements quotidiens sur l'historique de RISQUE (ex. 5 ans), sans second téléchargement."""
    series = {}
    for t in tickers:
        serie = historiques_longs.get(t)
        if serie is None or isinstance(serie, Exception):
            if t in rendements_courts:
                series[t] = rendements_courts[t]
        else:
            series[t] = rm.rendements_quotidiens(serie)
    return pd.DataFrame(series).sort_index()


def exporter_benchmark(serie_bench: pd.Series, index_nav: pd.Index, nom: str = config.BENCHMARK_TICKER) -> dict | None:
    """Benchmark aligné sur les dates de la courbe NAV (None si impossible : le dashboard n'invente rien)."""
    try:
        idx = pd.to_datetime(index_nav).normalize()
        alignee = serie_bench.reindex(idx, method="ffill")
        valeurs = [None if pd.isna(v) else round(float(v), 4) for v in alignee.to_numpy()]
        if sum(v is not None for v in valeurs) < 2:
            return None
        return {"nom": nom, "valeurs": valeurs}
    except Exception as e:  # noqa: BLE001 - le benchmark ne doit jamais bloquer le rapport
        log.warning("Export du benchmark impossible : %s", e)
        return None


def exporter_cours(historiques_longs: dict, tickers: list[str]) -> dict:
    """Cours sur HISTORIQUE_PERIODE pour la fiche de chaque ligne, précédés de ceux qu'il faut pour que la MM50 soit connue
    dès le premier jour affiché (elle est calculée à l'ouverture : lignes.courbe_ligne). Un seul axe de dates pour toutes les
    lignes, None les jours sans cours : une liste de dates par ligne pèserait plus du double."""
    series = {}
    for t in tickers:
        serie = historiques_longs.get(t)
        if serie is None or isinstance(serie, Exception):
            continue
        serie = serie.dropna()
        series[t] = serie.tail(len(rm.decouper_periode(serie, config.HISTORIQUE_PERIODE)) + config.FENETRE_MM - 1)
    if not series:
        return {"dates": [], "valeurs": {}}
    tableau = pd.DataFrame(series).sort_index()
    return {"dates": [f"{d:%Y-%m-%d}" for d in tableau.index],  # au centime, comme prix_actuel ; plus fin sous 1 €
            "valeurs": {t: [None if pd.isna(v) else round(float(v), 2 if v >= 1 else 6) for v in tableau[t]] for t in tableau}}


def combler_trous_courts(rendements: pd.DataFrame) -> pd.DataFrame:
    """Rendement nul les jours sans cours (place fermée, cours manquant), comme si le dernier cours était reporté : la
    variation figure déjà dans le rendement du jour de cotation suivant. Sans cela, un jour manquant pour une seule ligne
    ferait disparaître le rendement de toutes les autres. Limité à TROU_COURS_MAX_JOURS ; rien avant le premier rendement."""
    trous = rendements.isna() & rendements.ffill(limit=config.TROU_COURS_MAX_JOURS).notna()
    return rendements.mask(trous, 0.0)


def calculer_rendements_portefeuille(rendements: dict[str, pd.Series], poids: dict[str, float]
                                     ) -> tuple[pd.Series, pd.DataFrame, str]:
    """(rendements quotidiens du portefeuille, matrice de corrélation, description de la méthode) sur HISTORIQUE_PERIODE.

    Si toutes les lignes couvrent (presque) toute la période, seuls les jours communs sont utilisés. Sinon (ligne récente
    ou cours arrêtés), les poids disponibles chaque jour sont renormalisés, pour qu'une seule ligne ne raccourcisse pas
    l'historique de tout le portefeuille."""
    tous = pd.DataFrame(rendements).sort_index()
    if tous.empty:
        return pd.Series(dtype=float), tous.corr(), f"aucune ligne cotée sur {config.HISTORIQUE_PERIODE}"
    # Fenêtre commune, comptée depuis le cours le plus récent (une ligne arrêtée a sa propre fenêtre, plus ancienne)
    tous = rm.decouper_periode(combler_trous_courts(tous), config.HISTORIQUE_PERIODE)
    communs = tous.dropna()
    if len(communs) >= config.COUVERTURE_COMMUNE_MIN * len(tous):
        return (communs.mul(pd.Series(poids)).sum(axis=1), communs.corr(),
                f"rendements quotidiens communs à toutes les lignes sur {config.HISTORIQUE_PERIODE} "
                f"({len(communs)} jours ouvrés)")
    log.info("%d jours communs sur %d : poids renormalisés sur les lignes disponibles.", len(communs), len(tous))
    serie, _ = mc.serie_portefeuille(tous, poids, config.MC_COUVERTURE_MIN)
    return serie, tous.corr(min_periods=20), (
        f"corrélations par paires (min. 20 jours communs) sur {config.HISTORIQUE_PERIODE} ({len(tous)} jours ouvrés)")


def cours_perimes(resultats: list[dict], aujourdhui: date | None = None) -> list[dict]:
    """Lignes (une par ticker) dont le dernier cours date de plus de COURS_PERIME_JOURS."""
    aujourdhui = aujourdhui or date.today()
    uniques = {r["ticker"]: r for r in resultats if r.get("date_cours")}
    return [r for r in uniques.values()
            if (aujourdhui - date.fromisoformat(r["date_cours"])).days > config.COURS_PERIME_JOURS]


def _date_fr(iso: str) -> str:
    return f"{date.fromisoformat(iso):%d/%m/%Y}"


def choisir_benchmark(historiques: dict, candidats: list[str], aujourdhui: date | None = None) -> tuple[str | None, str | None]:
    """(benchmark, avertissement) : premier candidat dont les cours sont à jour ; à défaut, premier disponible, signalé."""
    disponibles = [t for t in candidats if not isinstance(historiques[t], Exception)]
    if not disponibles:
        return None, None
    dates = {t: f"{historiques[t].index[-1]:%Y-%m-%d}" for t in disponibles}
    perimes = {r["ticker"] for r in cours_perimes([{"ticker": t, "date_cours": d} for t, d in dates.items()], aujourdhui)}
    a_jour = [t for t in disponibles if t not in perimes]
    if a_jour:
        return a_jour[0], None
    choix = disponibles[0]
    return choix, (f"Benchmark {choix} : dernier cours du {_date_fr(dates[choix])}. Bêta, corrélation au marché et courbe de "
                   "comparaison à vérifier.")


def calculer_ligne(ligne, serie: pd.Series | None, rendements_benchmark: pd.Series) -> tuple[dict, pd.Series | None]:
    """Métriques d'une ligne de positions.csv (serie = historique de prix déjà téléchargé ; None pour le cash)."""
    base = {k: getattr(ligne, k) for k in ("ticker", "nom", "type", "secteur", "zone_geo", "quantite", "prix_achat")}
    if serie is None:  # CASH : risque nul ; Sharpe / corrélation / surchauffe non définis (jamais 0 inventé)
        return {**base, "ticker": "CASH", "prix_actuel": 1.0, "date_cours": None, "valeur": round(float(ligne.quantite), 2),
                "performance_pct": 0.0, "volatilite_pct": 0.0, "beta": 0.0, "correlation": None,
                "var95_pct": 0.0, "sharpe": None, "max_drawdown": 0.0, "surchauffe": None}, None

    rendements = rm.rendements_quotidiens(serie)
    prix_now = float(serie.iloc[-1])
    perf = rm.performance_pct(ligne.prix_achat, prix_now)
    resultat = {
        **base,
        "prix_actuel": round(prix_now, 2 if prix_now >= 1 else 6),  # au centime, un titre à 0,004 € vaudrait 0
        "date_cours": f"{serie.index[-1]:%Y-%m-%d}",
        "valeur": round(prix_now * ligne.quantite, 2),
        "performance_pct": round(perf, 2) if perf is not None else None,
        "volatilite_pct": rm.volatilite_annualisee(rendements),
        "beta": rm.beta(rendements, rendements_benchmark),
        "correlation": rm.correlation(rendements, rendements_benchmark),
        "var95_pct": rm.var_historique(rendements, 0.95),
        "sharpe": rm.ratio_sharpe(rendements, config.TAUX_SANS_RISQUE),
        "max_drawdown": rm.max_drawdown(serie),
        "surchauffe": rm.score_surchauffe(serie),
    }
    manquants = [k for k in ("performance_pct", "volatilite_pct", "beta", "correlation", "var95_pct",
                             "sharpe", "max_drawdown", "surchauffe") if resultat[k] is None]
    if manquants:
        log.warning("Indicateurs manquants pour %s : %s", ligne.nom, ", ".join(manquants))
    return resultat, rendements


# ---------------------------------------------------------------------------
# Sorties
# ---------------------------------------------------------------------------
def faire_tourner_rapports(dossier: Path, nb_max: int, garder: set[str] | None = None) -> None:
    """Conservation glissante des rapports (l'index d'historique a été mis à jour avant). `garder` : fichiers JSON conservés, avec leur
    Markdown, même s'ils sont plus anciens."""
    horodatages = {nom[len("data_dashboard_"):-len(".json")] for nom in garder or ()}
    for motif in ("data_dashboard_*.json", "rapport_*.md"):
        for vieux in sorted(dossier.glob(motif))[:-nb_max]:
            if vieux.stem.split("_", motif.count("_"))[-1] in horodatages:
                continue
            vieux.unlink(missing_ok=True)
            log.info("Ancien rapport supprimé (rotation) : %s", vieux.name)


def _applescript(texte: str) -> str:
    return texte.replace("\\", "\\\\").replace('"', '\\"')


def notifier_macos(valeur_totale: float, perf_globale: float | None, alertes: list[str]) -> None:
    if sys.platform != "darwin":
        return
    perf = "—" if perf_globale is None else f"{perf_globale:+.1f} %"
    sous_titre = f"NAV: {valeur_totale:,.0f} € | P&L: {perf}".replace(",", " ")
    autres = f" · et {len(alertes) - 2} autre{'s' if len(alertes) > 3 else ''}" if len(alertes) > 2 else ""
    corps = "⚠️ " + " · ".join(alertes[:2]) + autres if alertes else "✅ Aucun seuil d'alerte franchi"
    script = (f'display notification "{_applescript(corps)}" with title "📈 Rapport Quant" '
              f'subtitle "{_applescript(sous_titre)}" sound name "Glass"')
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=10)
    except Exception as e:  # noqa: BLE001
        log.warning("Notification macOS échouée : %s", e)


def message_cours_manquants(erreurs: dict[str, Exception], sans_aucun_cours: bool) -> str:
    """Explication affichée telle quelle dans l'interface : quelles lignes bloquent le rapport, et que faire."""
    if sans_aucun_cours:
        return "Aucun cours n'a pu être téléchargé. Vérifiez votre connexion internet, puis réessayez."
    introuvables = [t for t, exc in erreurs.items() if isinstance(exc, rm.CoursIntrouvable)]
    phrases = [str(exc) for t, exc in erreurs.items() if t not in introuvables]
    if introuvables:
        phrases.insert(0, f"Cours introuvable pour {', '.join(introuvables)}. Vérifiez l'orthographe du ticker dans la page "
                          "Positions ou réessayez plus tard.")
    return " ".join(phrases)


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------
def generer(cours_frais: bool = False) -> None:
    log.info("=== Démarrage génération rapport ===")
    config.RAPPORTS_DIR.mkdir(exist_ok=True)
    positions = charger_positions()
    if not (positions["quantite"] > 0).any():
        raise SystemExit("ERREUR : aucune ligne à évaluer dans positions.csv. Les cryptos ont leur propre rapport (page Crypto), et une "
                         "quantité de 0 ne compte pas.")
    taux_rf = config.TAUX_SANS_RISQUE

    tickers_lignes = [l.ticker for l in positions.itertuples(index=False) if not config.est_liquidites(l.ticker, l.type)]
    candidats_bench = [config.BENCHMARK_TICKER, *config.BENCHMARKS_SECOURS]
    tickers = candidats_bench + tickers_lignes
    log.info("Téléchargement unique de %d historiques + dividendes (%s)...",
             len(set(tickers)), config.HISTORIQUE_RISQUE)
    historiques_longs, dividendes_precharges, cours_recuperes_le = telecharger_historiques_et_dividendes(
        tickers, config.HISTORIQUE_RISQUE, cours_frais)
    erreurs = {t: historiques_longs[t] for t in dict.fromkeys(tickers_lignes) if isinstance(historiques_longs[t], Exception)}
    if erreurs:
        for exc in erreurs.values():
            log.error("%s", exc)
        raise SystemExit("ERREUR : " + message_cours_manquants(erreurs, sans_aucun_cours=all(
            isinstance(s, Exception) for s in historiques_longs.values())))

    historiques = {
        t: (s if isinstance(s, Exception) else rm.decouper_periode(s, config.HISTORIQUE_PERIODE))
        for t, s in historiques_longs.items()
    }

    benchmark, avertissement_bench = choisir_benchmark(historiques, candidats_bench)
    if benchmark is None:
        raise SystemExit(f"ERREUR : aucun indice de référence disponible ({', '.join(candidats_bench)}). Vérifiez votre "
                         "connexion internet, puis réessayez.")
    if benchmark != config.BENCHMARK_TICKER:
        log.warning("Benchmark %s indisponible ou périmé : repli sur %s", config.BENCHMARK_TICKER, benchmark)
    serie_bench = historiques[benchmark]
    rendements_bench = rm.rendements_quotidiens(serie_bench)

    resultats, rendements_dict = [], {}
    for ligne in positions.itertuples(index=False):
        cash = config.est_liquidites(ligne.ticker, ligne.type)
        res, rend = calculer_ligne(ligne, None if cash else historiques[ligne.ticker], rendements_bench)
        resultats.append(res)
        if rend is not None:
            rendements_dict[ligne.ticker] = rend

    avertissements = [avertissement_bench] if avertissement_bench else []
    perimes = cours_perimes(resultats)
    if perimes:
        avertissements.append("Cours périmés, valeur à vérifier : " + ", ".join(
            f"{r['nom']} ({r['ticker']}, dernier cours du {_date_fr(r['date_cours'])})" for r in perimes) + ".")

    valeur_totale = sum(r["valeur"] for r in resultats)
    if valeur_totale <= 0:
        raise SystemExit("ERREUR : valeur totale du portefeuille nulle.")
    # Performance des placements : liquidités exclues (leur prix d'achat de 1 la rapprocherait de zéro).
    # Numérateur et dénominateur couvrent exactement les mêmes lignes (prix d'achat valide)
    lignes_cout = [r for r in resultats
                   if r["ticker"] != "CASH" and r["prix_achat"] == r["prix_achat"] and r["prix_achat"] > 0
                   and r["quantite"] == r["quantite"] and r["quantite"] > 0]
    valeur_achat = sum(r["prix_achat"] * r["quantite"] for r in lignes_cout)
    valeur_evaluable = sum(r["valeur"] for r in lignes_cout)
    plus_value = valeur_evaluable - valeur_achat if valeur_achat > 0 else None  # rien à mesurer : « — », jamais 0
    perf_globale = plus_value / valeur_achat * 100 if plus_value is not None else None
    sans_prix = dict.fromkeys(f"{r['nom']} ({r['ticker']})" for r in resultats
                              if r["ticker"] != "CASH" and r["quantite"] > 0 and not r["prix_achat"] > 0)
    if sans_prix:
        avertissements.append(f"Prix d'achat absent, ligne exclue de la performance et de la plus-value : {', '.join(sans_prix)}.")

    try:
        dividendes_data = dv.calculer_dividendes(resultats, valeur_totale, dividendes_precharges=dividendes_precharges)
        log.info("Dividendes : revenu annuel estimé %.0f € (couverture %s %%)",
                 dividendes_data["revenu_annuel_eur"], dividendes_data["couverture_pct"])
    except Exception as e:  # noqa: BLE001 - ne doit jamais bloquer le rapport
        log.error("Calcul des dividendes impossible : %s", e)
        dividendes_data = {"erreur": str(e)}

    # Poids en fraction de la valeur totale (cash inclus au dénominateur) ; les lots d'un ticker s'additionnent.
    poids: dict[str, float] = {}
    for r in resultats:
        if r["ticker"] != "CASH":
            poids[r["ticker"]] = poids.get(r["ticker"], 0.0) + r["valeur"] / valeur_totale

    rendements_portefeuille, corr, desc_corr = calculer_rendements_portefeuille(rendements_dict, poids)
    if rendements_dict and len(rendements_portefeuille) < config.COUVERTURE_COMMUNE_MIN * len(rendements_bench):
        avertissements.append(
            f"Volatilité, VaR, Sharpe et courbe calculés sur {len(rendements_portefeuille)} jours au lieu de "
            f"{len(rendements_bench)} : historique trop court ou interrompu pour une part importante du portefeuille.")
    for message in avertissements:
        log.warning(message)
    var_portefeuille = rm.var_historique(rendements_portefeuille, 0.95)
    vol_portefeuille = rm.volatilite_annualisee(rendements_portefeuille)
    sharpe_portefeuille = rm.ratio_sharpe(rendements_portefeuille, taux_rf)

    cum = (1 + rendements_portefeuille).cumprod()
    # Sans la valeur de départ (1), une perte dès le premier jour serait ignorée
    baisse_max = rm.max_drawdown(pd.concat([pd.Series([1.0]), cum])) if len(cum) >= 10 else None
    valeurs_nav = (cum * (valeur_totale / cum.iloc[-1])).round(2).tolist() if (not cum.empty and cum.iloc[-1] != 0) else []
    courbe_nav = {"dates": [d.strftime("%Y-%m-%d") for d in cum.index], "valeurs": valeurs_nav}
    courbe_bench = exporter_benchmark(serie_bench, cum.index, benchmark) if not cum.empty else None
    if courbe_bench:
        courbe_nav["benchmark"] = courbe_bench

    corr = corr.round(2)  # mêmes valeurs dans le Markdown, le JSON et l'interface, donc mêmes paires signalées
    matrice_correlation = {"tickers": list(corr.columns), "valeurs": corr.values.tolist() if not corr.empty else []}
    alertes = al.calculer_alertes(resultats, valeur_totale, matrice_correlation, SEUILS, cibles.actives())  # JSON, Markdown et notification

    try:
        df_risque = construire_rendements_risque(historiques_longs, list(poids), rendements_dict)
        part_investie = sum(poids.values())
        # Placements seuls : les liquidités, sans volatilité, sont une poche à part dans la simulation
        serie_mc, couverture = mc.serie_portefeuille(
            df_risque, {t: p / part_investie for t, p in poids.items()} if part_investie > 0 else {}, config.MC_COUVERTURE_MIN)
        simulation_mc = mc.generer_monte_carlo(serie_mc, valeur_totale, config, couverture if part_investie > 0 else None,
                                               config.HISTORIQUE_RISQUE, part_investie)
        log.info("Monte Carlo : %d jours d'historique, couverture moyenne %.0f %%, %d trajectoires",
                 len(serie_mc), couverture, simulation_mc["parametres"]["n_simulations"])
    except Exception as e:  # noqa: BLE001 - une simulation impossible ne doit pas bloquer le rapport
        log.error("Simulation de Monte Carlo impossible : %s", e)
        simulation_mc = {"erreur": str(e)}
        serie_mc = pd.Series(dtype=float)

    try:
        section_macro = macro.mesurer(construire_rendements_risque(historiques_longs, list(poids), rendements_dict), serie_mc, sum(poids.values()))
    except Exception as e:  # noqa: BLE001 - le reste du rapport ne dépend pas de ces mesures
        log.exception("Mesures macro impossibles")
        section_macro = {"erreur": str(e)}

    try:
        rejeu = rejeu_2022.analyser(resultats)
    except Exception as e:  # noqa: BLE001 - le reste du rapport ne dépend pas de ce calcul
        log.exception("Rejeu de 2022 impossible")
        rejeu = {"erreur": str(e)}

    try:
        reelle = performance_reelle.analyser(benchmark, {r["ticker"]: r["nom"] for r in resultats})
    except Exception as e:  # noqa: BLE001 - le reste du rapport ne dépend pas du journal
        log.exception("Performance réelle impossible")
        reelle = {"erreur": f"Le calcul a échoué : {e}"}
    for message in (reelle or {}).get("messages", []):
        log.warning("Performance réelle : %s", message)

    maintenant = datetime.now()
    horodatage = f"{maintenant:%Y-%m-%d_%H%M%S}"  # un rapport par génération : rien n'est écrasé
    df_positions = pd.DataFrame(resultats)
    data_json = {
        "date": f"{maintenant:%Y-%m-%d}",
        "genere_le": f"{maintenant:%Y-%m-%dT%H:%M:%S}",
        "cours_recuperes_le": cours_recuperes_le,
        "avertissements": avertissements,
        "alertes": alertes,
        "dividendes": dividendes_data,
        "methodologie": {
            "periode_analyse": config.HISTORIQUE_PERIODE,
            "observations_analyse": int(len(rendements_portefeuille)),
            "historique_risque": config.HISTORIQUE_RISQUE,
            "benchmark": benchmark,
            "taux_sans_risque_pct": round(taux_rf * 100, 2),
            "sharpe": "(rendement quotidien moyen x 252 - taux sans risque) / volatilité annualisée",
            "var": "VaR historique à 95 % sur 1 jour (rendements quotidiens du portefeuille, poids actuels)",
            "correlation": desc_corr,
            "performance": "plus-value / prix d'achat des lignes investies, hors liquidités",
            "poids": "valeur de la ligne / valeur totale du portefeuille, cash inclus",
            "courbe_valeur": "reconstitution : poids actuels appliqués à l'historique (pas la valeur réelle passée)",
            "seuils_alerte": dict(SEUILS),
            "dividendes": dividendes_data.get("source"),
        },
        "metriques_globales": {
            "valeur_totale": round(valeur_totale, 2),
            "valeur_achat": round(valeur_achat, 2) if valeur_achat > 0 else None,
            "plus_value": round(plus_value, 2) if plus_value is not None else None,
            "performance_globale": round(perf_globale, 2) if perf_globale is not None else None,
            "var_95_portefeuille": round(var_portefeuille, 2) if var_portefeuille is not None else None,
            "volatilite_portefeuille": vol_portefeuille,
            "sharpe_portefeuille": sharpe_portefeuille,
            "max_drawdown_portefeuille": round(baisse_max, 2) if baisse_max is not None else None,
        },
        "positions": resultats,
        "exposition_secteur": df_positions.groupby("secteur")["valeur"].sum().round(2).to_dict(),
        "exposition_zone": df_positions.groupby("zone_geo")["valeur"].sum().round(2).to_dict(),
        "matrice_correlation": matrice_correlation,
        "courbe_nav": courbe_nav,
        "marches": marches.releve(),
        "cours": exporter_cours(historiques_longs, list(poids)),
        "macro": section_macro,
        "rejeu_2022": rejeu,
        "monte_carlo": (
            {k: v for k, v in simulation_mc.items() if k not in ("p10", "p50", "p90")}
            if isinstance(simulation_mc, dict) and simulation_mc.get("scenarios")
            else simulation_mc
        ),
    }
    if reelle is not None:  # sans transactions.csv, le rapport est le même qu'avant ce calcul
        data_json["performance_reelle"] = reelle
        data_json["methodologie"]["performance_reelle"] = "journal des transactions, liquidités comprises ; TWR et TRI, annualisés après un an"
    chemin_json = config.RAPPORTS_DIR / f"data_dashboard_{horodatage}.json"
    data_json = json_propre(data_json)
    ecrire_atomique(chemin_json, json.dumps(data_json, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
    log.info("Export JSON Dashboard écrit : %s", chemin_json.name)

    # Historiques (évolution + tendance VaR) mis à jour AVANT la rotation : aucun rapport n'est perdu,
    # même si le dashboard n'a pas été ouvert entre deux générations.
    historique: list[dict] = []
    try:
        historique = dl.charger_historique_rapports()
        dl.mettre_a_jour_historique_var(data_json["genere_le"], data_json["metriques_globales"]["var_95_portefeuille"])
        prevu_realise.mettre_a_jour_suivi()
    except Exception as exc:  # noqa: BLE001
        log.warning("Mise à jour des historiques impossible : %s", exc)
    # Avant la rotation aussi : la comparaison lit le rapport du mercredi précédent
    try:
        chemin_md = config.RAPPORTS_DIR / f"rapport_{horodatage}.md"
        ecrire_atomique(chemin_md, rapport_ia.rediger(data_json, historique))
        log.info("Rapport Markdown écrit : %s", chemin_md.name)
    except Exception as exc:  # noqa: BLE001 - le JSON, lu par l'application, est déjà écrit
        log.error("Rapport Markdown impossible : %s", exc)
    try:
        faire_tourner_rapports(config.RAPPORTS_DIR, config.NB_RAPPORTS_MAX, 
                               comparaison.fichiers_a_garder(data_json["genere_le"], historique))
    except OSError as exc:
        log.warning("Erreur lors de la rotation des rapports : %s", exc)

    notifier_macos(valeur_totale, perf_globale,
                   [f"{r['nom']} (cours du {_date_fr(r['date_cours'])})" for r in perimes]
                   + [a["message"] for a in alertes])
    log.info("=== Terminé avec succès ===")


def main():
    config.rendre_fichiers_prives()
    configurer_logging()
    with verrou_exclusif():
        generer(cours_frais="--cours-frais" in sys.argv[1:])  # option passée par « Actualiser le rapport »


if __name__ == "__main__":
    main()
