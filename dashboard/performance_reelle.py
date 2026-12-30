# -*- coding: utf-8 -*-
"""
Performance réelle du portefeuille, d'après transactions.csv : valeur de chaque jour, TWR, TRI, décomposition du résultat et
comparaison à l'indice. Hors crypto, en euros, liquidités comprises. À ne pas confondre avec la courbe reconstituée du
rapport (courbe_nav), qui applique les poids d'aujourd'hui au passé.

Valeur d'un jour = quantités du journal ce soir-là x cours réels + solde du journal. Deux pièges :
- dividendes : le journal les compte déjà, donc les cours n'en sont pas ajustés (risk_module.cours_non_ajustes) ;
- divisions : les clôtures de Yahoo en sont toujours ajustées, alors que le journal garde les quantités d'époque. Chaque
  cours est donc multiplié par les divisions postérieures, pour retrouver celui de l'époque.

Une valeur inconnue reste None et un message l'explique : rien n'est estimé. Les messages ne citent que des tickers et des
dates, jamais un montant (le rapport IA les reprend dans sa version sans montants).
"""
from __future__ import annotations

import logging
import math
from bisect import bisect_right
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from fractions import Fraction

import pandas as pd

from dashboard import config
from dashboard import positions_csv as pcsv
from dashboard import risk_module as rm
from dashboard import transactions as tr

log = logging.getLogger("dashboard.performance_reelle")

ZERO = Fraction(0)
JOURS_PAR_AN = 365  # convention usuelle du TRI
TELECHARGEMENTS_PARALLELES = 6


# --- Mesures ------------------------------------------------------------------
def enchainer(valeurs: list[Fraction | None], apports: list[Fraction | None], retraits: list[Fraction]
              ) -> tuple[list[float | None], int | None]:
    """TWR : (rendement cumulé de chaque jour, indice du jour où le calcul devient impossible, ou None).

    Un versement compte dès le début de sa journée, un retrait à la fin : (valeur + retraits) / (veille + versements) - 1.
    Une valeur inconnue est enjambée si aucun argent n'entre ni ne sort pendant le trou ; sinon le calcul s'arrête, car le
    gain ne peut plus être séparé du versement."""
    cumul: list[float | None] = []
    facteur, veille, trou = 1.0, ZERO, False
    for i, (valeur, apport, retrait) in enumerate(zip(valeurs, apports, retraits)):
        if apport is None or (apport or retrait) and (trou or valeur is None):
            return cumul + [None] * (len(valeurs) - i), i
        if valeur is None:
            trou = True
            cumul.append(None)
            continue
        base, fin = veille + apport, valeur + retrait
        if base > 0 and fin >= 0:
            facteur *= float(fin / base)
        elif base or fin:  # portefeuille vide : rien à mesurer ; tout autre cas n'a pas de rendement défini
            return cumul + [None] * (len(valeurs) - i), i
        cumul.append(facteur - 1)
        veille, trou = valeur, False
    return cumul, None


def taux_interne(flux: list[tuple[date, Fraction]], valeur_finale: Fraction, fin: date) -> float | None:
    """TRI sur toute la période, non annualisé : le taux constant qui mène des versements (positifs) et des retraits (négatifs)
    à la valeur finale. None s'il n'existe pas, ou si plusieurs taux conviennent."""
    flux = [(j, m) for j, m in flux if m]
    if not flux:
        return None
    duree = (fin - min(j for j, _ in flux)).days
    if duree <= 0:
        return None
    termes = [(float(m), (fin - j).days / duree) for j, m in flux]
    cible = float(valeur_finale)
    if not cible and all(m > 0 for m, _ in termes):
        return -1.0  # tout est perdu

    def ecart(croissance: float) -> float:
        return sum(m * croissance ** t for m, t in termes) - cible

    racines = []
    grille = [10 ** (k / 200) for k in range(-1200, 1201)]  # capital multiplié par un millionième à un million
    for bas, haut in zip(grille, grille[1:]):
        a, b = ecart(bas), ecart(haut)
        if not a:
            racines.append(bas)
        elif a * b < 0:
            for _ in range(100):
                milieu = (bas + haut) / 2
                if a * ecart(milieu) <= 0:
                    haut = milieu
                else:
                    bas = milieu
            racines.append((bas + haut) / 2)
    return racines[0] - 1 if len(racines) == 1 else None


def annualiser(rendement: float | None, jours: int) -> float | None:
    """None avant un an : quelques bons mois ne disent rien d'une année entière."""
    if rendement is None or jours < JOURS_PAR_AN:
        return None
    return (1 + rendement) ** (JOURS_PAR_AN / jours) - 1


def simuler_indice(cours: list[float | None], apports: list[Fraction | None], retraits: list[Fraction]) -> list[float | None] | None:
    """Mêmes versements placés dans l'indice, à la clôture du même jour ; un retrait en vend. None si c'est impossible : cours
    inconnu un jour de versement ou de retrait, ou retrait supérieur à ce que l'indice aurait valu."""
    parts, valeurs = 0.0, []
    for c, apport, retrait in zip(cours, apports, retraits):
        if apport is None or (apport or retrait) and not c:
            return None
        if c:
            parts += float(apport - retrait) / c
            if parts * c < -0.005:
                return None
        valeurs.append(parts * c if c else None)
    return valeurs


# --- Cours réels ----------------------------------------------------------------
def _iso(jour) -> str:
    return f"{jour:%Y-%m-%d}"


def _fr(iso: str) -> str:
    return "/".join(reversed(iso.split("-")))


def _periode(jours: list[str]) -> str:
    return f"le {_fr(jours[0])}" if len(jours) == 1 else f"du {_fr(jours[0])} au {_fr(jours[-1])}"


class _Suivi:
    """État du journal à chaque jour de l'axe, sans le recalculer les jours sans opération."""

    def __init__(self, lignes: list[dict], debut: str):
        self.avant = tr.comptes(lignes, _iso(date.fromisoformat(debut) - timedelta(days=1)))  # avant le premier jour suivi
        self.dates = sorted({l["date"] for l in lignes if l["date"] >= debut})
        self.etats = [tr.comptes(lignes, d) for d in self.dates]
        self.repris = {l["ticker"] for l in lignes if l["type"] == "position_initiale" and l["date"] >= debut} - {tr.CASH}

    def au(self, jour: str) -> tr.Comptes:
        i = bisect_right(self.dates, jour)
        return self.etats[i - 1] if i else self.avant

    def quantite(self, ticker: str, jour: str) -> Fraction:
        titre = self.au(jour).titres.get(ticker)
        return titre.quantite if titre else ZERO

    def quantite_avant(self, ticker: str, jour: str) -> Fraction:
        return self.quantite(ticker, _iso(date.fromisoformat(jour) - timedelta(days=1)))

    def tickers(self) -> list[str]:
        """Titres dont il faut un cours : détenus au moins un soir, ou repris dans une position initiale."""
        return sorted(self.repris | {t for e in [self.avant, *self.etats] for t, titre in e.titres.items() if titre.quantite})


def _divisions(ticker: str, lignes: list[dict], yahoo: pd.Series, debut: str) -> tuple[list[tuple[str, float]], list[str], list[str]]:
    """(divisions à appliquer : date et rapport, dates de celles que le journal ignore, dates de celles que Yahoo ignore).

    Une division connue des deux prend effet à la date du journal : si le courtier l'enregistre plus tard que Yahoo, la valeur
    ne doit pas sauter entre les deux dates."""
    journal = [(l["date"], float(tr.rapport_division(l["quantite"]) or 1)) for l in lignes
               if l["type"] == "division" and l["ticker"] == ticker and l["date"] >= debut]
    effectives, absentes = [], []
    for jour, rapport in ((_iso(j), float(r)) for j, r in yahoo.items()):
        paires = [d for d in journal if math.isclose(d[1], rapport, rel_tol=0.01)
                  and abs((date.fromisoformat(d[0]) - date.fromisoformat(jour)).days) <= config.DIVISION_ECART_JOURS]
        if paires:
            paire = min(paires, key=lambda d: abs((date.fromisoformat(d[0]) - date.fromisoformat(jour)).days))
            journal.remove(paire)
            effectives.append((paire[0], rapport))
        else:
            effectives.append((jour, rapport))
            if jour >= debut:
                absentes.append(jour)
    return effectives, absentes, [j for j, _ in journal]


def _dernier_cours(serie: pd.Series, axe: list[str]) -> list[tuple[str, float] | None]:
    """Pour chaque jour, le dernier cours connu et sa date ; None s'il est absent ou trop ancien (COURS_PERIME_JOURS)."""
    rangs = serie.index.get_indexer(pd.DatetimeIndex(axe), method="ffill", tolerance=pd.Timedelta(days=config.COURS_PERIME_JOURS))
    return [None if r < 0 else (_iso(serie.index[r]), float(serie.iloc[r])) for r in rangs]


def _cours_reels(ticker: str, lignes: list[dict], cours: rm.CoursBruts, suivi: _Suivi, axe: list[str]
                 ) -> tuple[list[float | None], list[str]]:
    """Cours de chaque jour dans l'unité du journal (celle de l'époque), et messages sur les divisions en désaccord."""
    effectives, absentes, inconnues = _divisions(ticker, lignes, cours.divisions, axe[0])
    prix: list[float | None] = []
    for jour, dernier in zip(axe, _dernier_cours(cours.clotures, axe)):
        prix.append(None if dernier is None else dernier[1] * math.prod(r for d, r in effectives if d > jour))

    messages = []
    for division in absentes:
        if not suivi.quantite_avant(ticker, division):
            continue  # titre pas encore acheté, ou déjà vendu : le journal n'a pas à la connaître
        for i, jour in enumerate(axe):  # quantité du journal fausse depuis la division, jusqu'à la vente totale
            if jour >= division:
                if not suivi.quantite(ticker, jour):
                    break
                prix[i] = None
        messages.append(f"{ticker} : Yahoo signale une division le {_fr(division)}, absente du journal. Ajoutez-la ; les quantités "
                        "antérieures doivent rester celles de l'époque.")
    for division in inconnues:
        # Sans confirmation de Yahoo, on ne sait pas si ses cours antérieurs en sont ajustés
        prix = [p if jour >= division and d is not None and d[0] >= division else None
                for p, jour, d in zip(prix, axe, _dernier_cours(cours.clotures, axe))]
        messages.append(f"{ticker} : la division du {_fr(division)} est inconnue de Yahoo. Vérifiez sa date et son rapport.")
    return prix, messages


# --- Calcul complet -----------------------------------------------------------
def debut_du_suivi(lignes: list[dict]) -> str:
    """Premier jour où les liquidités sont connues : position initiale « CASH », sinon première opération."""
    return next((l["date"] for l in lignes if l["type"] == "position_initiale" and l["ticker"] == tr.CASH), lignes[0]["date"])


def _somme(valeurs: Iterable[Fraction | None]) -> Fraction | None:
    """None si un terme est inconnu : une somme partielle passerait pour juste."""
    total = ZERO
    for v in valeurs:
        if v is None:
            return None
        total += v
    return total


def _euros(valeur) -> float | None:
    return None if valeur is None else round(float(valeur), 2)


def _pct(valeur: float | None) -> float | None:
    return None if valeur is None else round(valeur * 100, 4)


def _flux_du_jour(du_jour: list[dict], premier: bool, suivi: _Suivi, prix: dict[str, float | None]
                  ) -> tuple[Fraction | None, Fraction, Fraction | None]:
    """(apports, retraits, apports au prix de revient). Une position initiale est un apport : au cours du jour pour mesurer un
    rendement, à son prix de revient pour décomposer le résultat. Le premier jour compte aussi les titres déjà détenus."""
    en_titres: list[tuple[str, Fraction, Fraction | None]] = [
        (l["ticker"], Fraction(l["quantite"]), Fraction(l["quantite"]) * Fraction(l["prix_unitaire"]) if l["prix_unitaire"] else None)
        for l in du_jour if l["type"] == "position_initiale" and l["ticker"] != tr.CASH]
    if premier:
        en_titres += [(t, titre.quantite, titre.cout) for t, titre in suivi.avant.titres.items() if titre.quantite]
    especes = sum((Fraction(l["quantite"]) for l in du_jour if l["type"] == "position_initiale" and l["ticker"] == tr.CASH), ZERO)
    especes += sum((Fraction(l["montant"]) for l in du_jour if l["type"] == "versement"), ZERO)

    au_cours: list[Fraction | None] = [especes]
    for ticker, quantite, _ in en_titres:
        for l in du_jour:  # division du même jour : elle passe après la reprise, et le cours du soir en tient compte
            if l["type"] == "division" and l["ticker"] == ticker:
                quantite *= tr.rapport_division(l["quantite"]) or 1
        p = prix.get(ticker)
        au_cours.append(None if p is None else round(quantite * Fraction(p), 2))
    return (_somme(au_cours), sum((Fraction(l["montant"]) for l in du_jour if l["type"] == "retrait"), ZERO),
            _somme([especes, *(cout for _, _, cout in en_titres)]))


def _resultat_par_ligne(suivi: _Suivi, fin: str, valeurs_fin: dict[str, Fraction | None], noms: dict[str, str]) -> list[dict]:
    """Résultat de chaque titre depuis le début du suivi, en fractions exactes."""
    lignes = []
    for ticker, t in sorted(suivi.au(fin).titres.items()):
        a = suivi.avant.titres.get(ticker) or tr.Titre()
        ventes, sans_gain = t.ventes - a.ventes, t.ventes_sans_gain - a.ventes_sans_gain
        dividendes, frais = t.dividendes - a.dividendes, t.frais - a.frais
        if not (t.quantite or ventes or dividendes or frais):
            continue  # vendu avant le début du suivi
        valeur = valeurs_fin.get(ticker)
        realise = None if sans_gain else t.gain - a.gain
        latent = ZERO if not t.quantite else None if valeur is None or t.cout is None else valeur - t.cout
        lignes.append({"ticker": ticker, "nom": noms.get(ticker), "detenue": bool(t.quantite), "ventes": ventes, "realise": realise,
                       "latent": latent, "dividendes": dividendes, "frais": frais,
                       "resultat": _somme([realise, latent, dividendes, -frais])})
    return lignes


def calculer(lignes: list[dict], cours: dict[str, rm.CoursBruts], indice: pd.Series | None = None, nom_indice: str | None = None,
             noms: dict[str, str] | None = None) -> dict:
    """Performance réelle de lignes valides et triées (transactions.verifier). `cours` : par ticker, ceux qui manquent étant
    absents. `indice` : cours de l'indice, dividendes réinvestis."""
    debut = debut_du_suivi(lignes)
    suivi = _Suivi(lignes, debut)
    tickers, messages = suivi.tickers(), []
    # Tous les jours cotés, plus ceux du journal : un versement du week-end compte à sa date, au dernier cours connu
    jours = set(suivi.dates)
    for serie in [*(cours[t].clotures for t in tickers if t in cours), *([] if indice is None else [indice])]:
        jours |= {_iso(j) for j in serie.index if _iso(j) >= debut}
    axe = sorted(jours)
    fin, duree = axe[-1], (date.fromisoformat(axe[-1]) - date.fromisoformat(debut)).days

    prix: dict[str, list[float | None]] = {}
    for t in tickers:
        prix[t], avis = _cours_reels(t, lignes, cours[t], suivi, axe) if t in cours else ([None] * len(axe), [])
        messages += avis
        manquants = [j for j, p in zip(axe, prix[t]) if p is None and suivi.quantite(t, j)]
        if manquants and not avis:
            messages.append(f"{t} : cours introuvable {_periode(manquants)}. La valeur réelle du portefeuille est inconnue ces jours-là.")

    # Valeur de chaque jour, et argent entré ou sorti
    valeurs: list[Fraction | None] = []
    apports, retraits, couts = [], [], []
    decouvert, valeurs_fin, finale = [], {}, None
    operations: dict[str, list[dict]] = {}
    for l in lignes:
        operations.setdefault(l["date"], []).append(l)
    for i, jour in enumerate(axe):
        etat, du_jour = suivi.au(jour), {t: prix[t][i] for t in tickers}
        valeurs_fin = {t: None if du_jour[t] is None else round(titre.quantite * Fraction(du_jour[t] or 0), 2)
                       for t, titre in etat.titres.items() if titre.quantite}
        titres = _somme(valeurs_fin.values())
        finale = _somme([titres, etat.solde])
        negatif = etat.solde is not None and etat.solde < 0 and -etat.solde > Fraction(config.DECOUVERT_TOLERE) * (titres or 0)
        if negatif:
            decouvert.append(jour)
        valeurs.append(None if negatif else finale)
        apport, retrait, cout = _flux_du_jour(operations.get(jour, []), i == 0, suivi, du_jour)
        apports.append(apport)
        retraits.append(retrait)
        couts.append(cout)
    c = suivi.au(fin)
    if c.solde is None:
        messages.append("Solde de liquidités inconnu : ajoutez une position initiale « CASH » pour obtenir la valeur, le TWR et le TRI.")
    if decouvert:
        messages.append(f"Liquidités négatives {_periode(decouvert)} : il manque sans doute un versement. TWR et TRI seraient faux, ils "
                        "ne sont pas calculés.")

    # Rendements
    cumul, rupture = enchainer(valeurs, apports, retraits)
    mesurable = c.solde is not None and not decouvert
    twr = cumul[-1] if mesurable else None
    if mesurable and rupture is not None:
        messages.append(f"TWR non calculable : valeur inconnue ou nulle autour du versement ou du retrait du {_fr(axe[rupture])}.")
    flux = [(date.fromisoformat(j), a - r) for j, a, r in zip(axe, apports, retraits) if a is not None]
    flux_connus = mesurable and None not in apports
    tri = taux_interne(flux, finale, date.fromisoformat(fin)) if flux_connus and finale is not None else None

    comparaison, simulation = None, None
    cours_indice: list[float | None] = [None] * len(axe)
    if indice is not None:
        cours_indice = [None if x is None else x[1] for x in _dernier_cours(indice, axe)]
    premier, dernier = cours_indice[0], cours_indice[-1]
    if premier and dernier:
        twr_indice = dernier / premier - 1
        simulation = simuler_indice(cours_indice, apports, retraits) if flux_connus else None
        valeur_simulee = simulation[-1] if simulation else None
        tri_indice = None if valeur_simulee is None else taux_interne(flux, Fraction(valeur_simulee), date.fromisoformat(fin))
        if flux_connus and simulation is None:
            messages.append("Simulation dans l'indice impossible : cours manquant, ou retrait supérieur à ce que l'indice aurait valu.")
        comparaison = {"nom": nom_indice, "twr_pct": _pct(twr_indice), "twr_annuel_pct": _pct(annualiser(twr_indice, duree)),
                       "ecart_points": None if twr is None else _pct(twr - twr_indice),
                       "valeur_simulee": _euros(valeur_simulee), "tri_pct": _pct(tri_indice),
                       "ecart_eur": None if valeur_simulee is None or finale is None else _euros(float(finale) - valeur_simulee),
                       "tri_annuel_pct": _pct(annualiser(tri_indice, duree))}
    else:
        messages.append(f"Cours de l'indice indisponibles au {_fr(debut)} ou au {_fr(fin)} : comparaison impossible.")

    # Décomposition du résultat, contrôlée par un second chemin : les prix de revient d'un côté, l'argent de l'autre
    par_ligne = _resultat_par_ligne(suivi, fin, valeurs_fin, noms or {})
    totaux = {k: c.totaux[k] - suivi.avant.totaux[k] for k in c.totaux}
    realise, latent = (_somme(l[k] for l in par_ligne) for k in ("realise", "latent"))
    total = _somme([realise, latent, totaux["dividendes"], -totaux["frais"]])
    apports_nets = _somme([*couts, *(-r for r in retraits)])
    ecart = None if total is None or apports_nets is None or finale is None else total - (finale - apports_nets)
    if ecart is not None and abs(ecart) >= Fraction(1, 200):
        log.error("Contrôle du résultat : %.4f € d'écart", float(ecart))
        messages.append("Contrôle en échec : la décomposition du résultat ne retrouve pas la valeur finale moins les apports nets.")
    if None in (realise, latent):
        sans = [l["ticker"] for l in par_ligne if l["realise"] is None or l["latent"] is None]
        messages.append(f"Résultat total inconnu : prix de revient ou cours manquant pour {', '.join(sans)}.")

    argent = [None if a is None else a - r for a, r in zip(apports, retraits)]
    au_cours, au_cout = _somme(argent), apports_nets
    reprise = None if au_cours is None or au_cout is None else au_cours - au_cout
    hors_lignes = {k: totaux[k] - sum((l[k] for l in par_ligne), ZERO) for k in ("dividendes", "frais")}
    cumul_apports: list[float | None] = []
    somme: Fraction | None = ZERO
    for a in argent:
        somme = _somme([somme, a])
        cumul_apports.append(_euros(somme))
    return {
        "debut": debut, "fin": fin, "jours": duree, "annualisable": duree >= JOURS_PAR_AN,
        "valeur_finale": _euros(finale), "apports_nets": _euros(apports_nets),
        "versements": _euros(totaux["versements"]), "retraits": _euros(totaux["retraits"]),
        "gain_avant_suivi": _euros(reprise),  # plus-value déjà acquise par les positions initiales : absente du TWR et du TRI
        "resultat": {"total": _euros(total), "realise": _euros(realise), "latent": _euros(latent), "dividendes": _euros(totaux["dividendes"]),
                     "frais_isoles": _euros(totaux["frais"]), "ecart_controle": None if ecart is None else round(float(ecart), 4),
                     "frais_transactions": _euros(sum((Fraction(l["frais"]) for l in lignes if l["frais"] and l["date"] >= debut), ZERO))},
        "twr_pct": _pct(twr), "twr_annuel_pct": _pct(annualiser(twr, duree)),
        "tri_pct": _pct(tri), "tri_annuel_pct": _pct(annualiser(tri, duree)),
        "indice": comparaison,
        "lignes": [{k: _euros(v) if isinstance(v, Fraction) else v for k, v in l.items()} for l in par_ligne],
        "hors_lignes": {k: _euros(v) for k, v in hors_lignes.items()},
        "courbe": {"dates": axe, "valeurs": [_euros(v) for v in valeurs], "apports": cumul_apports,
                   "twr": [_pct(v) if mesurable else None for v in cumul],
                   "indice": [_pct(x / premier - 1) if x and premier and dernier else None for x in cours_indice],
                   "simulation": [_euros(v) for v in simulation] if simulation else None},
        "messages": messages,
    }


# --- Lecture du journal et téléchargement ----------------------------------------
def telecharger(tickers: list[str], debut: date) -> tuple[dict[str, rm.CoursBruts], list[str]]:
    """Cours de chaque titre, vendus compris, et messages propres aux échecs autres qu'un cours introuvable (devise, change)."""
    def un(ticker: str) -> rm.CoursBruts | rm.DonneesIntrouvables:
        try:
            return rm.cours_non_ajustes(ticker, debut)
        except rm.DonneesIntrouvables as exc:
            log.warning("Performance réelle : %s", exc)
            return exc

    with ThreadPoolExecutor(max_workers=TELECHARGEMENTS_PARALLELES) as pool:
        resultats = dict(zip(tickers, pool.map(un, tickers)))
    return ({t: r for t, r in resultats.items() if isinstance(r, rm.CoursBruts)},
            [str(r) for r in resultats.values() if isinstance(r, Exception) and not isinstance(r, rm.CoursIntrouvable)])


def analyser(indice: str, noms: dict[str, str]) -> dict | None:
    """Section `performance_reelle` du rapport ; None sans journal. {"erreur": …} si le journal est inutilisable : le reste du
    rapport n'en dépend pas. `indice` : ticker de l'indice de référence ; `noms` : par ticker."""
    try:
        brutes, version = tr.lire()
        if not brutes:
            return None
        lignes, _, erreurs = tr.verifier(brutes, tr.cryptos_de(pcsv.valider_lignes(pcsv.lire_lignes())[0]))
    except pcsv.PositionsIllisibles as exc:
        return {"erreur": str(exc)}
    if erreurs:
        return {"erreur": "Le journal contient des erreurs : corrigez-les dans la page Positions.", "journal_version": version}
    debut = debut_du_suivi(lignes)
    # Marge avant le début : dernier cours d'un jour férié, et division que le courtier a enregistrée en retard
    depart = date.fromisoformat(debut) - timedelta(days=config.DIVISION_ECART_JOURS)
    tickers = _Suivi(lignes, debut).tickers()
    cours, messages = telecharger(list(dict.fromkeys([*tickers, indice])), depart)
    log.info("Performance réelle depuis le %s : %d titres, %d sans cours.", _fr(debut), len(tickers), len(set(tickers) - set(cours)))
    resultat = calculer(lignes, cours, cours[indice].avec_dividendes if indice in cours else None, indice, noms)
    return {**resultat, "messages": messages + resultat["messages"], "journal_version": version}
