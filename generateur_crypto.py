# -*- coding: utf-8 -*-
"""
Rapport crypto — hors stratégie, généré UNIQUEMENT à la demande (bouton de la page Crypto).

Lit les lignes crypto de positions.csv (type « crypto » ou secteur « Crypto »), qui sont exclues du
rapport principal, et écrit rapports/crypto/data_crypto_AAAA-MM-JJ_HHMMSS.json (+ un .md).
Aucune interaction avec le portefeuille : pas de poids, pas de Monte Carlo, pas de benchmark.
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
import math  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from logging.handlers import RotatingFileHandler  # noqa: E402
from typing import Any  # noqa: E402

import pandas as pd  # noqa: E402

from dashboard import positions_csv as pcsv  # noqa: E402
from dashboard import risk_module as rm  # noqa: E402
from dashboard.io_utils import ecrire_atomique, json_propre  # noqa: E402

log = logging.getLogger("generateur_crypto")
PERIODE = "1y"
COLONNES_REQUISES = {"ticker", "nom", "quantite", "prix_achat"}
VERROU_CRYPTO = config.CACHE_DIR / "crypto.lock"


def configurer_logging() -> None:
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    fmt_log = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    handlers: list[logging.Handler] = [RotatingFileHandler(config.LOGS_DIR / "crypto.log", maxBytes=256_000, backupCount=1,
                                    encoding="utf-8"), logging.StreamHandler(sys.stdout)]
    for h in handlers:
        h.setFormatter(fmt_log)
    logging.basicConfig(level=logging.INFO, handlers=handlers)


@contextmanager
def verrou_exclusif():
    """Empêche deux générations crypto simultanées."""
    try:
        import fcntl
    except ImportError:
        yield
        return
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(VERROU_CRYPTO, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Une génération crypto est déjà en cours : réessayez dans un instant.") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def arrondi(v, n=2):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), n)


def fmt_md(v, decimales=2, suffixe=""):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "N/A"
    return f"{v:,.{decimales}f}".replace(",", " ").replace(".", ",") + suffixe


def _decimales_prix(v: float) -> int:
    """2 décimales, ou 4 chiffres significatifs sous 1 € (certaines cryptos valent des fractions de centime)."""
    return 2 if v >= 1 or v <= 0 else min(12, 3 - math.floor(math.log10(v)))


def arrondi_prix(v):
    return None if v is None or not math.isfinite(v) else round(float(v), 2 if v >= 1 else _decimales_prix(v) + 2)


def fmt_prix(v):
    return fmt_md(v, _decimales_prix(v) if v is not None and math.isfinite(v) else 2)


def charger_lignes_crypto() -> pd.DataFrame:
    """Lignes crypto uniquement. Arrête la génération si l'une d'elles est invalide."""
    try:
        lignes = pcsv.lire_positions(COLONNES_REQUISES, crypto=True)
    except pcsv.PositionsIllisibles as exc:
        raise SystemExit(f"ERREUR : {exc}") from exc
    df = pd.DataFrame(lignes, columns=None if lignes else sorted(COLONNES_REQUISES))
    df["quantite"] = pd.to_numeric(df["quantite"])
    df["prix_achat"] = pd.to_numeric(df["prix_achat"], errors="coerce")  # prix d'achat vide : NaN
    return df


def valeur_panier(valeurs: pd.DataFrame) -> pd.Series:
    """Valeur quotidienne du panier (une colonne par ligne, quantités actuelles), terminée par sa valeur réelle.
    Avant le premier cours d'une ligne récente, le panier suit les autres lignes : elle ne raccourcit pas toute la courbe.
    Les jours où moins de MC_COUVERTURE_MIN de la valeur actuelle est observable sont écartés."""
    cours = valeurs.sort_index().ffill()
    veille = cours.shift(1)
    dispo = cours.notna() & veille.notna()
    finales = cours.iloc[-1]
    garde = dispo.mul(finales).sum(axis=1) >= config.MC_COUVERTURE_MIN * finales.sum()
    rendements = (cours.where(dispo).sum(axis=1) / veille.where(dispo).sum(axis=1) - 1)[garde]
    if rendements.empty:
        return pd.Series(dtype=float)
    depart = pd.Series([1.0], index=[cours.index[len(cours) - len(rendements) - 1]])
    cumul = pd.concat([depart, (1 + rendements).cumprod()])
    return cumul * (finales.sum() / cumul.iloc[-1])


def generer() -> Path:
    log.info("=== Rapport crypto (à la demande) ===")
    lignes = charger_lignes_crypto()
    positions: list[dict[str, Any]] = []
    valeurs_series: dict[str, pd.Series] = {}
    fx_close = rm.telecharger_taux_fx(PERIODE) if any(str(t).endswith("-USD") for t in lignes["ticker"]) else None
    for l in lignes.itertuples(index=False):
        q = float(l.quantite) if pd.notna(l.quantite) else None
        pa = float(l.prix_achat) if pd.notna(l.prix_achat) else None
        base = {"ticker": l.ticker, "nom": l.nom, "quantite": q, "prix_achat": pa}  # exact : sert aux calculs
        try:
            complete = rm.historique_prix(l.ticker, PERIODE, fx_close=fx_close, semaine_complete=True)
        except Exception as exc:  # noqa: BLE001 - une ligne en échec ne bloque pas les autres
            log.warning("Historique indisponible pour %s : %s", l.ticker, exc)
            positions.append({**base, "prix_actuel": None, "valeur": None, "erreur": str(exc)})
            continue
        serie = rm.jours_ouvres(complete)  # risque et courbe : même calendrier que le rapport principal
        rend = rm.rendements_quotidiens(serie)
        prix = float(complete.iloc[-1])    # valorisation : dernier cours connu, week-end compris
        positions.append({
            **base,
            "prix_actuel": arrondi_prix(prix),
            "date_cours": f"{complete.index[-1]:%Y-%m-%d}",
            "valeur": arrondi(prix * q) if q else None,
            "performance_pct": arrondi(rm.performance_pct(pa, prix)),
            "volatilite_pct": arrondi(rm.volatilite_annualisee(rend), 1),
            "var95_pct": arrondi(rm.var_historique(rend), 2),
            "max_drawdown": arrondi(rm.max_drawdown(serie), 1),
            "perf_periode_pct": arrondi((prix / float(serie.iloc[0]) - 1) * 100, 1),
        })
        if q:
            s = serie * q
            valeurs_series[l.ticker] = valeurs_series[l.ticker].add(s, fill_value=0) if l.ticker in valeurs_series else s

    en_echec = list(dict.fromkeys(f"{p['nom']} ({p['ticker']})" for p in positions if p.get("erreur")))
    if positions and all(p.get("erreur") for p in positions):  # le rapport précédent reste affiché
        raise SystemExit("ERREUR : aucun cours crypto disponible (connexion ou source en panne ?). Rapport non généré.")
    avertissements = [f"Cours indisponible, absent de la valeur et des totaux : {', '.join(en_echec)}."] if en_echec else []

    valeur_totale = sum(p["valeur"] for p in positions if p.get("valeur") is not None)
    # Numérateur et dénominateur couvrent exactement les mêmes lignes (prix d'achat valide)
    evaluables = [p for p in positions
                  if p.get("valeur") is not None and p.get("quantite") and p.get("prix_achat") and p["prix_achat"] > 0]
    valeur_achat = sum(p["quantite"] * p["prix_achat"] for p in evaluables)
    valeur_evaluable = sum(p["valeur"] for p in evaluables)
    plus_value = (valeur_evaluable - valeur_achat) if valeur_achat > 0 else None
    perf_globale = (plus_value / valeur_achat * 100) if plus_value is not None else None
    for p in positions:
        p["poids_crypto_pct"] = arrondi(p["valeur"] / valeur_totale * 100, 1) \
            if p.get("valeur") is not None and valeur_totale > 0 else None

    panier = pd.DataFrame(valeurs_series)
    courbe = pd.Series(dtype=float) if panier.empty else valeur_panier(panier)
    if len(courbe) < config.COUVERTURE_COMMUNE_MIN * len(panier):
        avertissements.append(f"Courbe, volatilité, VaR et baisse maximale calculées sur {len(courbe)} jours au lieu de "
                              f"{len(panier)} : historique trop court pour une part importante des cryptos.")
    rend_panier = rm.rendements_quotidiens(courbe)
    dates_cours = [p["date_cours"] for p in positions if p.get("date_cours")]
    maintenant = datetime.now()
    data: dict[str, Any] = {
        "date": f"{maintenant:%Y-%m-%d}",
        "genere_le": f"{maintenant:%Y-%m-%dT%H:%M:%S}",
        "date_cours": min(dates_cours, default=None),  # la plus ancienne si les lignes diffèrent
        "avertissements": avertissements,
        "periode": PERIODE,
        "metriques": {
            "valeur_totale": arrondi(valeur_totale),
            "valeur_achat": arrondi(valeur_achat),
            "plus_value": arrondi(plus_value),
            "performance_pct": arrondi(perf_globale),
            "volatilite_pct": arrondi(rm.volatilite_annualisee(rend_panier), 1),
            "var95_pct": arrondi(rm.var_historique(rend_panier), 2),
            "max_drawdown": arrondi(rm.max_drawdown(courbe), 1),
        },
        "positions": positions,
        "courbe": {"dates": [d.strftime("%Y-%m-%d") for d in courbe.index],
                   "valeurs": [round(float(v), 2) for v in courbe.to_numpy()]},
    }

    dossier = config.CRYPTO_RAPPORTS_DIR
    dossier.mkdir(parents=True, exist_ok=True)
    horodatage = f"{maintenant:%Y-%m-%d_%H%M%S}"
    chemin = dossier / f"data_crypto_{horodatage}.json"
    ecrire_atomique(chemin, json.dumps(json_propre(data), indent=2, ensure_ascii=False, allow_nan=False))

    m = data["metriques"]
    md = [f"# Rapport Crypto — {data['date']} (hors stratégie)", "",
          f"- **Valeur** : {fmt_md(valeur_totale, 2, ' €')}",
          *[f"- **⚠️ Avertissement** : {a}" for a in avertissements],
          f"- **Dernier cours** : {data['date_cours'] or 'N/A'}",
          f"- **Performance depuis l'achat** : {fmt_md(m['performance_pct'], 2, ' %')}",
          f"- **Volatilité annualisée** : {fmt_md(m['volatilite_pct'], 1, ' %')}", "",
          "| Ticker | Nom | Qté | Prix achat | Prix actuel | Valeur (€) | Perf (%) |", "|---|---|---|---|---|---|---|"]
    md += [f"| {p['ticker']} | {p['nom']} | {fmt_md(p['quantite'], 6).rstrip('0').rstrip(',')} | "
           f"{fmt_prix(p['prix_achat'])} | {fmt_prix(p.get('prix_actuel'))} | "
           f"{fmt_md(p.get('valeur'))} | {fmt_md(p.get('performance_pct'), 2, ' %')} |" for p in positions]
    ecrire_atomique(dossier / f"rapport_crypto_{horodatage}.md", "\n".join(md) + "\n")

    for motif in ("data_crypto_*.json", "rapport_crypto_*.md"):
        for vieux in sorted(dossier.glob(motif))[:-config.NB_RAPPORTS_MAX]:
            vieux.unlink(missing_ok=True)
    log.info("Rapport crypto écrit : %s (%d lignes, %.2f €)", chemin.name, len(positions), valeur_totale)
    return chemin


def main():
    config.rendre_fichiers_prives()
    configurer_logging()
    with verrou_exclusif():
        generer()


if __name__ == "__main__":
    main()
