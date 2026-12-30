# -*- coding: utf-8 -*-
"""
Journal des transactions (transactions.csv, à la racine) : validation, prix de revient, gains réalisés, liquidités et
rapprochement avec positions.csv. Hors crypto, en euros, sans réseau.

positions.csv reste la source des rapports : ce module le lit, il ne l'écrit jamais. Mêmes protections à l'enregistrement
que positions.csv (positions_csv.ecrire_lignes).

Calculs en fractions exactes, arrondis seulement en sortie. Un journal qui contient une erreur ne donne aucun chiffre :
un résultat partiel passerait pour juste.
"""
from __future__ import annotations

import math
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from dashboard import config
from dashboard import positions_csv as pcsv

CASH = "CASH"
# Type : (champs requis, champs facultatifs). La note est toujours permise ; tout autre champ rempli est une erreur
TYPES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "position_initiale": (("ticker", "quantite"), ("prix_unitaire",)),
    "achat": (("ticker", "quantite", "prix_unitaire"), ("frais", "montant")),
    "vente": (("ticker", "quantite", "prix_unitaire"), ("frais", "montant")),
    "dividende": (("ticker", "montant"), ()),
    "frais": (("montant",), ("ticker",)),
    "versement": (("montant",), ()),
    "retrait": (("montant",), ()),
    "division": (("ticker", "quantite"), ()),
}
LIBELLES = {"position_initiale": "position initiale"}
NOMS_CHAMPS = {"ticker": "ticker", "quantite": "quantité", "prix_unitaire": "prix unitaire", "frais": "frais", "montant": "montant"}
NOMBRES = ("quantite", "prix_unitaire", "frais", "montant")
MOUVEMENTS_TITRES = ("achat", "vente", "division")
# Même jour : l'état initial, puis la division (faite avant l'ouverture), puis l'ordre du fichier
RANGS = {"position_initiale": 0, "division": 1}
DATE_MIN = date(1970, 1, 1)
CENTIME = Decimal("0.01")
DECIMALES_QUANTITE = 6  # quantité après une division : celle que l'interface affiche, donc celle que l'on peut vendre
TOLERANCE_PRIX = 0.01   # rapprochement : arrondi du prix de revient saisi dans positions.csv
_CRYPTO_YAHOO = re.compile(r"-(EUR|USD)$")  # BTC-EUR


# --- Validation ligne par ligne -----------------------------------------------
def _nombre(brut: str) -> str | None:
    return pcsv.nombre_positif(re.sub(r"\s", "", brut))  # \s : aussi les espaces insécables collées depuis un site


def rapport_division(texte: str) -> Fraction | None:
    """Nouvelles actions pour une ancienne : « 5 », « 1/10 » ou « 11/10 ». None si invalide, ou sans effet (1)."""
    parties = [_nombre(p) for p in texte.split("/")]
    if len(parties) > 2 or any(p is None or not Fraction(p) for p in parties):
        return None
    rapport = Fraction(parties[0] or 0) / Fraction(parties[1] if len(parties) == 2 and parties[1] else 1)
    return None if rapport == 1 else rapport


def _date(texte: str, aujourdhui: date) -> tuple[str, str | None]:
    """(date normalisée, erreur)."""
    if not texte:
        return texte, "date manquante."
    try:
        jour = datetime.strptime(texte, "%Y-%m-%d").date()
    except ValueError:
        return texte, f"date « {texte} » invalide (format attendu : AAAA-MM-JJ)."
    if jour > aujourdhui:
        return jour.isoformat(), "date dans le futur."
    if jour < DATE_MIN:
        return jour.isoformat(), "date trop ancienne : vérifiez l'année."
    return jour.isoformat(), None


def flux(ligne: dict) -> Decimal:
    """Effet d'une ligne valide sur les liquidités, en euros, signé (hors position initiale : 0).
    Achat et vente : le montant saisi fait foi ; sinon il est calculé et arrondi au centime."""
    type_ = ligne["type"]
    if type_ in ("position_initiale", "division"):
        return Decimal(0)
    if ligne.get("montant"):
        montant = Decimal(ligne["montant"])
    else:
        brut, frais = Decimal(ligne["quantite"]) * Decimal(ligne["prix_unitaire"]), Decimal(ligne.get("frais") or 0)
        montant = (brut + frais if type_ == "achat" else brut - frais).quantize(CENTIME, ROUND_HALF_UP)
    return -montant if type_ in ("achat", "frais", "retrait") else montant


def _controler_montant(ligne: dict) -> str | None:
    """Achat ou vente : frais et montant cohérents avec quantité × prix, à l'arrondi du prix unitaire près."""
    quantite, prix, frais = (Decimal(ligne.get(c) or 0) for c in ("quantite", "prix_unitaire", "frais"))
    achat = ligne["type"] == "achat"
    attendu = quantite * prix + (frais if achat else -frais)
    if attendu < 0:
        return "frais supérieurs au produit de la vente."
    if not ligne.get("montant"):
        return None
    decimales = max(2, len(ligne["prix_unitaire"].partition(".")[2]))
    if abs(Decimal(ligne["montant"]) - attendu) > CENTIME + quantite * Decimal(5).scaleb(-decimales - 1):
        return (f"montant de {_fr(ligne['montant'])} € incohérent : quantité × prix {'+' if achat else '−'} frais donne "
                f"{_fr(attendu)} €.")
    return None


def _fr(nombre: Any) -> str:
    return f"{Decimal(nombre):,.2f}".replace(",", " ").replace(".", ",")


def valider_ligne(ligne: dict, cryptos: Collection[str], aujourdhui: date) -> list[str]:
    """Normalise la ligne sur place et retourne ses erreurs."""
    ligne["date"], erreur = _date(ligne.get("date", ""), aujourdhui)
    erreurs = [erreur] if erreur else []
    type_ = ligne["type"] = ligne.get("type", "").lower().replace(" ", "_")
    if type_ not in TYPES:
        return [*erreurs, f"type « {type_} » inconnu (types admis : {', '.join(TYPES)})." if type_ else "type manquant."]
    ligne["ticker"] = ticker = ligne.get("ticker", "").upper()
    ligne["note"] = " ".join(ligne.get("note", "").split())
    requis, facultatifs = TYPES[type_]
    nom_type = LIBELLES.get(type_, type_)

    for champ, nom in NOMS_CHAMPS.items():
        brut = ligne[champ] = ligne.get(champ, "")
        if not brut:
            if champ in requis:
                erreurs.append(f"{nom} manquant{'e' if champ == 'quantite' else ''}.")
        elif champ not in requis + facultatifs:
            erreurs.append(f"{nom} à laisser vide pour le type « {nom_type} ».")
        elif champ == "quantite" and type_ == "division":
            if rapport_division(brut) is None:
                erreurs.append("rapport de division invalide : nouvelles actions pour une ancienne, par exemple 5 ou 1/10.")
            else:
                ligne[champ] = "/".join(str(_nombre(p)) for p in brut.split("/"))
        elif champ in NOMBRES:
            nombre = _nombre(brut)
            # Zéro admis : solde initial, prix de vente (titre radié), frais, produit d'une telle vente
            zero_admis = (champ == "frais" or type_ == "vente" and champ in ("prix_unitaire", "montant")
                          or type_ == "position_initiale" and ticker == CASH and champ == "quantite")
            if nombre is None or not zero_admis and not Decimal(nombre):
                erreurs.append(f"{nom} « {brut} » invalide : nombre {'positif ou nul' if zero_admis else 'supérieur à 0'} attendu.")
            else:
                ligne[champ] = nombre

    if ticker in cryptos or _CRYPTO_YAHOO.search(ticker):
        erreurs.append("les cryptos sont exclues du journal.")
    if ticker == CASH and type_ in MOUVEMENTS_TITRES:
        erreurs.append("pour des liquidités, utilisez « versement » ou « retrait ».")
    if ticker == CASH and type_ == "position_initiale" and ligne["prix_unitaire"] not in ("", "1"):
        erreurs.append("pour des liquidités, saisissez le solde en quantité et laissez le prix unitaire vide.")
    if not erreurs and type_ in ("achat", "vente"):
        erreur = _controler_montant(ligne)
        erreurs += [erreur] if erreur else []
    return erreurs


def decrire(ligne: dict) -> str:
    """« vente GTT.PA du 03/02/2025 », pour situer une erreur."""
    type_, jour = ligne.get("type") or "opération", ligne.get("date") or ""
    jour = "/".join(reversed(jour.split("-"))) if re.fullmatch(r"\d{4}-\d\d-\d\d", jour) else jour
    return " ".join(x for x in (LIBELLES.get(type_, type_), ligne.get("ticker"), f"du {jour}" if jour else "") if x)


def _cle_tri(ligne: dict) -> tuple[str, int]:
    return ligne["date"], RANGS.get(ligne["type"], 2)


def verifier(rows: Any, cryptos: Collection[str] = (), aujourdhui: date | None = None) -> tuple[list[dict], dict | None, list[dict]]:
    """Contrôle tout le journal : (lignes normalisées, bilan, erreurs).

    Sans erreur, les lignes sont dans l'ordre de calcul et le bilan est celui de `calculer`. Sinon elles gardent leur ordre
    et le bilan vaut None. Erreur : {"ligne": indice dans `rows`, "operation", "message"}."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return [], None, [{"ligne": None, "operation": "journal", "message": "format de données invalide."}]
    lignes = [{str(k): ("" if v is None else str(v)).strip() for k, v in r.items()} for r in rows]
    jour = aujourdhui or date.today()
    erreurs = [{"ligne": i, "operation": decrire(l), "message": m}
               for i, l in enumerate(lignes) for m in valider_ligne(l, cryptos, jour)]
    if erreurs:
        return lignes, None, erreurs
    ordre = sorted(range(len(lignes)), key=lambda i: _cle_tri(lignes[i]))  # tri stable : ordre du fichier gardé
    triees = [lignes[i] for i in ordre]
    bilan, incoherences = _calculer(triees, None)
    if incoherences:
        return lignes, None, [{"ligne": ordre[i], "operation": decrire(triees[i]), "message": m} for i, m in incoherences]
    return triees, bilan, []


def texte_erreurs(erreurs: list[dict], avec_numero: bool = False, maximum: int = 4) -> str:
    """`avec_numero` : numéro de la ligne dans le fichier, sans compter les en-têtes."""
    textes = [(f"Ligne {e['ligne'] + 1}, " if avec_numero and e["ligne"] is not None else "")
              + f"{e['operation']} : {e['message']}" for e in erreurs[:maximum]]
    return " ".join(t[0].upper() + t[1:] for t in textes) + (" …" if len(erreurs) > maximum else "")


# --- Calculs --------------------------------------------------------------------
@dataclass
class Titre:
    """État d'un ticker. Coûts à None : prix de revient inconnu (position initiale sans prix)."""
    quantite: Fraction = Fraction(0)
    cout: Fraction | None = Fraction(0)
    cout_hors_frais: Fraction | None = Fraction(0)
    gain: Fraction = Fraction(0)
    ventes: int = 0
    ventes_sans_gain: int = 0
    dividendes: Fraction = Fraction(0)
    frais: Fraction = Fraction(0)

    def acheter(self, quantite: Fraction, cout: Fraction | None, hors_frais: Fraction | None) -> None:
        self.quantite += quantite
        self.cout = None if self.cout is None or cout is None else self.cout + cout
        self.cout_hors_frais = (None if self.cout_hors_frais is None or hors_frais is None
                                else self.cout_hors_frais + hors_frais)

    def vendre(self, quantite: Fraction, produit_net: Fraction) -> tuple[Fraction | None, Fraction | None]:
        """(prix de revient unitaire, gain) ; après une vente totale, le prix de revient repart de zéro."""
        revient = None if self.cout is None else self.cout / self.quantite
        gain = None if revient is None else produit_net - quantite * revient
        reste = (self.quantite - quantite) / self.quantite
        self.quantite -= quantite
        self.ventes += 1
        if gain is None:
            self.ventes_sans_gain += 1
        else:
            self.gain += gain
        if not self.quantite:
            self.cout = self.cout_hors_frais = Fraction(0)
        else:
            self.cout = None if self.cout is None else self.cout * reste
            self.cout_hors_frais = None if self.cout_hors_frais is None else self.cout_hors_frais * reste
        return revient, gain


def _arrondi(valeur: Fraction | None, decimales: int = 2) -> float | None:
    return None if valeur is None else float(round(valeur, decimales))


def _gain_connu(gain: Fraction, ventes: int, sans_gain: int) -> float | None:
    """None si aucune vente n'a de gain connu ; 0 sans aucune vente."""
    return None if ventes and sans_gain == ventes else _arrondi(gain)


@dataclass
class Comptes:
    """État exact du journal à une date, sans arrondi. `solde` None : liquidités inconnues."""
    titres: dict[str, Titre]
    solde: Fraction | None
    totaux: dict[str, Fraction]  # dividendes, frais isolés, versements, retraits
    ventes: list[dict]
    negatif: tuple[str, Fraction] | None  # première journée terminée avec un solde négatif


def _positions_initiales(lignes: list[dict]) -> dict[str, str]:
    """Date de la position initiale de chaque ticker qui en a une."""
    return {l["ticker"]: l["date"] for l in reversed(lignes) if l["type"] == "position_initiale"}


def _derouler(lignes: list[dict], jusqu_au: str | None) -> tuple[Comptes, list[tuple[int, str]]]:
    initiales = _positions_initiales(lignes)
    debut_cash = initiales.get(CASH)
    # Des titres repris en cours de route sans le solde du moment : les liquidités ne peuvent pas être connues
    cash_inconnu = debut_cash is None and any(t != CASH for t in initiales)
    titres: dict[str, Titre] = {}
    solde: Fraction | None = None
    totaux = dict.fromkeys(("dividendes", "frais", "versements", "retraits"), Fraction(0))
    ventes, erreurs, negatif = [], [], None
    dates = [l["date"] for l in lignes] + [""]

    for i, l in enumerate(lignes):
        if jusqu_au is not None and l["date"] > jusqu_au:
            break
        type_, ticker = l["type"], l["ticker"]
        montant = Fraction(flux(l))

        if ticker and ticker != CASH:
            t = titres.setdefault(ticker, Titre())
            quantite = Fraction(l["quantite"]) if type_ in ("position_initiale", "achat", "vente") else Fraction(0)
            if type_ in MOUVEMENTS_TITRES and l["date"] < initiales.get(ticker, ""):
                erreurs.append((i, "opération antérieure à la position initiale de ce titre, qui la compte déjà."))
                continue
            if type_ == "position_initiale":
                if l["date"] != initiales[ticker] or t.quantite:
                    erreurs.append((i, "une seule position initiale est possible par titre."))
                    continue
                cout = quantite * Fraction(l["prix_unitaire"]) if l["prix_unitaire"] else None
                t.acheter(quantite, cout, cout)
            elif type_ == "achat":
                t.acheter(quantite, -montant, -montant - Fraction(l["frais"] or 0))
            elif type_ == "vente":
                if quantite > t.quantite:
                    detenue = f"{_arrondi(t.quantite, DECIMALES_QUANTITE):.6f}".rstrip("0").rstrip(".").replace(".", ",")
                    erreurs.append((i, f"quantité vendue ({l['quantite'].replace('.', ',')}) supérieure à la quantité détenue ce "
                                       f"jour-là ({detenue}). S'il manque des achats plus anciens, ajoutez-les ou saisissez une "
                                       "position initiale."))
                    continue
                revient, gain = t.vendre(quantite, montant)
                ventes.append({"ligne": i, "date": l["date"], "ticker": ticker, "quantite": _arrondi(quantite, DECIMALES_QUANTITE),
                               "montant_net": _arrondi(montant), "prix_revient": _arrondi(revient, 6), "gain": _arrondi(gain)})
            elif type_ == "division":
                if not t.quantite:
                    erreurs.append((i, "aucun titre détenu à cette date."))
                    continue
                t.quantite = round(t.quantite * (rapport_division(l["quantite"]) or 1), DECIMALES_QUANTITE)
                if not t.quantite:
                    erreurs.append((i, "ce rapport ne laisse aucun titre."))
                    continue
            elif type_ == "dividende":
                t.dividendes += montant
            elif type_ == "frais":
                t.frais -= montant

        for type_total, cle in (("dividende", "dividendes"), ("frais", "frais"), ("versement", "versements"), ("retrait", "retraits")):
            if type_ == type_total:
                totaux[cle] += abs(montant)

        if type_ == "position_initiale" and ticker == CASH:
            if solde is not None:
                erreurs.append((i, "une seule position initiale est possible pour les liquidités."))
                continue
            solde = Fraction(l["quantite"])
        elif not cash_inconnu and (debut_cash is None or solde is not None):  # avant le solde initial : déjà compté dedans
            solde = (solde or Fraction(0)) + montant
        if negatif is None and solde is not None and solde < 0 and dates[i + 1] != l["date"]:  # en fin de journée seulement
            negatif = (l["date"], solde)
    return Comptes(titres, solde, totaux, ventes, negatif), erreurs


def comptes(lignes: list[dict], jusqu_au: str | None = None) -> Comptes:
    """État exact de lignes issues de `verifier`, à la fin de la journée `jusqu_au` (AAAA-MM-JJ) ou à ce jour."""
    return _derouler(lignes, jusqu_au)[0]


def _calculer(lignes: list[dict], jusqu_au: str | None) -> tuple[dict, list[tuple[int, str]]]:
    c, erreurs = _derouler(lignes, jusqu_au)
    titres, solde, ventes, negatif = c.titres, c.solde, c.ventes, c.negatif
    initiales = _positions_initiales(lignes)
    connus = {l["ticker"] for l in lignes if l["type"] in ("position_initiale", "achat")}
    avertissements = []
    if negatif:
        avertissements.append(f"Liquidités négatives le {'/'.join(reversed(negatif[0].split('-')))} (−{_fr(abs(_arrondi(negatif[1]) or 0))} €) : "
                              "il manque sans doute un versement ou une position initiale « CASH ».")
    if CASH not in initiales and initiales:
        avertissements.append("Solde de liquidités inconnu : ajoutez une position initiale « CASH ».")
    inconnus = sorted({l["ticker"] for l in lignes if l["ticker"]} - connus - {CASH})
    if inconnus:
        avertissements.append(f"Dividende ou frais sur un titre jamais acheté dans le journal : {', '.join(inconnus)}. Vérifiez le ticker.")

    positions: dict[str, dict] = {}
    for ticker in sorted(connus - {CASH}):
        t = titres.get(ticker, Titre())
        inconnu = jusqu_au is not None and jusqu_au < initiales.get(ticker, "")
        detenu = bool(t.quantite) and not inconnu
        positions[ticker] = {
            "quantite": None if inconnu else _arrondi(t.quantite, DECIMALES_QUANTITE),
            "prix_revient": _arrondi(t.cout / t.quantite, 6) if detenu and t.cout is not None else None,
            "prix_revient_hors_frais": _arrondi(t.cout_hors_frais / t.quantite, 6) if detenu and t.cout_hors_frais is not None else None,
            "cout": _arrondi(t.cout) if detenu else None,
            "gain_realise": _gain_connu(t.gain, t.ventes, t.ventes_sans_gain),
            "ventes_sans_gain": t.ventes_sans_gain,
            "dividendes": _arrondi(t.dividendes),
            "frais": _arrondi(t.frais),
        }
    sans_gain = sum(t.ventes_sans_gain for t in titres.values())
    return {
        "positions": positions, "solde": _arrondi(solde), "ventes": ventes,
        "gain_realise": _gain_connu(sum((t.gain for t in titres.values()), Fraction(0)), len(ventes), sans_gain),
        "ventes_sans_gain": sans_gain, **{k: _arrondi(v) for k, v in c.totaux.items()}, "avertissements": avertissements,
    }, erreurs


def calculer(lignes: list[dict], jusqu_au: date | None = None) -> dict:
    """Bilan de lignes issues de `verifier` (valides et triées), à la fin de la journée `jusqu_au` ou à ce jour.

    positions : par ticker, quantité (0 : vendu ou pas encore acheté), prix de revient, coût, gain réalisé, dividendes, frais.
    ventes : gain de chaque vente, `ligne` étant son indice dans `lignes`. solde : liquidités.
    None = inconnu : avant une position initiale, ou sans prix de revient."""
    return _calculer(lignes, jusqu_au.isoformat() if jusqu_au else None)[0]


# --- Fichier ----------------------------------------------------------------------
def cryptos_de(positions: list[dict]) -> set[str]:
    return {str(p.get("ticker") or "").strip().upper() for p in positions if config.est_crypto(p.get("type"), p.get("secteur"))}


def lire(chemin: Path | str | None = None) -> tuple[list[dict], str]:
    """Lignes brutes et version du fichier ([] s'il n'existe pas). Lève PositionsIllisibles s'il est inutilisable."""
    chemin = Path(chemin) if chemin else Path(config.TRANSACTIONS_CSV)
    texte = _lire_texte(chemin)
    return pcsv.analyser(texte, chemin.name), pcsv.version(texte)


def _lire_texte(chemin: Path) -> str:
    texte = pcsv.lire_texte(chemin)
    entetes = pcsv.entetes_de(texte)
    manquantes = [c for c in config.TRANSACTIONS_FIELDS if c not in entetes]
    if entetes and manquantes:
        raise pcsv.PositionsIllisibles(f"{chemin.name} : colonnes manquantes ({', '.join(manquantes)}). Le séparateur doit être une "
                                       "virgule ; un fichier réenregistré par Excel peut utiliser des points-virgules.")
    return texte


def enregistrer(rows: Any, cryptos: Collection[str] = (), version_attendue: str | None = None, chemin: Path | str | None = None,
                dossier_sauvegardes: Path | str | None = None) -> dict:
    """Contrôle tout le journal, puis l'écrit dans l'ordre de calcul (copie préalable, écriture atomique).
    Rien n'est écrit en cas d'erreur, ni si le fichier n'a plus la version attendue (`conflit`)."""
    chemin = Path(chemin) if chemin else Path(config.TRANSACTIONS_CSV)
    dossier = Path(dossier_sauvegardes) if dossier_sauvegardes else Path(config.BACKUPS_DIR)
    lignes, _, erreurs = verifier(rows, cryptos)
    if erreurs:
        return {"success": False, "error": texte_erreurs(erreurs), "erreurs": erreurs}
    try:
        actuel = _lire_texte(chemin)
        pcsv.analyser(actuel, chemin.name)
    except pcsv.PositionsIllisibles as exc:  # ne jamais écraser un fichier que l'on n'a pas su lire
        return {"success": False, "error": str(exc), "erreurs": []}
    if version_attendue is not None and pcsv.version(actuel) != version_attendue:
        return {"success": False, "conflit": True, "erreurs": [], "error": f"{chemin.name} a été modifié en dehors de l'application."}
    return {"erreurs": [], **pcsv.ecrire_lignes(chemin, dossier, config.TRANSACTIONS_FIELDS, lignes, actuel)}


# --- Lien avec positions.csv (lecture seule) ----------------------------------------
def _positions_agregees(positions: list[dict]) -> dict[str, dict[str, Fraction | None]]:
    """Quantité et prix d'achat moyen par ticker, hors crypto, liquidités réunies sous « CASH » ; prix None si un lot n'en a
    pas. `positions` : lignes validées par positions_csv.valider_lignes."""
    reunies: dict[str, dict[str, Fraction | None]] = {}
    for p in positions:
        if config.est_crypto(p.get("type"), p.get("secteur")):
            continue
        ticker = CASH if config.est_liquidites(p.get("ticker"), p.get("type")) else p["ticker"].strip().upper()
        quantite = Fraction(p["quantite"])
        prix = Fraction(p.get("prix_achat") or 0)
        r = reunies.setdefault(ticker, {"quantite": Fraction(0), "cout": Fraction(0)})
        r["quantite"] = (r["quantite"] or 0) + quantite
        r["cout"] = None if r["cout"] is None or quantite and not prix else r["cout"] + quantite * prix
    for r in reunies.values():
        r["prix"] = r["cout"] / r["quantite"] if r["quantite"] and r["cout"] is not None else None
    return reunies


def lignes_initiales(positions: list[dict], jour: str) -> list[dict]:
    """Positions initiales proposées à partir de positions.csv, pour commencer le journal ; rien n'est écrit."""
    lignes = []
    for ticker, r in _positions_agregees(positions).items():
        if r["quantite"] or ticker == CASH:
            lignes.append({**dict.fromkeys(config.TRANSACTIONS_FIELDS, ""), "date": jour, "type": "position_initiale", "ticker": ticker,
                           "quantite": _texte(r["quantite"]), "prix_unitaire": "" if ticker == CASH else _texte(r["prix"]),
                           "note": "Repris de positions.csv"})
    return lignes


def _texte(valeur: Fraction | None) -> str:
    if valeur is None:
        return ""
    texte = f"{Decimal(valeur.numerator) / Decimal(valeur.denominator):.8f}"
    return texte.rstrip("0").rstrip(".")


def rapprocher(bilan: dict, positions: list[dict]) -> list[dict]:
    """Une entrée par titre détenu d'un côté ou de l'autre, liquidités en dernier : valeurs du journal et de positions.csv,
    écarts (journal − positions.csv) et `ecarts`, liste parmi « quantite » et « prix ».

    `frais_expliquent` : le prix de positions.csv est celui du journal sans les frais d'achat. Liquidités : la quantité est
    le solde. Une valeur inconnue (None) n'est jamais comparée."""
    fichier = _positions_agregees(positions)
    resultat = []
    for ticker in sorted(set(bilan["positions"]) | set(fichier) | {CASH}, key=lambda t: (t == CASH, t)):
        journal, f = bilan["positions"].get(ticker, {}), fichier.get(ticker)
        q_journal = bilan["solde"] if ticker == CASH else journal.get("quantite", 0.0)
        q_fichier = 0.0 if f is None else _arrondi(f["quantite"], DECIMALES_QUANTITE)
        if not f and not q_journal:
            continue  # vendu en entier et absent de positions.csv
        prix, hors_frais = journal.get("prix_revient"), journal.get("prix_revient_hors_frais")
        p_fichier = None if f is None or ticker == CASH else _arrondi(f["prix"], 6)
        ecart_q = None if q_journal is None or q_fichier is None else round(q_journal - q_fichier, DECIMALES_QUANTITE)
        ecart_p = None if prix is None or p_fichier is None else round(prix - p_fichier, 6)
        ecarts = []
        if ecart_q is not None and abs(ecart_q) > (0.005 if ticker == CASH else 0):
            ecarts.append("quantite")
        prix_differe = ecart_p is not None and not _proches(prix, p_fichier)
        if prix_differe:
            ecarts.append("prix")
        resultat.append({"ticker": ticker, "liquidites": ticker == CASH, "quantite_journal": q_journal, "quantite_positions": q_fichier,
                         "ecart_quantite": ecart_q, "prix_journal": prix, "prix_positions": p_fichier, "ecart_prix": ecart_p,
                         "ecarts": ecarts, "frais_expliquent": prix_differe and _proches(hors_frais, p_fichier),
                         "absent_du_journal": ticker != CASH and ticker not in bilan["positions"], "absent_de_positions": f is None})
    return resultat


def _proches(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and (abs(a - b) <= TOLERANCE_PRIX or math.isclose(abs(a - b), TOLERANCE_PRIX))


def etat(rows: list[dict], positions: list[dict] | None) -> dict:
    """Ce que l'interface affiche : lignes, champs admis par type, erreurs, bilan, effet de chaque ligne sur les liquidités, et
    rapprochement (None si le journal est vide ou en erreur, ou si positions.csv est inutilisable : `positions` vaut None)."""
    lignes, bilan, erreurs = verifier(rows, cryptos_de(positions or []))
    return {"lignes": lignes, "bilan": bilan, "erreurs": erreurs, "flux": [float(flux(l)) for l in lignes] if bilan else None,
            "types": {t: {"requis": list(r), "facultatifs": list(f)} for t, (r, f) in TYPES.items()},
            "erreur": texte_erreurs(erreurs, avec_numero=True) if erreurs else None,
            "rapprochement": rapprocher(bilan, positions) if bilan and lignes and positions is not None else None}
