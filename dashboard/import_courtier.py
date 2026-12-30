# -*- coding: utf-8 -*-
"""
Import de l'historique des opérations exporté par le courtier (CSV) vers le journal des transactions. Sans réseau.

Trois temps : `lire_export` traduit le fichier, `classer` compare chaque opération au journal pour l'aperçu, et
l'enregistrement passe par transactions.enregistrer, donc par les mêmes contrôles que la saisie. Rien n'est deviné : une
opération d'un type inconnu est montrée, jamais importée, et un code ISIN (ou un nom, sans code) n'a de ticker que celui donné par l'utilisateur
(correspondances_isin.json, fichier privé).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import unicodedata
from collections.abc import Collection
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from dashboard import config
from dashboard import transactions as tr
from dashboard.io_utils import ecrire_atomique, sauvegarder_copie

log = logging.getLogger("dashboard.import")

# Champ -> en-têtes reconnus (sans accent, casse ni ponctuation), du plus au moins sûr. Relevés sur les exports de BoursoBank,
# Fortuneo, Trade Republic et DEGIRO (Transactions, en anglais), complétés de noms courants pour un fichier préparé à la main
COLONNES: dict[str, tuple[str, ...]] = {
    "date": ("date operation", "date d operation", "date", "trade date"),
    "type": ("operation", "type d operation", "type operation", "sens", "type", "side"),
    "nom": ("libelle", "produit", "product", "nom", "name", "valeur"),
    "isin": ("code isin", "isin", "symbol", "symbole", "ticker"),
    "quantite": ("quantite", "qte", "quantity", "shares", "number", "nombre"),
    "cours": ("cours", "prix d exe", "prix d execution", "prix unitaire", "prix", "price"),
    "net": ("montant net", "total eur", "montant total eur", "montant total", "total"),
    "montant": ("montant", "amount"),
    "brut": ("montant brut", "value eur", "valeur eur"),
    "frais": ("frais", "courtage prelevement", "courtage", "frais de courtage", "commission", "fee", "fees",
              "transaction and or third party fees eur", "transaction and or external costs eur"),
    "impot": ("tax",),
    "devise": ("devise", "currency"),
    "ordre": ("order id", "id ordre"),
}
REQUIS = {"date": "la date", "type": "le type d'opération (achat, vente, dividende)", "quantite": "la quantité", "cours": "le prix unitaire"}
# Libellé exact du courtier (sans accent, en majuscules) -> type du journal. Le montant d'un achat est souvent négatif
OPERATIONS = {"ACHAT COMPTANT": "achat", "ACHAT": "achat", "BUY": "achat", "VENTE COMPTANT": "vente", "VENTE": "vente", "SELL": "vente",
              "COUPONS": "dividende", "COUPON": "dividende", "DIVIDENDE": "dividende", "DIVIDENDES": "dividende", "DIVIDEND": "dividende"}
FORMATS_DATE = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y")
LIGNES_AVANT_ENTETE = 15     # certains exports commencent par un titre ou un numéro de compte
TAILLE_MAX = 5_000_000
FRAIS_MAX_PCT = Decimal(2)   # au-delà, les frais déduits sont à vérifier (erreur de lecture probable)
ECART_FRAIS_MAX = Decimal("0.05")  # entre les frais déduits et ceux de l'export : arrondis du prix et du montant
JOURS_PROCHES = 5            # opération semblable saisie à la date de valeur plutôt qu'à la date d'opération
NOUVELLE, DOUBLON, A_VERIFIER, INCLUSE, SANS_TICKER, ERREUR = (
    "nouvelle", "doublon", "a_verifier", "incluse", "sans_ticker", "erreur")


class ExportIllisible(Exception):
    """Fichier qui n'est pas un historique d'opérations reconnu."""


# --- Lecture ----------------------------------------------------------------------
def _normaliser(texte: str) -> str:
    """« Prix d'éxé » -> « prix d exe »."""
    sans_accent = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sans_accent.lower()).split())


def _decimal(brut: str) -> Decimal | None:
    """« 12,5000 € », « 995.00 », « 1 234,50 », « 1.234,50 » ou « 1,234.50 » ; None si vide ou invalide."""
    texte = re.sub(r"[\s€]", "", brut).replace("−", "-")
    if "," in texte and texte.rfind(".") > texte.rfind(","):
        texte = texte.replace(",", "")
    elif "," in texte:
        texte = texte.replace(".", "").replace(",", ".")
    try:
        valeur = Decimal(texte)
    except InvalidOperation:
        return None
    return valeur if valeur.is_finite() else None


def _date(brut: str) -> str | None:
    """Date ISO ; l'heure éventuelle est ignorée. None si illisible."""
    jour = re.split(r"[T\s]", brut.strip(), maxsplit=1)[0]
    for format_ in FORMATS_DATE:
        try:
            return datetime.strptime(jour, format_).date().isoformat()
        except ValueError:
            continue
    return None


def _texte(valeur: Decimal) -> str:
    texte = format(valeur, "f")
    return texte.rstrip("0").rstrip(".") if "." in texte else texte


def _reperer(entetes: list[str]) -> dict[str, int]:
    """Position de chaque champ reconnu dans les en-têtes."""
    noms = [_normaliser(e) for e in entetes]
    return {champ: noms.index(trouve) for champ, connus in COLONNES.items()
            if (trouve := next((c for c in connus if c in noms), None)) is not None}


def _manquants(colonnes: dict[str, int]) -> list[str]:
    # Sans colonne de type, seul le signe de la quantité distingue achat et vente : admis pour DEGIRO, reconnu à son numéro d'ordre
    manquants = [nom for champ, nom in REQUIS.items() if champ not in colonnes and not (champ == "type" and "ordre" in colonnes)]
    if not {"isin", "nom"} & colonnes.keys():
        manquants.append("le code ISIN ou le nom de la valeur")
    if not {"net", "montant", "brut"} & colonnes.keys():
        manquants.append("le montant")
    return manquants


def _tableau(texte: str) -> tuple[dict[str, int], list[str], list[list[str]]]:
    """(colonnes, en-têtes, lignes) avec le séparateur et la ligne d'en-têtes où le plus de champs sont reconnus."""
    meilleur: tuple[dict[str, int], list[str], list[list[str]]] = ({}, [], [])
    for separateur in ";,\t":
        lignes = [[c.strip() for c in l] for l in csv.reader(io.StringIO(texte, newline=""), delimiter=separateur)]
        for i, entetes in enumerate(lignes[:LIGNES_AVANT_ENTETE]):
            colonnes = _reperer(entetes)
            if len(colonnes) > len(meilleur[0]):
                meilleur = colonnes, entetes, lignes[i + 1:]
    return meilleur


def lire_export(contenu: bytes) -> list[dict]:
    """Opérations de l'export, de la plus ancienne à la plus récente : libelle, isin (à défaut, le nom de la valeur), nom, `ligne`
    au format du journal (sans ticker) et `probleme` (None si tout est lu). Lève ExportIllisible si ce n'est pas un historique
    d'opérations."""
    if len(contenu) > TAILLE_MAX:
        raise ExportIllisible("Fichier trop volumineux pour un historique d'opérations.")
    if contenu.startswith(b"PK"):
        raise ExportIllisible("Ce fichier est une archive ZIP ou un classeur Excel. Ouvrez-le, puis choisissez ou enregistrez le CSV.")
    try:
        texte = contenu.decode("utf-8-sig")
    except UnicodeDecodeError:
        texte = contenu.decode("cp1252", errors="replace")
    try:
        colonnes, entetes, lignes = _tableau(texte)
    except csv.Error as exc:
        raise ExportIllisible("Ce fichier n'est pas un CSV lisible.") from exc
    if "buyingPrice" in texte.partition("\n")[0]:
        raise ExportIllisible("Ce fichier liste vos positions. Il faut l'export des opérations (achats, ventes, coupons…).")
    manquants = _manquants(colonnes)
    if manquants:
        raise ExportIllisible("Format non reconnu. Colonnes manquantes : " + ", ".join(manquants) + ". Vous pouvez renommer les colonnes "
                              "du fichier ainsi : Date, Type, Nom, ISIN, Quantité, Prix, Frais, Montant.")
    operations = []
    for cellules in lignes:
        if any(cellules):
            operations.append(_traduire(_extraire(cellules, colonnes, entetes), colonnes))
    if not operations:
        raise ExportIllisible("Ce fichier ne contient aucune opération.")
    dates = [o["ligne"]["date"] for o in operations]
    if dates[0] > dates[-1] or dates[0] == dates[-1]:  # export du plus récent au plus ancien : l'ordre du même jour aussi
        operations.reverse()
    return operations


def _extraire(cellules: list[str], colonnes: dict[str, int], entetes: list[str]) -> dict[str, str]:
    """Texte de chaque champ ; « devise_… » : code placé dans une colonne sans titre, juste après un prix ou un montant (DEGIRO)."""
    def cellule(i: int) -> str:
        return cellules[i] if i < len(cellules) else ""

    brut = {champ: cellule(i) for champ, i in colonnes.items()}
    for champ in ("cours", "net", "montant", "brut"):
        suivante = colonnes.get(champ, len(entetes)) + 1
        if suivante < len(entetes) and not entetes[suivante] and re.fullmatch(r"[A-Z]{3}", cellule(suivante)):
            brut[f"devise_{champ}"] = cellule(suivante)
    if "ordre" in colonnes:  # le numéro est parfois décalé d'une colonne
        brut["ordre"] = next((c for c in cellules[colonnes["ordre"]:] if c), "")
    return brut


def _traduire(brut: dict[str, str], colonnes: dict[str, int]) -> dict:
    quantite, cours = _decimal(brut["quantite"]), _decimal(brut["cours"])
    libelle = brut.get("type", "")
    if "type" not in colonnes and quantite:
        libelle = "Achat" if quantite > 0 else "Vente"
    type_ = OPERATIONS.get(_normaliser(libelle).upper(), "")
    nom = " ".join(brut.get("nom", "").split())
    champ_montant = next(c for c in ("net", "montant", "brut") if c in colonnes)
    ligne = {**dict.fromkeys(config.TRANSACTIONS_FIELDS, ""), "type": type_, "note": nom}
    # Sans colonne de code (Fortuneo), le nom sert de repère : son ticker est demandé une fois, comme pour un ISIN
    repere = brut["isin"] if "isin" in colonnes else nom
    operation = {"libelle": libelle, "isin": repere.upper(), "nom": nom, "ligne": ligne, "montant_brut": brut[champ_montant],
                 "probleme": None, "a_verifier": None}
    jour = _date(brut["date"])
    if jour is None:
        if re.fullmatch(r"(0?[1-9]|1[0-2])/(1[3-9]|2\d|3[01])/\d{4}", brut["date"].split(" ")[0]):  # les autres dates seraient lues à l'envers
            raise ExportIllisible("Les dates de ce fichier semblent être au format américain (mois/jour/année). Mettez-les au format jour/mois/année.")
        operation["probleme"] = f"Date « {brut['date']} » illisible."
        return operation
    ligne["date"] = jour
    if "type" not in colonnes and not brut["ordre"]:
        operation["probleme"] = "Mouvement sans numéro d'ordre (division, fusion, changement de code…) : à saisir à la main dans le journal."
        return operation
    if not type_:
        operation["probleme"] = f"Type « {libelle or 'vide'} » non reconnu : à saisir à la main dans le journal."
        return operation
    devise = (brut.get("devise") or brut.get(f"devise_{champ_montant}") or "EUR").upper()
    if devise != "EUR":
        operation["probleme"] = f"Montant en {devise} : à saisir à la main dans le journal, en euros."
        return operation
    montant = _decimal(brut[champ_montant])
    if montant is None or not montant or (montant < 0 and type_ != "achat"):
        operation["probleme"] = f"Montant « {brut[champ_montant]} » inattendu pour ce type d'opération."
        return operation
    montant = abs(montant)
    illisible = next((c for c in ("frais", "impot") if brut.get(c) and _decimal(brut[c]) is None), None)
    if illisible:
        operation["probleme"] = f"{'Frais' if illisible == 'frais' else 'Impôt'} « {brut[illisible]} » illisible."
        return operation
    frais_lus, impot = (abs(_decimal(brut.get(c, "")) or Decimal(0)) for c in ("frais", "impot"))
    if type_ == "dividende":
        net = montant if champ_montant == "net" else montant - impot
        if net <= 0:
            operation["probleme"] = "Dividende nul ou négatif une fois l'impôt déduit."
            return operation
        ligne["montant"] = _texte(net)
        return operation
    ligne["montant"] = _texte(montant)
    if not quantite or not cours or cours < 0:
        operation["probleme"] = "Quantité ou cours illisible."
        return operation
    quantite = abs(quantite)
    sens = 1 if type_ == "achat" else -1
    if brut.get("devise_cours", "EUR") != "EUR":  # prix coté en devise, montants en euros : prix en euros déduit
        avant_frais = abs(_decimal(brut.get("brut", "")) or Decimal(0))
        if not avant_frais:
            operation["probleme"] = f"Prix en {brut['devise_cours']} sans contre-valeur en euros : à saisir à la main dans le journal."
            return operation
        cours = (avant_frais / quantite).quantize(Decimal("0.000001"), ROUND_HALF_UP)
    valeur = quantite * cours
    if champ_montant != "net" and frais_lus + impot:
        # « Montant » seul : avec ou sans les frais, selon le courtier. Quantité × prix tranche
        avec = montant + sens * (frais_lus + impot)
        if champ_montant == "brut" or abs(montant - valeur) < abs(montant - valeur - sens * (frais_lus + impot)):
            montant = avec
    ligne.update(montant=_texte(montant), quantite=_texte(quantite), prix_unitaire=_texte(cours))
    # Le montant est net : les frais sont ce qui le sépare de quantité × cours
    frais = (sens * (montant - valeur)).quantize(tr.CENTIME, ROUND_HALF_UP)
    if frais > 0:
        ligne["frais"] = _texte(frais)
    if frais > valeur * FRAIS_MAX_PCT / 100:
        operation["a_verifier"] = f"Frais déduits élevés ({frais} €).".replace(".", ",", 1)
    elif impot:
        operation["a_verifier"] = "Impôt retenu par le courtier, compté dans les frais."
    elif champ_montant != "net" and frais_lus and abs(frais - frais_lus) > ECART_FRAIS_MAX:
        deduits, lus = (f"{f:.2f}".replace(".", ",") for f in (frais, frais_lus))
        operation["a_verifier"] = f"Frais déduits ({deduits} €), différents de ceux de l'export ({lus} €)."
    return operation


# --- Correspondance ISIN -> ticker -----------------------------------------------------
def lire_correspondances(chemin: Path | str | None = None) -> dict[str, str]:
    """{} si le fichier est absent ou abîmé : les tickers sont alors redemandés."""
    chemin = Path(chemin) if chemin else Path(config.CORRESPONDANCES_FILE)
    try:
        contenu = json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("%s ignoré (illisible) : %s", chemin.name, exc)
        return {}
    return {str(k): str(v) for k, v in contenu.items() if v} if isinstance(contenu, dict) else {}


def enregistrer_correspondances(nouvelles: dict, chemin: Path | str | None = None, dossier: Path | str | None = None) -> None:
    """Complète le fichier (copie préalable, écriture atomique). Lève OSError en cas d'échec."""
    chemin = Path(chemin) if chemin else Path(config.CORRESPONDANCES_FILE)
    connues = lire_correspondances(chemin)
    toutes = {**connues, **normaliser_tickers(nouvelles)}
    if toutes == connues:
        return
    sauvegarder_copie(chemin, Path(dossier) if dossier else Path(config.BACKUPS_DIR), config.NB_SAUVEGARDES_MAX)
    ecrire_atomique(chemin, json.dumps(dict(sorted(toutes.items())), indent=1, ensure_ascii=False))


def normaliser_tickers(tickers) -> dict[str, str]:
    if not isinstance(tickers, dict):
        return {}
    propres = {str(k).strip().upper(): str(v or "").strip().upper() for k, v in tickers.items()}
    return {k: v for k, v in propres.items() if k and v}


# --- Comparaison avec le journal ----------------------------------------------------------
def _cle(ligne: dict) -> tuple:
    quantite = Decimal(ligne["quantite"]) if ligne["type"] in ("achat", "vente") else None
    return ligne["date"], ligne["type"], ligne["ticker"], quantite, tr.flux(ligne)


def _semblables(a: dict, b: dict) -> bool:
    """Même titre et même type, à quelques jours près, avec la même quantité (ou le même jour)."""
    ecart = abs((date.fromisoformat(a["date"]) - date.fromisoformat(b["date"])).days)
    cle_a, cle_b = _cle(a), _cle(b)
    if cle_a[1:3] != cle_b[1:3] or ecart > JOURS_PROCHES:
        return False
    return not ecart or (cle_a[4] == cle_b[4] if cle_a[3] is None else cle_a[3] == cle_b[3])


def classer(operations: list[dict], journal: list[dict], tickers: dict[str, str], cryptos: Collection[str] = (),
            aujourdhui: date | None = None) -> list[dict]:
    """Une entrée par opération, dans le même ordre : `ligne` complétée du ticker, `statut` et `message`.
    `journal` : lignes valides. Chaque ligne du journal ne compte que pour un doublon : deux ordres identiques dans l'export
    et un seul dans le journal donnent un doublon et une opération nouvelle."""
    initiales = {l["ticker"]: l["date"] for l in journal if l["type"] == "position_initiale"}
    restantes = [l for l in journal if l["type"] in set(OPERATIONS.values())]
    resultat: list[dict[str, Any]] = []
    for o in operations:
        ligne = {**o["ligne"], "ticker": tickers.get(o["isin"], "")}
        r: dict[str, Any] = {"ligne": ligne, "statut": NOUVELLE, "message": ""}
        resultat.append(r)
        if o["probleme"]:
            r.update(statut=ERREUR, message=o["probleme"])
        elif not ligne["ticker"]:
            r.update(statut=SANS_TICKER, message="Ticker à renseigner." if o["isin"] else "Valeur sans code ISIN : à saisir à la main.")
        else:
            erreurs = tr.valider_ligne(ligne, cryptos, aujourdhui or date.today())
            if erreurs:
                r.update(statut=ERREUR, message=" ".join(e[0].upper() + e[1:] for e in erreurs))
    a_comparer = [(r, o) for r, o in zip(resultat, operations) if r["statut"] == NOUVELLE]
    # Doublons exacts d'abord : une ligne simplement semblable ne doit pas prendre leur place
    for r, _ in a_comparer:
        pareille = next((l for l in restantes if _cle(l) == _cle(r["ligne"])), None)
        if pareille is not None:
            restantes.remove(pareille)
            r.update(statut=DOUBLON, message="Déjà dans le journal.")
    for r, o in a_comparer:
        if r["statut"] != NOUVELLE:
            continue
        ligne = r["ligne"]
        proche = next((l for l in restantes if _semblables(l, ligne)), None)
        if ligne["type"] in tr.MOUVEMENTS_TITRES and ligne["date"] < initiales.get(ligne["ticker"], ""):
            r.update(statut=INCLUSE, message="Antérieure à la position initiale, qui la compte déjà.")
        elif proche is not None:
            restantes.remove(proche)
            r.update(statut=A_VERIFIER, message=f"Ressemble à une opération du journal : {tr.decrire(proche)}, avec un autre montant ou "
                                                "une autre date.")
        elif o["a_verifier"]:
            r.update(statut=A_VERIFIER, message=o["a_verifier"])
    return resultat
