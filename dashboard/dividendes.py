# -*- coding: utf-8 -*-
"""
Dividendes réellement versés sur une année glissante, par ligne (source : yfinance).

* Aucun montant n'est inventé : statut « verse » (montant connu), « aucun » (aucun versement sur 12 mois,
  ex. ETF capitalisant) ou « indisponible » (téléchargement impossible : valeurs None, jamais 0).
* La date de détachement bouge d'une année à l'autre : un versement compte jusqu'à l'arrivée de son équivalent de l'année
  suivante, ou au plus TOLERANCE_JOURS après son anniversaire. Ni double compte, ni zéro autour de cette date.
* Hypothèse de lecture : le revenu annuel suppose que les versements se répètent à l'identique.
* Les lots d'un même ticker sont regroupés ; les montants sont dans la devise de cotation de la ligne.
"""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as DelaiDepasse
from datetime import date, timedelta
from statistics import median

log = logging.getLogger("generateur")

AN_JOURS = 365
TOLERANCE_JOURS = 45  # écart admis entre deux versements équivalents ; réduit si les versements sont rapprochés

SOURCE = "yfinance — versements des 12 derniers mois"


def _fetch_yfinance(ticker: str):
    import yfinance as yf
    return yf.Ticker(ticker).dividends


def _en_date(cle) -> date | None:
    try:
        return cle.date() if hasattr(cle, "date") else cle
    except Exception:  # noqa: BLE001
        return None


def versements_12m(serie, aujourdhui: date):
    """(somme par action, nombre de versements, date du dernier) sur un an ; serie = Series ou liste de (date, montant)."""
    if serie is None:
        raise ValueError("série de dividendes absente")
    paires = serie.items() if hasattr(serie, "items") else serie
    versements: list[tuple[date, float]] = []
    for cle, montant in paires:
        d = _en_date(cle)
        try:
            m = float(montant)
        except (TypeError, ValueError):
            continue
        if d is None or not math.isfinite(m) or m <= 0 or d > aujourdhui:
            continue
        versements.append((d, m))

    # Versements mensuels : une tolérance de 45 jours confondrait un mois avec le suivant
    jours = sorted({d for d, _ in versements if d > aujourdhui - timedelta(days=2 * AN_JOURS + TOLERANCE_JOURS)})
    ecarts = [(b - a).days for a, b in zip(jours, jours[1:])]
    tolerance = min(TOLERANCE_JOURS, int(median(ecarts) // 2)) if ecarts else TOLERANCE_JOURS

    def remplace(d: date) -> bool:
        return any(abs((x - d).days - AN_JOURS) <= tolerance for x in jours)

    debut = aujourdhui - timedelta(days=AN_JOURS + tolerance)
    retenus = [(d, m) for d, m in versements if d > debut and not remplace(d)]
    dernier = max((d for d, _ in retenus), default=None)
    return sum(m for _, m in retenus), len(retenus), (dernier.isoformat() if dernier else None)


def _regrouper(positions: list[dict]) -> list[dict]:
    groupes: dict[str, dict] = {}
    for p in positions:
        t = p.get("ticker")
        if not t or str(t).upper() == "CASH":
            continue
        g = groupes.setdefault(t, {"ticker": t, "nom": p.get("nom", t), "quantite": 0.0, "valeur": 0.0,
                                   "_cout": 0.0, "prix_actuel": p.get("prix_actuel")})
        q = float(p.get("quantite") or 0)
        g["quantite"] += q
        g["valeur"] += float(p.get("valeur") or 0)
        g["_cout"] += q * float(p.get("prix_achat") or 0)
    for g in groupes.values():
        g["prix_achat"] = g.pop("_cout") / g["quantite"] if g["quantite"] > 0 else None
    return list(groupes.values())


def _recuperer_series(tickers: list[str], fetch, precharges: dict | None, delai_s: float) -> dict:
    """Réutilise les dividendes déjà téléchargés ; sinon récupère en parallèle avec timeout global."""
    resultat = {}
    a_charger = []
    for t in tickers:
        if precharges is not None and t in precharges:
            resultat[t] = precharges[t]
        else:
            a_charger.append(t)
    if not a_charger:
        return resultat

    pool = ThreadPoolExecutor(max_workers=6)
    futurs = {pool.submit(fetch, t): t for t in a_charger}
    try:
        for f in as_completed(futurs, timeout=delai_s):
            t = futurs[f]
            try:
                resultat[t] = f.result()
            except Exception as exc:  # noqa: BLE001 - une ligne en échec ne bloque pas le rapport
                resultat[t] = exc
    except DelaiDepasse:
        log.warning("Dividendes : délai dépassé (%.0f s), lignes restantes marquées indisponibles.", delai_s)
        for t in futurs.values():
            resultat.setdefault(t, TimeoutError(f"délai dépassé ({delai_s:.0f} s)"))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return resultat


def calculer_dividendes(positions: list[dict], valeur_totale: float, fetch=None, aujourdhui: date | None = None,
                        dividendes_precharges: dict | None = None, delai_s: float = 30.0) -> dict:
    fetch = fetch or _fetch_yfinance
    aujourdhui = aujourdhui or date.today()
    groupes = _regrouper(positions)
    series = _recuperer_series([g["ticker"] for g in groupes], fetch, dividendes_precharges, delai_s)
    lignes = []
    for g in groupes:
        brute = series.get(g["ticker"])
        if isinstance(brute, Exception):
            log.warning("Dividendes indisponibles pour %s : %s", g["ticker"], brute)
            div = nb = dernier = None
            statut = "indisponible"
        else:
            try:
                div, nb, dernier = versements_12m(brute, aujourdhui)
                statut = "verse" if div > 0 else "aucun"
            except Exception as exc:  # noqa: BLE001 - une ligne en échec ne bloque pas le rapport
                log.warning("Dividendes indisponibles pour %s : %s", g["ticker"], exc)
                div = nb = dernier = None
                statut = "indisponible"
        actuel, achat = g["prix_actuel"], g["prix_achat"]
        ok = div is not None
        lignes.append({
            "ticker": g["ticker"], "nom": g["nom"], "statut": statut,
            "dividende_12m_par_action": round(div, 4) if div is not None else None,
            "prix_achat": round(achat, 4) if achat else None, "prix_actuel": actuel,
            "nb_versements_12m": nb, "dernier_versement": dernier,
            "rendement_courant_pct": round(div / actuel * 100, 2) if ok and actuel and actuel > 0 else None,
            "yoc_pct": round(div / achat * 100, 2) if ok and achat and achat > 0 else None,
            "revenu_annuel_eur": round(div * g["quantite"], 2) if ok else None,
            "valeur": round(g["valeur"], 2),
        })
    connues = [l for l in lignes if l["statut"] != "indisponible"]
    investi = sum(l["valeur"] for l in lignes)
    revenu = sum(l["revenu_annuel_eur"] for l in connues)
    return {
        "source": SOURCE,
        "date_calcul": aujourdhui.isoformat(),
        "lignes": lignes,
        "revenu_annuel_eur": round(revenu, 2),
        "rendement_portefeuille_pct": round(revenu / valeur_totale * 100, 2) if valeur_totale and valeur_totale > 0 else None,
        "couverture_pct": round(sum(l["valeur"] for l in connues) / investi * 100, 1) if investi > 0 else None,
    }
