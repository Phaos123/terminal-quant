# -*- coding: utf-8 -*-
"""
Rééquilibrage : ordres (nombres entiers de titres) qui rapprochent le portefeuille des cibles de l'utilisateur (cibles.py).

Un calcul, rien d'autre : aucun ordre n'est passé et aucun fichier n'est écrit. Règles :
- une ligne dans sa tolérance n'est pas touchée ; une ligne hors tolérance est ramenée à sa cible, au titre le plus proche ;
- les ventes passent avant les achats ; le mode « apport » ne vend rien et ne dépense que le montant versé ;
- les achats ne font jamais passer les liquidités sous leur minimum. S'il manque de l'argent, il est réparti au prorata des montants
  à acheter, et les plus petits achats sont abandonnés s'ils deviennent inférieurs au montant minimal d'un ordre ;
- un cours périmé, absent ou sans date ne donne aucun ordre ;
- des cibles incomplètes ou une valeur inconnue arrêtent tout le calcul : rien n'est supposé.
L'effet sur le risque n'est pas calculé ici : il n'a qu'une définition, simCompute (page-simulateur.js), qui reçoit poids_apres_pct.
"""
from __future__ import annotations

import math
from datetime import date

from dashboard import cibles as cb
from dashboard import config
from dashboard import data_loader as dl

MODES = ("complet", "apport")
STATUTS = ("achat", "vente", "dans_tolerance", "trop_petit", "moins_d_un_titre", "sans_liquidites", "sans_vente",
           "cours_perime", "sans_cours", "sans_cible")
_EPS = 1e-6


def frais_ordre(montant: float, ordres: dict) -> float:
    """Frais fixes + pourcentage du montant, avec un minimum par ordre."""
    if montant <= 0:
        return 0.0
    return round(max(ordres["frais_fixe_eur"] + montant * ordres["frais_pct"] / 100, ordres["frais_minimum_eur"]), 2)


def _cout(titres: int, prix: float, ordres: dict) -> float:
    montant = round(titres * prix, 2)
    return montant + frais_ordre(montant, ordres)


def _remplir(voulus: dict[str, tuple[float, int]], budget: float, ordres: dict) -> dict[str, int]:
    """Titres achetables avec `budget`, frais compris, au prorata des montants voulus ; le reste va, titre par titre, à la ligne
    la moins servie en proportion. `voulus` : (prix, nombre de titres voulu) par ticker."""
    if sum(_cout(n, prix, ordres) for prix, n in voulus.values()) <= budget + _EPS:
        return {t: n for t, (_, n) in voulus.items()}
    montants = sum(n * prix for prix, n in voulus.values())
    # Frais au plus haut et un centime d'arrondi par ordre : cette première répartition tient forcément dans le budget
    disponible = budget - sum(frais_ordre(n * prix, ordres) + 0.01 for prix, n in voulus.values())
    part = max(disponible, 0.0) / montants
    titres = {t: min(n, int(n * part + _EPS)) for t, (_, n) in voulus.items()}
    while True:
        reste = budget - sum(_cout(titres[t], prix, ordres) for t, (prix, _) in voulus.items())
        possibles = [t for t, (prix, n) in voulus.items() if titres[t] < n
                     and _cout(titres[t] + 1, prix, ordres) - _cout(titres[t], prix, ordres) <= reste + _EPS]
        if not possibles:
            return titres
        titres[max(possibles, key=lambda t: 1 - titres[t] / voulus[t][1])] += 1


def repartir(voulus: dict[str, tuple[float, int]], budget: float, ordres: dict) -> dict[str, int]:
    """Comme `_remplir`, sans ordre inférieur au montant minimal : le plus petit besoin est abandonné, puis l'argent est réparti à
    nouveau. Les lignes abandonnées sont absentes du résultat."""
    restants = dict(voulus)
    while restants:
        titres = _remplir(restants, budget, ordres)
        petits = [t for t, n in titres.items() if n == 0 or round(n * restants[t][0], 2) < ordres["montant_minimum_eur"]]
        if not petits:
            return titres
        del restants[min(petits, key=lambda t: restants[t][0] * restants[t][1])]
    return {}


def _prix(position: dict) -> float | None:
    """Valeur / quantité, plus précis que le cours affiché au centime ; à défaut (quantité nulle), ce cours."""
    valeur, quantite, cours = (dl._num(position.get(c)) for c in ("valeur", "quantite", "prix_actuel"))
    if valeur and quantite and valeur > 0 and quantite > 0:
        return valeur / quantite
    return cours if cours is not None and cours > 0 else None


def _cours_utilisable(position: dict, aujourdhui: date) -> bool:
    try:
        return (aujourdhui - date.fromisoformat(str(position.get("date_cours"))[:10])).days <= config.COURS_PERIME_JOURS
    except ValueError:  # ancien rapport : date inconnue
        return False


def _erreurs(positions: list[dict], total: float | None, lignes: list[dict], mode: str, apport: float | None) -> list[str]:
    if mode not in MODES:
        return ["Mode de calcul inconnu."]
    if mode == "apport" and (apport is None or apport <= 0):
        return ["Indiquez un apport supérieur à 0 €."]
    if total is None or total <= 0:
        return ["Valeur totale du portefeuille inconnue : actualisez le rapport."]
    inconnues = [p["ticker"] for p in dl.agreger_positions(positions) if dl._num(p.get("valeur")) is None]
    if inconnues:
        return [f"Valeur inconnue pour {', '.join(inconnues)} : actualisez le rapport."]
    manquantes = [l["ticker"] for l in lignes if l["cible_pct"] is None and (l["valeur"] or 0) > 0]
    if manquantes:
        return [f"Cibles incomplètes : aucune pour {', '.join(manquantes)}. Ajoutez-les, avec 0 % pour une ligne à vendre."]
    return []


def calculer(positions: list[dict], valeur_totale, cibles: dict, mode: str = "complet", apport=None,
             aujourdhui: date | None = None) -> dict:
    """`calcule` = False : `erreurs` dit pourquoi, les lignes n'ont que leurs écarts. Sinon chaque ligne a un statut, `titres`
    (négatif pour une vente), `montant`, `frais`, `poids_apres_pct` et `partiel` (achat réduit faute d'argent).

    En mode apport, poids et écarts s'entendent apport compris : c'est lui qui dilue les lignes."""
    aujourdhui, ordres = aujourdhui or date.today(), cibles["ordres"]
    montant_apport = dl._num(apport) if mode == "apport" else 0.0
    montant_apport = None if montant_apport is None else round(montant_apport, 2)
    total = dl._num(valeur_totale)
    lignes = cb.ecarts(positions, total, cibles, montant_apport or 0.0)
    erreurs = _erreurs(positions, total, lignes, mode, montant_apport)
    for l in lignes:
        l.update(prix=_prix(l["position"]), date_cours=l["position"].get("date_cours"), statut=None, titres=0, montant=0.0, frais=0.0,
                 partiel=False, poids_apres_pct=None, core=l["ticker"] in config.CORE_TICKERS)
    if erreurs or total is None or montant_apport is None:
        for l in lignes:
            del l["position"]
        return {"calcule": False, "mode": mode, "erreurs": erreurs, "messages": [], "lignes": lignes, "liquidites": None, "totaux": None}

    base = total + montant_apport
    liquidites = sum(dl._num(p.get("valeur")) or 0.0 for p in positions if dl._est_cash(p))
    minimum = cb.au_centime_superieur(base * cibles["liquidites"]["minimum_pct"] / 100)
    achats: dict[str, tuple[float, int]] = {}
    for l in lignes:
        p, prix = l.pop("position"), l["prix"]
        if l["cible_pct"] is None:
            l["statut"] = "sans_cible"  # quantité nulle, sans cible : rien à faire
            continue
        if not l["hors_tolerance"]:
            l["statut"] = "dans_tolerance"
            continue
        if prix is None or not p:
            l["statut"] = "sans_cours"
            continue
        if not _cours_utilisable(p, aujourdhui):
            l["statut"] = "cours_perime"
            continue
        vente = l["ecart_points"] > 0
        if vente and mode == "apport":
            l["statut"] = "sans_vente"
            continue
        manque = abs(base * l["cible_pct"] / 100 - l["valeur"])
        titres = math.floor(manque / prix + 0.5 + 1e-9)
        if vente:
            titres = min(titres, math.floor((dl._num(p.get("quantite")) or 0.0) + 1e-9))  # jamais plus que la quantité détenue
        montant = round(titres * prix, 2)
        if titres == 0:
            l["statut"] = "moins_d_un_titre"
        elif montant < ordres["montant_minimum_eur"] or (vente and montant <= frais_ordre(montant, ordres)):
            l["statut"] = "trop_petit"
        elif vente:
            l.update(statut="vente", titres=-titres, montant=montant, frais=frais_ordre(montant, ordres))
        else:
            achats[l["ticker"]] = (prix, titres)

    ventes = [l for l in lignes if l["statut"] == "vente"]
    disponibles = liquidites + montant_apport + sum(l["montant"] - l["frais"] for l in ventes)
    budget = disponibles - minimum if mode == "complet" else min(montant_apport, disponibles - minimum)
    retenus = repartir(achats, round(budget, 2), ordres)
    for l in lignes:
        if l["ticker"] not in achats:
            continue
        titres = retenus.get(l["ticker"], 0)
        if not titres:
            l["statut"] = "sans_liquidites"
            continue
        montant = round(titres * l["prix"], 2)
        l.update(statut="achat", titres=titres, montant=montant, frais=frais_ordre(montant, ordres),
                 partiel=titres < achats[l["ticker"]][1])

    achetees = [l for l in lignes if l["statut"] == "achat"]
    frais = round(sum(l["frais"] for l in lignes), 2)
    apres = round(disponibles - sum(l["montant"] + l["frais"] for l in achetees), 2)
    valeur_apres = base - frais
    for l in lignes:
        l["poids_apres_pct"] = (l["valeur"] + math.copysign(l["montant"], l["titres"])) / valeur_apres * 100
    cible = cibles["liquidites"]["cible_pct"]
    return {
        "calcule": True, "mode": mode, "erreurs": [], "lignes": lignes,
        "messages": _messages(lignes, mode, montant_apport, liquidites + montant_apport, apres, minimum),
        "liquidites": {"valeur": round(liquidites + montant_apport, 2), "poids_pct": (liquidites + montant_apport) / base * 100,
                       "cible_pct": cible, "ecart_points": round((liquidites + montant_apport) / base * 100 - cible, 2),
                       "minimum_pct": cibles["liquidites"]["minimum_pct"], "minimum": minimum,
                       "valeur_apres": apres, "poids_apres_pct": apres / valeur_apres * 100},
        "totaux": {"apport": montant_apport, "achats": round(sum(l["montant"] for l in achetees), 2),
                   "ventes": round(sum(l["montant"] for l in ventes), 2), "frais": frais, "ordres": len(achetees) + len(ventes),
                   "valeur_apres": round(valeur_apres, 2)},
    }


def _messages(lignes: list[dict], mode: str, apport: float, liquidites: float, liquidites_apres: float, minimum: float) -> list[str]:
    def tickers(*statuts: str) -> str:
        return ", ".join(l["ticker"] for l in lignes if l["statut"] in statuts)

    messages = []
    if not any(l["hors_tolerance"] for l in lignes):
        messages.append("Portefeuille équilibré : toutes les lignes sont dans leur tolérance, aucun ordre.")
    if tickers("cours_perime"):
        messages.append(f"Cours de plus de {config.COURS_PERIME_JOURS} jours, ou sans date, pour {tickers('cours_perime')} : aucun "
                        "ordre calculé. Actualisez le rapport.")
    if tickers("sans_cours"):
        messages.append(f"Cours absent du rapport pour {tickers('sans_cours')} : nombre de titres inconnu. Ajoutez la ligne dans la page "
                        "Positions avec une quantité de 0, puis actualisez le rapport.")
    if any(l["partiel"] for l in lignes) or tickers("sans_liquidites"):
        messages.append(("L'apport ne suffit pas" if mode == "apport" else "Les liquidités ne suffisent pas")
                        + " pour atteindre toutes les cibles sans passer sous le minimum : achats réduits ou abandonnés.")
    if liquidites_apres < minimum - 0.005:
        messages.append("Les liquidités restent sous leur minimum : aucun achat n'est proposé, et une ligne dans sa tolérance n'est pas "
                        "vendue pour les reconstituer.")
    depense = liquidites - liquidites_apres
    if mode == "apport" and apport - depense >= 0.01:
        messages.append(f"{_euros(apport - depense)} de l'apport restent en liquidités.")
    return messages


def _euros(montant: float) -> str:
    return f"{montant:,.2f} €".replace(",", " ").replace(".", ",")
