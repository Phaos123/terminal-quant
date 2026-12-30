# -*- coding: utf-8 -*-
"""
Alertes d'un rapport : perte, volatilité, surchauffe, redondance, part Core hors cible, liquidités trop hautes ou sous le minimum de
l'utilisateur, lignes hors de ses cibles.

Seule définition : le générateur appelle `calculer_alertes` une fois et utilise la même liste pour le JSON, le Markdown
et la notification ; l'interface lit celle du JSON. Un ancien rapport, sans liste, est évalué par la même fonction à
partir de ses propres chiffres. Les seuils sont dans config.SEUILS_ALERTE.

Les alertes de cible et de liquidités suivent cibles.json et non le rapport : elles sont recalculées à l'ouverture, pour qu'une
cible modifiée compte tout de suite.
"""
from __future__ import annotations

from dashboard import cibles as cb
from dashboard import config
from dashboard import data_loader as dl

GRAVITES = ("haute", "moyenne")
# type : (indicateur de la position, seuil, seuil de gravité haute), dans l'ordre d'affichage à gravité égale
_PAR_LIGNE = {
    "perte": ("performance_pct", "perte_pct", "perte_grave_pct"),
    "surchauffe": ("surchauffe", "surchauffe_pct", "surchauffe_grave_pct"),
    "volatilite": ("volatilite_pct", "volatilite_pct", "volatilite_grave_pct"),
}
_CIBLES = ("liquidites", "cible")
TYPES = ("perte", "core", "liquidites", "surchauffe", "volatilite", "redondance", "cible")


def _fr(valeur: float, decimales: int = 1) -> str:
    return f"{valeur:.{decimales}f}".replace(".", ",")


def _seuil(valeur: float) -> str:
    """Sans décimale inutile : « 15 », « 0,65 »."""
    return f"{valeur:g}".replace(".", ",")


def _message(type_alerte: str, nom: str, valeur: float, seuil: float) -> str:
    if type_alerte == "perte":
        return f"{nom} : {_fr(valeur)} % depuis l'achat (seuil : {_seuil(seuil)} %)"
    if type_alerte == "surchauffe":
        return f"{nom} : {_fr(valeur)} % au-dessus de sa MM50 (seuil : {_seuil(seuil)} %)"
    if type_alerte == "volatilite":
        return f"{nom} : volatilité de {_fr(valeur)} % par an (seuil : {_seuil(seuil)} %)"
    if type_alerte == "liquidites" and valeur > seuil:
        return f"Liquidités : {_fr(valeur)} % du portefeuille (seuil : {_seuil(seuil)} %)"
    if type_alerte == "liquidites":
        return f"Liquidités : {_fr(valeur, 2)} % du portefeuille, sous votre minimum de {_seuil(seuil)} %"
    if type_alerte == "cible":
        ecart = abs(valeur - seuil)
        return (f"{nom} : {_fr(valeur, 2)} % du portefeuille, {_fr(ecart, 2)} pt{'s' if ecart >= 2 else ''} "
                f"{'sous' if valeur < seuil else 'au-dessus de'} votre cible de {_seuil(seuil)} %")
    return f"{nom} : corrélation de {_fr(valeur, 2)} (seuil : {_seuil(seuil)})"


def _alerte(type_alerte: str, grave: bool, nom: str, valeur: float, seuil: float, message: str,
            ticker: str | None = None, ticker_lie: str | None = None) -> dict:
    return {"type": type_alerte, "gravite": GRAVITES[0] if grave else GRAVITES[1], "ticker": ticker,
            "ticker_lie": ticker_lie, "nom": nom, "valeur": valeur, "seuil": seuil, "message": message}


def lignes_detenues(positions: list[dict]) -> dict[str, dict]:
    """Lignes suivies, par ticker : lots agrégés, sans les liquidités ni les lignes de valeur nulle."""
    return {p["ticker"]: p for p in dl.agreger_positions(positions)
            if not config.est_liquidites(p["ticker"], p.get("type")) and (dl._num(p.get("valeur")) or 0.0) > 0}


def paires_correlees(correlations, lignes: dict[str, dict]) -> list[tuple[str, str, float]]:
    """Corrélations connues entre deux lignes détenues, arrondies à 2 décimales comme elles sont affichées."""
    matrice = correlations if isinstance(correlations, dict) else {}
    tickers, valeurs = matrice.get("tickers") or [], matrice.get("valeurs") or []
    if len(tickers) != len(valeurs):
        return []
    paires = []
    for i, rangee in enumerate(valeurs):
        if not isinstance(rangee, list) or len(rangee) != len(tickers):
            continue
        for j in range(i + 1, len(tickers)):
            v = dl._num(rangee[j])
            if v is not None and tickers[i] in lignes and tickers[j] in lignes:
                paires.append((tickers[i], tickers[j], round(v, 2)))
    return paires


def alerte_liquidites_hautes(positions: list[dict], valeur_totale, seuils: dict[str, float], cibles: dict | None) -> list[dict]:
    """Liquidités au-dessus du seuil, avec ou sans cibles. Une cible de liquidités plus haute que le seuil le remplace : l'atteindre
    n'est pas un excès."""
    pct, cible = dl.calculer_liquidites(positions, valeur_totale)["pct"], cibles["liquidites"]["cible_pct"] if cibles else 0.0
    seuil = max(seuils["liquidites_max_pct"], cible)
    if pct is None or pct <= seuil:
        return []
    return [_alerte("liquidites", pct > max(seuils["liquidites_max_grave_pct"], cible), "Liquidités", pct, seuil,
                    _message("liquidites", "", pct, seuil), "CASH")]


def alertes_cibles(positions: list[dict], valeur_totale, cibles: dict | None) -> list[dict]:
    """Lignes hors de leur tolérance (gravité moyenne) et liquidités sous leur minimum (gravité haute). Rien sans cibles valides,
    ni pour une ligne sans cible."""
    if not cibles:
        return []
    alertes = [_alerte("cible", False, l["nom"], round(l["poids_pct"], 2), l["cible_pct"],
                       _message("cible", l["nom"], round(l["poids_pct"], 2), l["cible_pct"]), l["ticker"])
               for l in cb.ecarts(positions, valeur_totale, cibles) if l["hors_tolerance"]]
    solde, total, minimum = dl.calculer_liquidites(positions, valeur_totale)["valeur"], dl._num(valeur_totale), cibles["liquidites"]["minimum_pct"]
    if solde is not None and total and round(solde / total * 100, 2) < minimum:
        pct = round(solde / total * 100, 2)
        alertes.append(_alerte("liquidites", True, "Liquidités", pct, minimum, _message("liquidites", "", pct, minimum), "CASH"))
    return alertes


def calculer_alertes(positions: list[dict], valeur_totale, correlations, seuils: dict[str, float] | None = None,
                     cibles: dict | None = None) -> list[dict]:
    """Seuils franchis (strictement), les plus graves d'abord. Un indicateur absent ne déclenche rien. `cibles` : celles de
    l'utilisateur, si elles sont valides (cibles.actives).

    Chaque alerte : type, gravite, ticker (None pour la part Core), ticker_lie (seconde ligne d'une redondance), nom,
    valeur, seuil et message."""
    s = {**config.SEUILS_ALERTE, **(seuils or {})}
    lignes = lignes_detenues(positions)
    alertes = []
    for ticker, p in lignes.items():
        nom = str(p.get("nom") or ticker)
        for type_alerte, (indicateur, cle, cle_grave) in _PAR_LIGNE.items():
            valeur, seuil = dl._num(p.get(indicateur)), s[cle]
            if valeur is None or not (valeur < seuil if type_alerte == "perte" else valeur > seuil):
                continue
            grave = valeur < s[cle_grave] if type_alerte == "perte" else valeur > s[cle_grave]
            alertes.append(_alerte(type_alerte, grave, nom, valeur, seuil, _message(type_alerte, nom, valeur, seuil), ticker))

    for a, b, valeur in paires_correlees(correlations, lignes):
        if valeur > s["correlation_forte"]:
            nom = f"{lignes[a].get('nom') or a} et {lignes[b].get('nom') or b}"
            alertes.append(_alerte("redondance", valeur > s["correlation_grave"], nom, valeur, s["correlation_forte"],
                                   _message("redondance", nom, valeur, s["correlation_forte"]), a, b))

    core = dl.calculer_core_satellite(positions, valeur_totale)
    ecart = core["ecart_points"]
    if config.CORE_TICKERS and ecart:
        borne = core["cible_min"] if ecart < 0 else core["cible_max"]
        alertes.append(_alerte(
            "core", abs(ecart) > s["core_ecart_grave_points"], "Part Core", core["pct_core"], borne,
            f"Part Core de {_fr(core['pct_core'])} % : {_fr(abs(ecart))} pt{'s' if abs(ecart) >= 2 else ''} "
            f"{'sous' if ecart < 0 else 'au-dessus de'} la cible ({_seuil(core['cible_min'])} à {_seuil(core['cible_max'])} %)"))
    alertes += alertes_cibles(positions, valeur_totale, cibles) + alerte_liquidites_hautes(positions, valeur_totale, s, cibles)
    return sorted(alertes, key=lambda a: (GRAVITES.index(a["gravite"]), TYPES.index(a["type"]),
                                          -abs(a["valeur"] - a["seuil"])))


def alertes_du_rapport(data: dict) -> list[dict] | None:
    """Alertes écrites dans le rapport ; pour un ancien rapport, calculées avec ses chiffres et ses seuils. Celles des cibles et des
    liquidités sont toujours recalculées avec les cibles actuelles.
    None sans aucune position : l'absence d'alerte ne voudrait rien dire."""
    positions = data.get("positions") or []
    if not positions:
        return None
    ecrites, total, cibles = data.get("alertes"), (data.get("metriques_globales") or {}).get("valeur_totale"), cb.actives()
    if isinstance(ecrites, list):
        gardees = [a for a in ecrites if isinstance(a, dict) and a.get("type") in TYPES and a["type"] not in _CIBLES
                   and a.get("gravite") in GRAVITES and isinstance(a.get("message"), str)]
        return sorted(gardees + alertes_cibles(positions, total, cibles) + alerte_liquidites_hautes(positions, total, dl.seuils_alerte(data), cibles),
                      key=lambda a: (GRAVITES.index(a["gravite"]), TYPES.index(a["type"])))
    return calculer_alertes(positions, total, data.get("matrice_correlation"), dl.seuils_alerte(data), cibles)


# --- Comparaison de deux rapports ------------------------------------------
def cle_alerte(alerte: dict) -> tuple[str, frozenset[str]]:
    """Identité d'une alerte d'un rapport à l'autre (l'ordre des deux lignes d'une paire peut changer)."""
    return alerte["type"], frozenset(t for t in (alerte.get("ticker"), alerte.get("ticker_lie")) if t)


def _mesuree(cle: tuple[str, frozenset[str]], data: dict) -> bool:
    """L'indicateur de cette alerte était-il connu dans ce rapport ? Vrai aussi si la ligne n'y était pas détenue : son
    alerte est alors bien apparue ou disparue avec elle."""
    type_alerte, tickers = cle
    if type_alerte in _CIBLES:
        return bool(dl._num(data["metriques_globales"].get("valeur_totale")))
    if type_alerte == "core":
        return dl.calculer_core_satellite(data["positions"], data["metriques_globales"].get("valeur_totale"))["pct_core"] is not None
    lignes = lignes_detenues(data["positions"])
    if not tickers <= set(lignes):
        return True
    if type_alerte == "redondance":
        return any({a, b} == tickers for a, b, _ in paires_correlees(data.get("matrice_correlation"), lignes))
    return all(dl._num(lignes[t].get(_PAR_LIGNE[type_alerte][0])) is not None for t in tickers)


def comparer_alertes(avant: dict, apres: dict) -> dict[str, list[dict]]:
    """Alertes nouvelles et résolues entre deux rapports. L'ancien est évalué avec les seuils du nouveau et les
    cibles actuelles : un seuil ou une cible modifiés ne créent pas de fausse nouveauté. Un indicateur inconnu dans l'un des deux ne permet pas de conclure : il est ignoré."""
    anciennes = {cle_alerte(a): a for a in calculer_alertes(
        avant["positions"], avant["metriques_globales"].get("valeur_totale"), avant.get("matrice_correlation"),
        dl.seuils_alerte(apres), cb.actives())}
    actuelles = {cle_alerte(a): a for a in alertes_du_rapport(apres) or []}
    return {"nouvelles": [a for c, a in actuelles.items() if c not in anciennes and _mesuree(c, avant)],
            "resolues": [a for c, a in anciennes.items() if c not in actuelles and _mesuree(c, apres)]}
