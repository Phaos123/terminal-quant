# -*- coding: utf-8 -*-
"""
Chargement du rapport JSON le plus récent et calculs stricts des métriques.

Règle : si une donnée manque ou est invalide, la fonction renvoie None (l'interface
affiche « — »). Aucune valeur n'est inventée.

Convention de poids : tous les pourcentages de poids (Core, Top 3/5, poids max,
treemap) sont exprimés en % de la VALEUR TOTALE du portefeuille, cash inclus.
Plusieurs lignes d'un même ticker (lots) sont agrégées avant tout calcul.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime
from pathlib import Path

from dashboard import config
from dashboard.io_utils import ecrire_atomique
from dashboard.squarify_lite import squarify

log = logging.getLogger("dashboard.data")

_RE_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")
_RE_DATE_NOM = re.compile(r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})(?:[-_T]?(\d{2})[-_:]?(\d{2})(?:[-_:]?(\d{2}))?)?")
_RE_VAR_MD = re.compile(r"VaR\s*95\s*%\s*Portefeuille\s*Global[^\d\-+\n]*([-+]?\d+(?:[.,]\d+)?)\s*%")  # ligne écrite par rapport_ia
_RE_SUFFIXE_PLACE = re.compile(r"\.[A-Za-z]{1,4}$")


class RapportError(Exception):
    """Erreur de chargement du rapport. `code` : absent | illisible | invalide."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# --- Utilitaires -----------------------------------------------------------
def _num(valeur) -> float | None:
    """Nombre fini ou None (les booléens, chaînes, NaN et inf sont refusés)."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur) if math.isfinite(valeur) else None


def _arrondi(valeur: float | None, n: int) -> float | None:
    return None if valeur is None else round(valeur, n)


def _est_cash(p: dict) -> bool:
    return config.est_liquidites(p.get("ticker"), p.get("type"))


def ticker_court(ticker: str) -> str:
    """Retire le suffixe de place (.PA, .DE, .AS, .L, ...)."""
    return _RE_SUFFIXE_PLACE.sub("", ticker or "")


def _cle_tri_fichier(chemin: Path) -> tuple[str, float]:
    """Clé chronologique : date contenue dans le nom (fiable), sinon date de modification."""
    m = _RE_DATE_NOM.search(chemin.stem)
    cle = "".join(g or "" for g in m.groups()).ljust(14, "0") if m else ""
    try:
        mtime = chemin.stat().st_mtime
    except OSError:
        mtime = 0.0
    return cle, mtime


# --- Chargement ------------------------------------------------------------
def trouver_dernier_rapport_json(base_dir: str | Path | None = None) -> Path | None:
    racine = Path(base_dir) if base_dir else config.ROOT_DIR
    fichiers = list((racine / "rapports").glob("data_dashboard_*.json"))
    if not fichiers:
        return None
    return max(fichiers, key=_cle_tri_fichier)


_SECTIONS = {"exposition_secteur": "répartition par secteur", "exposition_zone": "répartition par zone",
             "matrice_correlation": "corrélations", "courbe_nav": "courbe de valeur", "monte_carlo": "scénarios Monte Carlo"}


def valider_donnees(data) -> tuple[list[str], list[str]]:
    """Retourne (erreurs bloquantes, avertissements) sur la structure du rapport."""
    erreurs: list[str] = []
    avertissements: list[str] = []
    if not isinstance(data, dict):
        return ["Le rapport n'est pas un objet JSON."], []
    if not isinstance(data.get("metriques_globales"), dict):
        erreurs.append("clé 'metriques_globales' absente ou invalide")
    positions = data.get("positions")
    if not isinstance(positions, list) or not all(isinstance(p, dict) for p in positions):
        erreurs.append("clé 'positions' absente ou invalide")
    if erreurs or not isinstance(positions, list):
        return [f"Rapport invalide : {', '.join(erreurs)}."], []

    # Anomalies relevées par le générateur (cours périmés, historique réduit) : affichées en premier
    signales = data.get("avertissements")
    if isinstance(signales, list):
        avertissements += [a for a in signales if isinstance(a, str) and a.strip()]
    if not (isinstance(data.get("date"), str) and _RE_DATE_ISO.match(data["date"])):
        avertissements.append("Date du rapport absente ou illisible.")
    vt = _num(data["metriques_globales"].get("valeur_totale"))
    if vt is None or vt <= 0:
        avertissements.append("Valeur totale du portefeuille absente ou nulle.")
    sans_ticker = [i for i, p in enumerate(positions, 1) if not (isinstance(p.get("ticker"), str) and p["ticker"].strip())]
    if sans_ticker:
        avertissements.append(f"{len(sans_ticker)} position(s) sans ticker ignorée(s).")
    sans_valeur = [p["ticker"] for p in positions if isinstance(p.get("ticker"), str) and _num(p.get("valeur")) is None]
    if sans_valeur:
        avertissements.append("Valeur manquante : " + ", ".join(sans_valeur[:5]) + ("…" if len(sans_valeur) > 5 else ""))
    if vt and vt > 0:
        somme = sum(_num(p.get("valeur")) or 0.0 for p in positions)
        if abs(somme - vt) / vt > 0.01:
            avertissements.append(f"La somme des positions ({somme:,.0f} €) diffère de la valeur totale ({vt:,.0f} €).".replace(",", " "))
    absentes = [nom for cle, nom in _SECTIONS.items() if not data.get(cle)]
    if absentes:
        avertissements.append(f"Absent de ce rapport : {', '.join(absentes)}. Actualisez-le pour compléter.")
    mat = data.get("matrice_correlation") or {}
    if isinstance(mat, dict) and mat.get("valeurs"):
        t, v = mat.get("tickers") or [], mat["valeurs"]
        if len(t) != len(v) or any(not isinstance(r, list) or len(r) != len(v) for r in v):
            avertissements.append("Corrélations inutilisables dans ce rapport. Actualisez-le pour les recalculer.")
    return [], avertissements


def charger_rapport(chemin_fichier: Path | str | None = None) -> tuple[dict, list[str], Path]:
    """Charge et valide un rapport. Retourne (données, avertissements, chemin)."""
    chemin = Path(chemin_fichier) if chemin_fichier else trouver_dernier_rapport_json()
    if chemin is None:
        raise RapportError("absent", "Aucun fichier data_dashboard_*.json trouvé dans rapports/.")
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            data = json.load(f)
    except OSError as exc:
        raise RapportError("illisible", f"Impossible de lire {chemin.name} : {exc}") from exc
    except ValueError as exc:
        raise RapportError("illisible", f"{chemin.name} n'est pas un JSON valide : {exc}") from exc
    erreurs, avertissements = valider_donnees(data)
    if erreurs:
        raise RapportError("invalide", erreurs[0])
    return data, avertissements, chemin


def charger_dernier_rapport(base_dir: str | Path | None = None) -> tuple[dict, list[str], Path]:
    """Rapport valide le plus récent. Si le dernier est inutilisable (tronqué, mal structuré), le précédent est
    chargé avec un avertissement ; sans aucun rapport valide, lève l'erreur du plus récent."""
    dossier = (Path(base_dir) if base_dir else config.ROOT_DIR) / "rapports"
    premiere_erreur = None
    for f in sorted(dossier.glob("data_dashboard_*.json"), key=_cle_tri_fichier, reverse=True):
        try:
            data, avertissements, chemin = charger_rapport(f)
        except RapportError as exc:
            log.error("Rapport inutilisable (%s) : %s", f.name, exc)
            premiere_erreur = premiere_erreur or (f.name, exc)
            continue
        if premiere_erreur:
            avertissements.insert(0, f"Le dernier rapport ({premiere_erreur[0]}) est inutilisable : "
                                     "le précédent est affiché. Actualisez le rapport.")
        return data, avertissements, chemin
    if premiere_erreur:
        raise premiere_erreur[1]
    raise RapportError("absent", "Aucun fichier data_dashboard_*.json trouvé dans rapports/.")


# --- Agrégation des lots ---------------------------------------------------
def agreger_positions(positions: list[dict]) -> list[dict]:
    """Fusionne les lignes d'un même ticker (somme valeur/quantité, prix d'achat
    pondéré par la quantité). Les lignes sans ticker sont ignorées."""
    groupes: dict[str, list[dict]] = {}
    for p in positions or []:
        t = p.get("ticker") if isinstance(p, dict) else None
        if isinstance(t, str) and t.strip():
            groupes.setdefault(t.strip(), []).append(p)

    resultat = []
    for ticker, lots in groupes.items():
        base = dict(lots[0])
        base["ticker"] = ticker
        if len(lots) > 1:
            valeurs = [_num(l.get("valeur")) for l in lots]
            base["valeur"] = sum(v for v in valeurs if v is not None) if any(v is not None for v in valeurs) else None
            qtes = [_num(l.get("quantite")) for l in lots]
            base["quantite"] = sum(q for q in qtes if q is not None) if any(q is not None for q in qtes) else None
            prix = [_num(l.get("prix_achat")) for l in lots]
            detenus = [(q, a) for q, a in zip(qtes, prix) if q != 0]  # un lot de quantité nulle ne pèse rien
            achats = [(q, a) for q, a in detenus if q is not None and q > 0 and a is not None and a > 0]
            if achats and len(achats) == len(detenus):
                base["prix_achat"] = sum(q * a for q, a in achats) / sum(q for q, _ in achats)
            else:
                base["prix_achat"] = None
            # Performance de l'ensemble : chaque lot compte pour son coût d'achat, sans ceux dont le prix est inconnu
            couts = [(q * a, perf) for q, a, perf in zip(qtes, prix, (_num(l.get("performance_pct")) for l in lots))
                     if q is not None and a is not None and q * a > 0 and perf is not None]
            base["performance_pct"] = round(sum(c * p for c, p in couts) / sum(c for c, _ in couts), 2) if couts else None
            for cle in ("prix_actuel", "beta"):
                base[cle] = next((v for v in (_num(l.get(cle)) for l in lots) if v is not None), None)
        base["lots"] = len(lots)
        resultat.append(base)
    return resultat


# --- Fichiers d'historique ---------------------------------------------------
def _lire_historique(chemin: Path) -> tuple[dict, bool]:
    """(contenu, réécriture permise). Un fichier inaccessible n'est jamais réécrit ; un fichier abîmé est d'abord mis de
    côté (« .abime-… ») : il contient peut-être des valeurs dont les rapports d'origine n'existent plus."""
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
        if not isinstance(brut, dict):
            raise ValueError("contenu inattendu")
        return brut, True
    except FileNotFoundError:
        return {}, True
    except OSError as exc:
        log.warning("%s inaccessible, laissé tel quel : %s", chemin.name, exc)
        return {}, False
    except ValueError as exc:
        copie = chemin.with_name(f"{chemin.name}.abime-{datetime.now():%Y%m%d_%H%M%S_%f}")
        try:
            chemin.rename(copie)
        except OSError as exc_copie:
            log.warning("%s illisible (%s) et impossible à mettre de côté : %s", chemin.name, exc, exc_copie)
            return {}, False
        log.warning("%s illisible (%s) : conservé sous %s, un nouveau fichier est créé.", chemin.name, exc, copie.name)
        return {}, True


# --- Tendance VaR ----------------------------------------------------------


def mettre_a_jour_historique_var(date_rapport: str | None, var: float | None,
                                 chemin: Path | None = None) -> dict[str, float]:
    """Mémorise la VaR du rapport courant (une valeur par génération, clé = horodatage) et renvoie l'historique."""
    chemin = chemin or config.VAR_HISTORY_FILE
    brut, reecriture = _lire_historique(chemin)
    historique = {d: v for d, v in ((k, _num(x)) for k, x in brut.items()) if v is not None and _RE_DATE_ISO.match(d)}
    if date_rapport and _RE_DATE_ISO.match(date_rapport) and var is not None:
        cle = date_rapport[:19]  # AAAA-MM-JJ ou AAAA-MM-JJTHH:MM:SS : plusieurs rapports le même jour restent distincts
        if historique.get(cle) != var:
            historique[cle] = var
            try:
                if reecriture:
                    ecrire_atomique(chemin, json.dumps(dict(sorted(historique.items())), indent=1))
            except OSError as exc:
                log.warning("Historique VaR non enregistré : %s", exc)
    return historique


def _vars_depuis_markdown(base_dir: Path) -> list[float]:
    """Amorçage : VaR lues dans les anciens rapports markdown, du plus ancien au plus récent."""
    fichiers = list((base_dir / "archives").glob("rapport_*.md")) + list((base_dir / "rapports").glob("rapport_*.md"))
    resultat = []
    for f in sorted(set(fichiers), key=_cle_tri_fichier):
        try:
            texte = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("Rapport markdown ignoré (%s) : %s", f.name, exc)
            continue
        valeurs = _RE_VAR_MD.findall(texte)
        if valeurs:  # la dernière : la stratégie et les notes, textes libres, viennent avant dans le rapport
            try:
                resultat.append(abs(float(valeurs[-1].replace(",", "."))))
            except ValueError:
                log.warning("VaR illisible dans %s", f.name)
    return resultat


def extraire_tendance_var(data: dict, base_dir: str | Path | None = None,
                          chemin_historique: Path | None = None,
                          ignorer: frozenset[str] = frozenset(), jusqu_au: str | None = None) -> tuple[float | None, float | None]:
    """(VaR actuelle, VaR précédente). L'actuelle vient du JSON du même rapport que le reste de l'affichage ; la précédente
    est celle du dernier rapport d'un autre jour, hors rapports exclus (`ignorer` : leurs horodatages) et, avec
    `jusqu_au`, pas plus récente que ce jour (vide : aucune). Sans aucun historique, elle vient des anciens rapports markdown."""
    mg = data.get("metriques_globales") or {}
    actuelle = _num(mg.get("var_95_portefeuille"))
    horodatage = data.get("genere_le") if isinstance(data.get("genere_le"), str) else None
    date_rapport = horodatage or (data.get("date") if isinstance(data.get("date"), str) else None)
    racine = Path(base_dir) if base_dir else config.ROOT_DIR

    historique = mettre_a_jour_historique_var(date_rapport, actuelle, chemin_historique)
    cle = date_rapport[:19] if date_rapport and _RE_DATE_ISO.match(date_rapport) else None
    anterieures = sorted((d, v) for d, v in historique.items() if cle is None or d < cle)
    if anterieures:
        comparables = [v for d, v in anterieures if d not in ignorer and (cle is None or d[:10] < cle[:10])
                       and (jusqu_au is None or d[:10] <= jusqu_au)]
        return actuelle, comparables[-1] if comparables else None
    vars_md = _vars_depuis_markdown(racine)
    return actuelle, (vars_md[-2] if len(vars_md) >= 2 else None)


# --- Calculs de portefeuille -----------------------------------------------
def _poids_actifs(positions: list[dict], valeur_totale) -> list[float]:
    """Poids (% de la valeur totale) des lignes non-cash, triés décroissant."""
    vt = _num(valeur_totale)
    if vt is None or vt <= 0:
        return []
    poids = [(_num(p.get("valeur")) or 0.0) / vt * 100.0
             for p in agreger_positions(positions) if not _est_cash(p)]
    return sorted(poids, reverse=True)


def calculer_part_investie(positions: list[dict], valeur_totale) -> float | None:
    """Fraction de la valeur totale hors liquidités (0 à 1)."""
    vt = _num(valeur_totale)
    if not positions or vt is None or vt <= 0:
        return None
    return sum(_num(p.get("valeur")) or 0.0 for p in positions if not _est_cash(p)) / vt


def calculer_liquidites(positions: list[dict], valeur_totale) -> dict[str, float | None]:
    """Montant des liquidités et leur part de la valeur totale, en %. None si non calculable ; 0 sans ligne de liquidités."""
    vt = _num(valeur_totale)
    soldes = [_num(p.get("valeur")) for p in positions if _est_cash(p)]
    connus = [v for v in soldes if v is not None]
    if not positions or vt is None or vt <= 0 or len(connus) < len(soldes):
        return {"valeur": None, "pct": None}
    return {"valeur": round(sum(connus), 2), "pct": round(sum(connus) / vt * 100.0, 1)}


def indice_exposition_egale(data: dict) -> dict | None:
    """Indice tenu avec la même part de liquidités que le portefeuille : rendement quotidien de l'indice x part investie,
    composé (base 100 au premier cours). C'est la règle de la courbe du portefeuille, dont les liquidités rapportent 0 :
    l'écart entre les deux vient donc du choix des lignes, pas du montant gardé en liquidités."""
    courbe = data.get("courbe_nav") or {}
    indice = courbe.get("benchmark") or {}
    cours = indice.get("valeurs")
    part = calculer_part_investie(data.get("positions") or [], (data.get("metriques_globales") or {}).get("valeur_totale"))
    if part is None or not isinstance(cours, list) or len(cours) != len(courbe.get("dates") or []):
        return None
    valeurs: list[float | None] = []
    niveau, precedent = 100.0, None
    for v in map(_num, cours):
        if v is None or v <= 0:  # jour sans cours : la variation est comptée au cours suivant
            valeurs.append(None)
            continue
        if precedent is not None:
            niveau *= 1 + part * (v / precedent - 1)
        precedent = v
        valeurs.append(round(niveau, 4))
    if sum(v is not None for v in valeurs) < 2:
        return None
    return {"nom": indice.get("nom"), "part_investie_pct": round(part * 100, 1), "valeurs": valeurs}


def ecart_indice(data: dict) -> dict | None:
    """Sur le dernier mois de la courbe : portefeuille (poids actuels) et indice à exposition égale, en %, et leur écart en
    points. None si la courbe ne remonte pas à un mois."""
    courbe, indice = data.get("courbe_nav") or {}, indice_exposition_egale(data)
    dates, valeurs = courbe.get("dates") or [], [_num(v) for v in courbe.get("valeurs") or []]
    if indice is None or len(valeurs) != len(dates):
        return None
    points = [(d, p, i) for d, p, i in zip(dates, valeurs, indice["valeurs"]) if p is not None and p > 0 and i is not None]
    if not points:
        return None
    fin = datetime.fromisoformat(points[-1][0])
    mois, annee = (fin.month - 1, fin.year) if fin.month > 1 else (12, fin.year - 1)
    limite = f"{annee}-{mois:02d}-{fin.day:02d}"  # comparaison de textes : le 31 d'un mois de 30 jours convient
    depart = next((x for x in reversed(points) if x[0] <= limite), None)
    if depart is None:
        return None
    portefeuille, reference = ((points[-1][k] / depart[k] - 1) * 100 for k in (1, 2))
    return {"depuis": depart[0], "portefeuille_pct": round(portefeuille, 2), "indice_pct": round(reference, 2),
            "ecart_points": round(portefeuille - reference, 2)}


def seuils_alerte(data: dict) -> dict[str, float]:
    """Seuils du rapport affiché ; ceux qu'un ancien rapport ne contient pas viennent de la configuration."""
    du_rapport = (data.get("methodologie") or {}).get("seuils_alerte") or {}
    lus = {cle: _num(du_rapport.get(cle)) for cle in config.SEUILS_ALERTE}
    return {**config.SEUILS_ALERTE, **{cle: v for cle, v in lus.items() if v is not None}}


def calculer_core_satellite(positions: list[dict], valeur_totale) -> dict:
    """Part Core réelle (% valeur totale). pct_core = None si non calculable, ou sans ligne Core définie (core_tickers vide).
    ecart_points : distance à la borne de la cible la plus proche, en points de pourcentage (0 dans la cible).
    non_detenus : tickers du Core absents du portefeuille."""
    resultat: dict = {"valeur_core": None, "pct_core": None, "ecart_points": None, "non_detenus": [],
                "cible_min": config.CORE_CIBLE_MIN, "cible_max": config.CORE_CIBLE_MAX}
    vt = _num(valeur_totale)
    if not config.CORE_TICKERS or not positions or vt is None or vt <= 0:
        return resultat
    valeurs = {p["ticker"]: _num(p.get("valeur")) or 0.0
               for p in agreger_positions(positions) if p["ticker"] in config.CORE_TICKERS}
    valeur_core = sum(valeurs.values())
    pct = round(valeur_core / vt * 100.0, 1)
    borne = min(max(pct, config.CORE_CIBLE_MIN), config.CORE_CIBLE_MAX)
    resultat.update(valeur_core=valeur_core, pct_core=pct, ecart_points=round(pct - borne, 1),
                    non_detenus=sorted(t for t in config.CORE_TICKERS if valeurs.get(t, 0.0) <= 0))
    return resultat


def classer_surchauffe(positions: list[dict]) -> list[dict]:
    """Écart à la MM50 de toutes les lignes détenues (lots agrégés, hors liquidités), de la plus à la moins tendue ;
    les lignes sans MM50 (moins de 50 jours de cours) en dernier."""
    lignes = [{"ticker": p["ticker"], "nom": p.get("nom") or "", "surchauffe": _num(p.get("surchauffe"))}
              for p in agreger_positions(positions) if not _est_cash(p) and (_num(p.get("valeur")) or 0.0) > 0]
    return sorted(lignes, key=lambda l: (l["surchauffe"] is None, -(l["surchauffe"] or 0.0)))


def calculer_top_concentrations(positions: list[dict], valeur_totale) -> tuple[float | None, float | None]:
    """Poids cumulé Top 3 / Top 5 (% valeur totale, cash exclu du classement)."""
    poids = _poids_actifs(positions, valeur_totale)
    if not poids:
        return None, None
    return round(sum(poids[:3]), 1), round(sum(poids[:5]), 1)


def calculer_poids_max(positions: list[dict], valeur_totale) -> float | None:
    poids = _poids_actifs(positions, valeur_totale)
    return round(poids[0], 1) if poids else None


def calculer_beta_pondere(positions: list[dict]) -> tuple[float | None, float | None]:
    """Bêta pondéré des lignes investies, renormalisé sur celles qui ont un bêta.
    Retourne (bêta non arrondi, couverture en % de la valeur investie)."""
    investies = [p for p in agreger_positions(positions) if not _est_cash(p)]
    total = sum(max(_num(p.get("valeur")) or 0.0, 0.0) for p in investies)
    avec_beta = [(p["valeur"], _num(p.get("beta"))) for p in investies
                 if _num(p.get("beta")) is not None and (_num(p.get("valeur")) or 0.0) > 0]
    poids_beta = sum(v for v, _ in avec_beta)
    if total <= 0 or poids_beta <= 0:
        return None, None
    beta = sum(v * b for v, b in avec_beta) / poids_beta
    return beta, round(poids_beta / total * 100.0, 1)


def calculer_correlation_moyenne(matrice: list | None) -> float | None:
    """Moyenne du triangle supérieur (hors diagonale) ; valeurs invalides ignorées."""
    if not isinstance(matrice, list) or len(matrice) < 2:
        return None
    somme, nb = 0.0, 0
    for i, ligne in enumerate(matrice):
        if not isinstance(ligne, list):
            continue
        for j in range(i + 1, len(ligne)):
            v = _num(ligne[j])
            if v is not None:
                somme += v
                nb += 1
    return round(somme / nb, 2) if nb else None


def calculer_profil_risque(data: dict) -> dict:
    """Indicateurs du profil de risque (None si non calculable)."""
    mg = data.get("metriques_globales") or {}
    positions = data.get("positions") or []
    vt = mg.get("valeur_totale")
    beta, couverture = calculer_beta_pondere(positions)
    part = calculer_part_investie(positions, vt)
    return {
        "volatilite": _arrondi(_num(mg.get("volatilite_portefeuille")), 2),
        "var95": _arrondi(_num(mg.get("var_95_portefeuille")), 2),
        "sharpe": _arrondi(_num(mg.get("sharpe_portefeuille")), 2),
        "max_drawdown": _arrondi(_num(mg.get("max_drawdown_portefeuille")), 2),
        "beta": _arrondi(beta, 2),  # lignes investies seulement
        "beta_total": None if beta is None or part is None else round(beta * part, 2),  # liquidités comptées à 0
        "beta_couverture_pct": couverture,
        "correlation": calculer_correlation_moyenne((data.get("matrice_correlation") or {}).get("valeurs")),
        "concentration_max": calculer_poids_max(positions, vt),
    }


def construire_treemap(positions: list[dict], valeur_totale,
                       largeur: float | None = None, hauteur: float | None = None) -> list[dict]:
    """Rectangles du treemap en % du conteneur, calculés avec ses proportions réelles.
    Les surfaces sont proportionnelles aux valeurs ; `pct` = poids en % de la valeur totale, `performance_pct` = couleur."""
    w, h = _num(largeur), _num(hauteur)
    if w is None or h is None or w <= 0 or h <= 0:
        w, h = config.TREEMAP_LARGEUR_DEFAUT, config.TREEMAP_HAUTEUR_DEFAUT

    lignes = [p for p in agreger_positions(positions)
              if not _est_cash(p) and (_num(p.get("valeur")) or 0.0) > 0]
    if not lignes:
        return []
    lignes.sort(key=lambda p: p["valeur"], reverse=True)

    courts = [ticker_court(p["ticker"]) for p in lignes]
    vt = _num(valeur_totale)
    rects = squarify([p["valeur"] for p in lignes], 0.0, 0.0, w, h)

    items = []
    for p, court, r in zip(lignes, courts, rects):
        items.append({
            "ticker": court if courts.count(court) == 1 else p["ticker"],
            "full_ticker": p["ticker"],
            "nom": p.get("nom", ""),
            "valeur": p["valeur"],
            "pct": round(p["valeur"] / vt * 100.0, 1) if vt and vt > 0 else None,
            "performance_pct": _num(p.get("performance_pct")),
            "rect": {"x": round(r["x"] / w * 100.0, 4), "y": round(r["y"] / h * 100.0, 4),
                     "dx": round(r["dx"] / w * 100.0, 4), "dy": round(r["dy"] / h * 100.0, 4)},
        })
    return items


# --- Historique léger des rapports -------------------------------------------
def moment_rapport(resume: dict, fichier: str = "") -> str | None:
    """Date et heure d'un rapport (AAAA-MM-JJTHH:MM:SS, ou AAAA-MM-JJ si l'heure est inconnue) : celles qu'il contient,
    sinon celles de son nom de fichier."""
    genere_le = resume.get("genere_le")
    if isinstance(genere_le, str) and _RE_DATE_ISO.match(genere_le):
        return genere_le[:19]
    m = _RE_DATE_NOM.search(fichier)
    if m:
        a, mois, j, h, mn, s = m.groups()
        return f"{a}-{mois}-{j}" + (f"T{h}:{mn}:{s or '00'}" if h else "")
    jour = resume.get("date")
    return jour[:10] if isinstance(jour, str) and _RE_DATE_ISO.match(jour) else None


def _resume_rapport(data: dict) -> dict:
    mg = data.get("metriques_globales") or {}
    dividendes = data.get("dividendes")
    div = dividendes if isinstance(dividendes, dict) else {}
    return {
        "genere_le": data.get("genere_le") if isinstance(data.get("genere_le"), str) else None,
        "date": data.get("date") if isinstance(data.get("date"), str) else None,
        "valeur_totale": _num(mg.get("valeur_totale")),
        "performance_globale": _num(mg.get("performance_globale")),
        "sharpe": _num(mg.get("sharpe_portefeuille")),
        "volatilite": _num(mg.get("volatilite_portefeuille")),
        "var95": _num(mg.get("var_95_portefeuille")),
        "max_drawdown": _num(mg.get("max_drawdown_portefeuille")),
        "revenu_dividendes": _num(div.get("revenu_annuel_eur")),
        "nb_positions": len([p for p in (data.get("positions") or []) if isinstance(p, dict) and not _est_cash(p)]),
    }


def charger_historique_rapports(base_dir: str | Path | None = None, maximum: int = 200) -> list[dict]:
    """Évolution entre rapports, SANS relire tous les JSON : un petit index (`historique_rapports.json`,
    ~200 octets par rapport) est complété uniquement avec les nouveaux fichiers. L'index survit à la
    suppression des anciens JSON : vous pouvez les archiver sans perdre la courbe.
    Chaque rapport porte `moment` (date et heure) et `exclu` (écarté de la courbe et des comparaisons)."""
    racine = Path(base_dir) if base_dir else config.ROOT_DIR
    dossier = racine / "rapports"
    chemin_index = dossier / "historique_rapports.json"
    index, reecriture = _lire_historique(chemin_index)

    modifie = False
    for f in dossier.glob("data_dashboard_*.json"):
        if f.name in index:
            continue
        try:
            with open(f, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            erreurs, _ = valider_donnees(data)
            if erreurs:
                raise ValueError(erreurs[0])
            index[f.name] = _resume_rapport(data)
            modifie = True
        except (OSError, ValueError) as exc:
            log.warning("Rapport ignoré dans l'historique (%s) : %s", f.name, exc)
    if modifie and reecriture:
        try:
            ecrire_atomique(chemin_index, json.dumps(index, indent=1, ensure_ascii=False))
        except OSError as exc:
            log.warning("Index des rapports non enregistré : %s", exc)

    def cle(item):
        nom, r = item
        m = _RE_DATE_NOM.search(nom)
        return "".join(g or "" for g in m.groups()).ljust(14, "0") if m else (r.get("genere_le") or r.get("date") or "")

    exclus, _ = _lire_historique(dossier / config.RAPPORTS_EXCLUS_FILE.name)
    ordonnes = [{**r, "fichier": n, "moment": moment_rapport(r, n), "exclu": n in exclus} for n, r in sorted(index.items(), key=cle)]
    return ordonnes[-maximum:]


def exclure_rapport(fichier: str, exclu: bool, base_dir: str | Path | None = None) -> None:
    """Écarte un rapport de la courbe et des comparaisons, ou le rétablit. Seule la liste des exclus est écrite : ni le
    rapport ni l'index ne changent. ValueError si le rapport est inconnu, OSError si la liste ne peut pas être écrite."""
    if fichier not in {r["fichier"] for r in charger_historique_rapports(base_dir)}:
        raise ValueError(f"rapport inconnu : {fichier}")
    chemin = (Path(base_dir) if base_dir else config.ROOT_DIR) / "rapports" / config.RAPPORTS_EXCLUS_FILE.name
    exclus, reecriture = _lire_historique(chemin)
    if not reecriture:
        raise OSError(f"{chemin.name} est inaccessible")
    if exclu:
        exclus.setdefault(fichier, f"{datetime.now():%Y-%m-%dT%H:%M:%S}")  # date d'exclusion, pour mémoire
    else:
        exclus.pop(fichier, None)
    ecrire_atomique(chemin, json.dumps(exclus, indent=1, ensure_ascii=False))
