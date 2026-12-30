# -*- coding: utf-8 -*-
"""
risk_module.py — calculs financiers purs.

Ce module ne connaît rien du format du rapport Markdown : il prend des
tickers en entrée et retourne des nombres (ou None si indisponible).
Toute la mise en forme vit dans generateur_rapport.py.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from dashboard import config
from dashboard.io_utils import ecrire_atomique

log = logging.getLogger("risk_module")

JOURS_PAR_AN = 252


class DonneesIntrouvables(Exception):
    """Levée quand une ligne ne peut pas être valorisée (cours, devise ou taux de change)."""


class CoursIntrouvable(DonneesIntrouvables):
    """Aucun cours pour ce ticker, ni sur yfinance ni sur le fallback : ticker inconnu ou connexion en panne."""


# ---------------------------------------------------------------------------
# Récupération des prix et dividendes
# ---------------------------------------------------------------------------

_DUREES_JOURS = {"1mo": 31, "3mo": 92, "6mo": 183, "1y": 365, "2y": 730, "3y": 1095, "5y": 1826}


def _normaliser_index(serie: pd.Series) -> pd.Series:
    idx = serie.index.tz_localize(None) if serie.index.tz is not None else serie.index
    norm = pd.Series(serie.to_numpy(), index=idx.normalize())
    return norm[~norm.index.duplicated(keep="last")]


def telecharger_taux_fx(periode: str | None, debut: date | None = None) -> pd.Series | None:
    """Télécharge EURUSD=X une seule fois pour toute une génération (évite un appel par ligne USD).
    `debut` remplace `periode` pour un historique qui part d'une date précise."""
    import yfinance as yf
    try:
        fx = yf.Ticker("EURUSD=X").history(**({"start": debut} if debut else {"period": periode}), auto_adjust=True)
        if fx.empty or "Close" not in fx:
            return None
        return _normaliser_index(fx["Close"].dropna())
    except Exception as fx_err:
        log.warning("Téléchargement EURUSD=X (%s) échoué : %s", debut or periode, fx_err)
        return None


def _convertir_usd_eur(serie: pd.Series, fx_norm: pd.Series) -> pd.Series:
    fx_reindexed = fx_norm.reindex(serie.index, method="ffill").bfill()
    return serie / fx_reindexed


def decouper_periode(serie: pd.Series, periode: str) -> pd.Series:
    """Extrait la fenêtre demandée (ex. '1y') à partir d'un historique plus long (ex. '5y')."""
    if serie is None or serie.empty or periode == "max":
        return serie
    jours = _DUREES_JOURS.get(str(periode).lower())
    if not jours:
        return serie
    limite = serie.index[-1] - pd.Timedelta(days=jours)
    return serie[serie.index >= limite]


def jours_ouvres(serie: pd.Series) -> pd.Series:
    """Calendrier commun : jours ouvrés uniquement. Les cryptos cotent 7j/7 : sans ce filtre, leurs rendements du week-end
    disparaissaient à l'alignement avec les actions (volatilité sous-estimée) et l'annualisation en racine de 252 était
    fausse. Le rendement du lundi inclut le week-end."""
    return serie[serie.index.day_of_week < 5]


def _est_en_dollars(t, ticker: str) -> bool:
    """Devise de cotation : dollar (True) ou euro (False). Toute autre est refusée : DonneesIntrouvables."""
    brute = getattr(t, "fast_info", None) and getattr(t.fast_info, "currency", None)
    devise = str(brute or "EUR").upper()
    if devise == "USD" or ticker.endswith("-USD"):
        return True
    if devise != "EUR":
        raise DonneesIntrouvables(f"Devise non prise en charge pour '{ticker}' ({brute}) : seuls l'euro et le dollar le sont.")
    return False


def _exiger_taux(fx: pd.Series | None, ticker: str) -> pd.Series:
    if fx is None or fx.empty:
        raise DonneesIntrouvables(f"Taux EUR/USD indisponible : '{ticker}' ne peut pas être converti en euros.")
    return fx


def _charger_brut_yfinance(ticker: str, periode: str, fx_close: pd.Series | None = None,
                           semaine_complete: bool = False) -> tuple[pd.Series | None, pd.Series | None]:
    """Un seul appel yfinance pour récupérer clôtures ajustées ET dividendes, en EUR (conversion depuis l'USD).
    Jours ouvrés seulement, sauf si `semaine_complete` (dernier cours d'une crypto le week-end).
    Lève DonneesIntrouvables si la conversion est impossible : ces montants ne doivent jamais passer pour des euros."""
    import yfinance as yf  # import différé : les calculs purs restent testables sans yfinance
    try:
        t = yf.Ticker(ticker)
        data = t.history(period=periode, auto_adjust=True, actions=True)
        if data.empty or "Close" not in data:
            log.warning("yfinance: pas de données pour %s", ticker)
            return None, None
        close = _normaliser_index(data["Close"].dropna())
        div = _normaliser_index(data["Dividends"].dropna()) if "Dividends" in data else pd.Series(dtype=float)
        div = div[div > 0] if not div.empty else div

        # Conversion automatique en EUR si l'actif est coté en USD ; toute autre devise est refusée
        if _est_en_dollars(t, ticker):
            fx_norm = _exiger_taux(fx_close if fx_close is not None else telecharger_taux_fx(periode), ticker)
            close = _convertir_usd_eur(close, fx_norm)
            if not div.empty:
                div = _convertir_usd_eur(div, fx_norm)
            log.info("Conversion USD -> EUR effectuée pour %s", ticker)

        return (close if semaine_complete else jours_ouvres(close)), div
    except DonneesIntrouvables:
        raise
    except Exception as e:
        log.warning("yfinance a échoué pour %s : %s", ticker, e)
        return None, None


def historique_yfinance(ticker: str, periode: str, fx_close: pd.Series | None = None,
                        semaine_complete: bool = False) -> pd.Series | None:
    """Retourne la série des clôtures ajustées, convertie en EUR si nécessaire, normalisée en timezone naïve."""
    close, _ = _charger_brut_yfinance(ticker, periode, fx_close=fx_close, semaine_complete=semaine_complete)
    return close


def historique_et_dividendes(ticker: str, periode: str, fx_close: pd.Series | None = None) -> tuple[pd.Series, pd.Series]:
    """Récupère historique de prix et dividendes en un seul appel yfinance. Lève DonneesIntrouvables si insuffisant."""
    close, div = _charger_brut_yfinance(ticker, periode, fx_close=fx_close)
    if close is not None and len(close) > 5:
        return close, (div if div is not None else pd.Series(dtype=float))
    raise CoursIntrouvable(
        f"Impossible de récupérer un historique exploitable pour '{ticker}' "
        f"(yfinance a échoué ou renvoyé trop peu de points)."
    )


class CoursBruts(NamedTuple):
    """Cours en euros depuis une date, pour la performance réelle (performance_reelle.py)."""
    clotures: pd.Series         # non ajustées des dividendes, mais ajustées par Yahoo de toutes les divisions postérieures
    divisions: pd.Series        # nouvelles actions pour une ancienne, au jour où la division prend effet
    avec_dividendes: pd.Series  # clôtures ajustées aussi des dividendes : dividendes réinvestis


def cours_non_ajustes(ticker: str, debut: date) -> CoursBruts:
    """Cours sans ajustement des dividendes : ceux du journal, comptés à part, le seraient sinon deux fois.
    Lève DonneesIntrouvables si le titre n'a aucun cours ou ne peut pas être converti en euros."""
    import yfinance as yf
    try:
        t = yf.Ticker(ticker)
        data = t.history(start=debut, auto_adjust=False, actions=True)
        if data.empty or data["Close"].dropna().empty:
            raise CoursIntrouvable(f"Aucun cours pour '{ticker}'.")
        clotures, ajustees = (_normaliser_index(data[c].dropna()) for c in ("Close", "Adj Close"))
        divisions = _normaliser_index(data["Stock Splits"].dropna()) if "Stock Splits" in data else pd.Series(dtype=float)
        if _est_en_dollars(t, ticker):
            fx = _exiger_taux(telecharger_taux_fx(None, debut), ticker)
            clotures, ajustees = _convertir_usd_eur(clotures, fx), _convertir_usd_eur(ajustees, fx)
        return CoursBruts(jours_ouvres(clotures), divisions[divisions > 0], jours_ouvres(ajustees))
    except DonneesIntrouvables:
        raise
    except Exception as exc:
        log.warning("yfinance a échoué pour %s : %s", ticker, exc)
        raise CoursIntrouvable(f"Aucun cours pour '{ticker}'.") from exc


def cours_entre(ticker: str, debut: date, fin: date) -> pd.Series:
    """Clôtures ajustées des dividendes entre deux dates fixes comprises, en euros. Lève DonneesIntrouvables sans aucun cours."""
    import yfinance as yf
    try:
        t = yf.Ticker(ticker)
        data = t.history(start=debut, end=fin + timedelta(days=1), auto_adjust=True)  # `end` est exclu par Yahoo
        if data.empty or data["Close"].dropna().empty:
            raise CoursIntrouvable(f"Aucun cours pour '{ticker}' entre {debut} et {fin}.")
        serie = _normaliser_index(data["Close"].dropna())
        if _est_en_dollars(t, ticker):
            serie = _convertir_usd_eur(serie, _exiger_taux(telecharger_taux_fx(None, debut), ticker))
        return jours_ouvres(serie)
    except DonneesIntrouvables:
        raise
    except Exception as exc:
        log.warning("yfinance a échoué pour %s : %s", ticker, exc)
        raise CoursIntrouvable(f"Aucun cours pour '{ticker}'.") from exc


def _age_secondes(horodatage) -> float | None:
    try:
        return (datetime.now() - datetime.fromisoformat(horodatage)).total_seconds()
    except (TypeError, ValueError):
        return None


def charger_cache_marche(chemin: Path, periode: str, aujourdhui: str | None = None,
                         age_max_s: float | None = None) -> dict[str, tuple[pd.Series, pd.Series, str | None]]:
    """Charge les séries (prix, dividendes, heure de téléchargement) du jour pour la même période.
    Avec `age_max_s`, celles qui sont plus anciennes ou d'âge inconnu sont ignorées."""
    jour = aujourdhui or date.today().isoformat()
    try:
        brut = json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(brut, dict) or brut.get("date_jour") != jour or brut.get("periode") != periode:
        return {}
    series = {}
    for ticker, item in (brut.get("series") or {}).items():
        try:
            charge_le = item.get("charge_le")
            if age_max_s is not None:
                age = _age_secondes(charge_le)
                if age is None or not 0 <= age <= age_max_s:
                    continue
            idx = pd.to_datetime(item["dates"])
            close = pd.Series(item["close"], index=idx, dtype=float)
            d_idx = pd.to_datetime(item.get("div_dates") or [])
            div = pd.Series(item.get("div_vals") or [], index=d_idx, dtype=float)
            if len(close) > 5:
                series[ticker] = (close, div, charge_le)
        except Exception:  # noqa: BLE001 - entrée de cache corrompue ignorée
            continue
    return series


def sauvegarder_cache_marche(chemin: Path, periode: str, donnees: dict[str, tuple],
                             aujourdhui: str | None = None) -> None:
    """Enregistre en JSON compact les séries valides : (prix, dividendes) ou (prix, dividendes, heure de téléchargement)."""
    jour = aujourdhui or date.today().isoformat()
    maintenant = datetime.now().isoformat(timespec="seconds")
    payload: dict[str, Any] = {"date_jour": jour, "periode": periode, "series": {}}
    for ticker, (close, div, *heure) in donnees.items():
        if close is None or len(close) <= 5:
            continue
        d_ok = div if (div is not None and not div.empty) else pd.Series(dtype=float)
        payload["series"][ticker] = {
            "charge_le": heure[0] if heure else maintenant,
            "dates": [d.strftime("%Y-%m-%d") for d in close.index],
            "close": [round(float(v), 6) for v in close.to_numpy()],
            "div_dates": [d.strftime("%Y-%m-%d") for d in d_ok.index],
            "div_vals": [round(float(v), 6) for v in d_ok.to_numpy()],
        }
    try:
        ecrire_atomique(chemin, json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    except OSError as exc:
        log.warning("Cache marché non enregistré : %s", exc)


def historique_prix(ticker: str, periode: str, fx_close: pd.Series | None = None,
                    semaine_complete: bool = False) -> pd.Series:
    """
    Récupération de l'historique : uniquement yfinance.
    Si échoue, lève DonneesIntrouvables.
    """
    serie = historique_yfinance(ticker, periode, fx_close=fx_close, semaine_complete=semaine_complete)
    if serie is not None and len(serie) > 5:
        return serie

    raise CoursIntrouvable(
        f"Impossible de récupérer un historique exploitable pour '{ticker}' "
        f"(yfinance a échoué ou renvoyé trop peu de points)."
    )

# ---------------------------------------------------------------------------
# Métriques
# ---------------------------------------------------------------------------

def rendements_quotidiens(serie_prix: pd.Series) -> pd.Series:
    return serie_prix.pct_change().dropna()


def performance_pct(prix_achat: float | None, prix_actuel_: float) -> float | None:
    """Performance simple en % depuis le prix d'achat (None si prix d'achat absent ou nul :
    un NaN produirait un JSON invalide pour le dashboard)."""
    if prix_achat is None:
        return None
    try:
        achat, actuel = float(prix_achat), float(prix_actuel_)
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(achat) and np.isfinite(actuel)) or achat <= 0:
        return None
    return (actuel - achat) / achat * 100


def volatilite_annualisee(rendements: pd.Series) -> float | None:
    """Écart-type des rendements quotidiens, annualisé (racine de 252)."""
    if rendements is None or len(rendements) < 10:
        return None
    return float(rendements.std() * np.sqrt(JOURS_PAR_AN) * 100)  # en %


def ratio_sharpe(rendements: pd.Series, taux_sans_risque: float = 0.02) -> float | None:
    """Sharpe annualisé : (rendement quotidien moyen x 252 - taux sans risque) / volatilité annualisée."""
    vol = volatilite_annualisee(rendements)
    if not vol:
        return None
    rendement_annuel = float(rendements.mean() * JOURS_PAR_AN * 100)
    return round((rendement_annuel - taux_sans_risque * 100) / vol, 2)


def beta(rendements_actif: pd.Series, rendements_benchmark: pd.Series) -> float | None:
    """Bêta de l'actif par rapport au benchmark (régression simple)."""
    communs = pd.concat([rendements_actif, rendements_benchmark], axis=1, join="inner").dropna()
    if len(communs) < 10:
        return None
    x = communs.iloc[:, 1]
    y = communs.iloc[:, 0]
    variance_bench = x.var()
    if not variance_bench:
        return None
    covariance = x.cov(y)
    return float(covariance / variance_bench)


def correlation(rendements_actif: pd.Series, rendements_benchmark: pd.Series) -> float | None:
    communs = pd.concat([rendements_actif, rendements_benchmark], axis=1, join="inner").dropna()
    if len(communs) < 10:
        return None
    return float(communs.iloc[:, 0].corr(communs.iloc[:, 1]))


def var_historique(rendements: pd.Series, confiance: float = 0.95) -> float | None:
    """
    VaR historique à `confiance` (défaut 95%), exprimée en % de perte
    potentielle sur une journée. Valeur positive = perte.
    """
    if rendements is None or len(rendements) < 20:
        return None
    quantile = np.percentile(rendements, (1 - confiance) * 100)
    return float(-quantile * 100)  # en %, positif = perte


def max_drawdown(serie_prix: pd.Series) -> float | None:
    """Pire chute depuis le plus haut historique (sur la période)."""
    if serie_prix is None or len(serie_prix) < 10:
        return None
    roll_max = serie_prix.cummax()
    drawdowns = (serie_prix - roll_max) / roll_max
    return float(drawdowns.min() * 100)  # en %, sera négatif


def score_surchauffe(serie_prix: pd.Series) -> float | None:
    """Distance en % par rapport à la moyenne mobile 50 jours (MM50)."""
    if serie_prix is None or len(serie_prix) < config.FENETRE_MM:
        return None
    mm50 = serie_prix.rolling(window=config.FENETRE_MM).mean().iloc[-1]
    prix_actuel = serie_prix.iloc[-1]
    return float((prix_actuel - mm50) / mm50 * 100)  # > 0 = extension haussière
