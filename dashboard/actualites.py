# -*- coding: utf-8 -*-
"""
Dépêches d'actualité boursière par ticker : titre, source, date, lien et lignes concernées, sans interprétation.

Fournisseurs :
* 'marketaux' : dépêches par symboles (clé d'API).
* 'yfinance'  : dépêches de secours sans clé d'API.
"""
from __future__ import annotations

import json
import logging
import re
import ssl
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as DelaiDepasse  # distinct du TimeoutError natif avant 3.11
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from dashboard import config
from dashboard.io_utils import ecrire_atomique

log = logging.getLogger("dashboard.news")

TITRE_MAX = 220
# Seuls champs d'une dépêche : des faits repris de la source, jamais une interprétation (ni polarité, ni conséquence).
CHAMPS_DEPECHE = ("titre", "source", "date", "url", "tickers")


def _date_iso(valeur) -> str | None:
    try:
        if isinstance(valeur, (int, float)):
            return datetime.fromtimestamp(float(valeur), tz=timezone.utc).isoformat(timespec="seconds")
        if isinstance(valeur, str) and valeur:
            return datetime.fromisoformat(valeur.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        pass
    return None


def _url_valide(url) -> str | None:
    if not isinstance(url, str):
        return None
    p = urlparse(url.strip())
    return url.strip() if p.scheme in ("http", "https") and p.netloc else None


# --- Fournisseur yfinance (fallback) ---------------------------------------
def _fetch_yfinance(ticker: str, n: int) -> list:
    import yfinance as yf
    t = yf.Ticker(ticker)
    try:
        return t.get_news(count=n) or []
    except (AttributeError, TypeError):
        return (t.news or [])[:n]


def analyser_yfinance(brut: dict) -> dict | None:
    """Convertit un élément yfinance en dépêche."""
    if not isinstance(brut, dict):
        return None
    contenu = brut.get("content")
    c = contenu if isinstance(contenu, dict) else brut
    titre = re.sub(r"\s+", " ", str(c.get("title") or "")).strip()[:TITRE_MAX]
    url = None
    for cle in ("canonicalUrl", "clickThroughUrl"):
        v = c.get(cle)
        url = url or _url_valide(v.get("url") if isinstance(v, dict) else None)
    url = url or _url_valide(c.get("link")) or _url_valide(c.get("url"))
    prov = c.get("provider")
    source = (prov.get("displayName") if isinstance(prov, dict) else None) or c.get("publisher") or ""
    date_iso = _date_iso(c.get("pubDate")) or _date_iso(c.get("providerPublishTime"))
    if not titre or not url:
        return None

    return {
        "titre": titre,
        "source": str(source)[:60],
        "date": date_iso,
        "url": url,
        "tickers_lies": [t for t in (c.get("relatedTickers") or brut.get("relatedTickers") or []) if isinstance(t, str)],
    }


def _contexte_ssl() -> ssl.SSLContext:
    """Contexte SSL avec le bundle certifi si disponible (évite CERTIFICATE_VERIFY_FAILED sur Python.org macOS)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 - repli sur les certificats système
        return ssl.create_default_context()


# --- Fournisseur Marketaux ------------------------------------------------
def _fetch_marketaux_groupe(symbols: list[str], api_key: str, limit: int = 30) -> list[dict]:
    """Appel groupé Marketaux avec filtrage par symboles et langues fr,en."""
    if not symbols or not api_key:
        return []
    syms = ",".join(symbols)
    params = {
        "symbols": syms,
        "language": "fr,en",  # nom du paramètre Marketaux (« languages » était ignoré)
        "api_token": api_key,
        "limit": min(max(limit, 5), 50),
        "filter_entities": "true",
    }
    url = f"https://api.marketaux.com/v1/news/all?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (TerminalQuant/1.0)"})
    with urllib.request.urlopen(req, timeout=15, context=_contexte_ssl()) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("data", [])


def analyser_marketaux(item: dict, symboles_portefeuille: list[str]) -> dict | None:
    """Convertit un élément Marketaux en dépêche."""
    if not isinstance(item, dict):
        return None
    titre = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:TITRE_MAX]
    url = _url_valide(item.get("url"))
    if not titre or not url:
        return None

    date_iso = _date_iso(item.get("published_at"))
    source = str(item.get("source") or "")

    # Tickers associés
    entities = item.get("entities") or []
    tickers_lies = []
    symboles_set = {s.upper() for s in symboles_portefeuille}
    racines = [s.split(".")[0].upper() for s in symboles_portefeuille]
    base_symboles = {s.split(".")[0].upper(): s for s in symboles_portefeuille
                     if racines.count(s.split(".")[0].upper()) == 1}

    for ent in entities:
        sym = str(ent.get("symbol") or "").upper()
        matched = None
        if sym in symboles_set:
            matched = sym
        elif sym in base_symboles:
            matched = base_symboles[sym]

        if matched and matched not in tickers_lies:
            tickers_lies.append(matched)

    return {
        "titre": titre,
        "source": source[:60],
        "date": date_iso,
        "url": url,
        "tickers": tickers_lies,
    }


FOURNISSEURS = {
    # nom : (récupération par ticker, analyseur d'un élément). Marketaux est appelé à part (requête groupée).
    "yfinance": (_fetch_yfinance, analyser_yfinance),
}


# --- Cache quotidien de veille boursière ------------------------------------
def _charger_cache_fichier(cache_file: Path) -> dict | None:
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            # Un cache écrit par une ancienne version contient aussi pastille, thème, « pourquoi » et conséquence : écartés
            data["items"] = [{k: i.get(k) for k in CHAMPS_DEPECHE} for i in data["items"]
                             if isinstance(i, dict) and i.get("titre") and _url_valide(i.get("url"))]
            if data["items"]:
                return data
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log.warning("Lecture du cache actualités impossible : %s", exc)
    return None


def _sauvegarder_cache_fichier(cache_file: Path, payload: dict) -> None:
    try:
        ecrire_atomique(cache_file, json.dumps(payload, ensure_ascii=False, indent=2))
    except OSError as exc:
        log.warning("Sauvegarde du cache actualités impossible : %s", exc)


def _ajouter(items_map: dict, analyse: dict | None, ticker: str) -> None:
    """Regroupe les dépêches identiques (même URL) et cumule les tickers concernés."""
    if not analyse:
        return
    cle = analyse["url"] or analyse["titre"].lower()
    existant = items_map.setdefault(cle, {**analyse, "tickers": []})
    if ticker not in existant["tickers"]:
        existant["tickers"].append(ticker)


def _par_ticker(uniques: list[str], fetch, analyseur, par_ticker: int, delai_s: float,
                items_map: dict, erreurs: list[str]) -> None:
    """Récupération ticker par ticker en parallèle, avec un délai global réellement respecté."""
    def travail(t):
        return [analyseur(b) for b in fetch(t, par_ticker)]

    pool = ThreadPoolExecutor(max_workers=4)
    futurs = {pool.submit(travail, t): t for t in uniques}
    try:
        for f in as_completed(futurs, timeout=delai_s):
            t = futurs[f]
            try:
                for a in f.result():
                    _ajouter(items_map, a, t)
            except Exception as exc:  # noqa: BLE001 - un ticker en échec n'arrête pas les autres
                log.warning("Actualités %s : %s", t, exc)
                erreurs.append(f"{t} : {exc}")
    except DelaiDepasse:
        erreurs.append(f"Délai dépassé ({delai_s:.0f} s) : résultats partiels.")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # ne pas attendre les requêtes bloquées


def _mentionne(ticker: str, titre: str) -> bool:
    base = re.escape(ticker.split(".")[0])
    return re.search(rf"\b{base}\b", titre, re.IGNORECASE) is not None


def recuperer_actualites(tickers: list[str], fournisseur: str = "marketaux", par_ticker: int = 3,
                         maximum: int = 30, delai_s: float = 20.0, force_refresh: bool = False,
                         fetch=None, analyseur=None) -> dict:
    """Dépêches {items, erreurs, source, recupere_le, date_jour}.

    `fetch`/`analyseur` injectés (tests) : récupération ticker par ticker, sans cache fichier.
    Sinon : cache quotidien, Marketaux si une clé est configurée, repli yfinance si rien n'est obtenu.
    """
    uniques = list(dict.fromkeys(t for t in tickers if t and t.upper() != "CASH"))
    items_map: dict[str, dict] = {}
    erreurs: list[str] = []

    if fetch is not None:
        _par_ticker(uniques, fetch, analyseur or analyser_yfinance, par_ticker, delai_s, items_map, erreurs)
        liste = sorted(items_map.values(), key=lambda i: i.get("date") or "", reverse=True)[:maximum]
        for i in liste:
            i.pop("tickers_lies", None)
        return {"items": liste, "erreurs": erreurs, "source": "yfinance"}

    cache_path = config.NEWS_CACHE_FILE
    aujourdhui = datetime.now().strftime("%Y-%m-%d")
    if not force_refresh:
        en_cache = _charger_cache_fichier(cache_path)
        if (en_cache and en_cache.get("date_jour") == aujourdhui
                and en_cache.get("tickers_demandes") == sorted(uniques) and not en_cache.get("erreurs")):
            log.info("Actualités chargées depuis le cache du jour (%s)", aujourdhui)
            return en_cache

    source = "yfinance"
    api_key = config.MARKETAUX_API_KEY
    if fournisseur == "marketaux" and api_key:
        source = "marketaux"
        try:
            for b in _fetch_marketaux_groupe(uniques, api_key, limit=maximum):
                analysee = analyser_marketaux(b, uniques)
                if not analysee:
                    continue
                if not analysee["tickers"]:  # aucun symbole reconnu : recherche du ticker (mot entier) dans le titre
                    analysee["tickers"] = [u for u in uniques if _mentionne(u, analysee["titre"])]
                items_map[analysee["url"] or analysee["titre"].lower()] = analysee
        except Exception as exc:  # noqa: BLE001
            log.warning("Marketaux en échec : %s. Basculement sur yfinance.", exc)
            erreurs.append(f"Marketaux : {exc}")

    if not items_map:  # Marketaux absent, en échec OU sans résultat : repli yfinance
        source = "yfinance"
        fetch_yf, analyse_yf = FOURNISSEURS["yfinance"]
        _par_ticker(uniques, fetch_yf, analyse_yf, par_ticker, delai_s, items_map, erreurs)

    liste = sorted(items_map.values(), key=lambda i: i.get("date") or "", reverse=True)[:maximum]
    for i in liste:
        i.pop("tickers_lies", None)
    resultat = {"items": liste, "erreurs": erreurs, "source": source,
                "recupere_le": datetime.now().isoformat(timespec="seconds"), "date_jour": aujourdhui,
                "tickers_demandes": sorted(uniques)}
    if liste and not erreurs:  # un résultat partiel n'est pas figé pour la journée
        _sauvegarder_cache_fichier(cache_path, resultat)
    return resultat
