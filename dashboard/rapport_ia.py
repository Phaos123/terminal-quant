# -*- coding: utf-8 -*-
"""
Rapport Markdown destiné à une IA qui ne connaît ni l'application ni son propriétaire.

Construit à partir du JSON du rapport, de strategie.md, des notes et de la comparaison au rapport précédent. Le générateur
s'en sert pour rapport_*.md, et le bouton « Copier pour l'IA » pour le presse-papiers : même texte, mêmes chiffres.

Version sans montants (`masquer`) : les valeurs en euros et les quantités ne sont jamais écrites, plutôt qu'effacées après
coup. Un texte libre peut contenir un montant sous n'importe quelle forme (« la moitié de mes 40 titres ») : la stratégie et
les notes ne sont même pas lues, les noms de lignes cèdent la place aux tickers, et un secteur, une zone ou un type hors des
listes connues devient « Autre ».
"""
from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path

from dashboard import alertes as al
from dashboard import comparaison as cp
from dashboard import config
from dashboard import data_loader as dl
from dashboard.lignes import construire_lignes
from dashboard.notes_positions import NotesIllisibles, lire_notes
from dashboard.stress_tests import scenarios as scenarios_de_choc

log = logging.getLogger("dashboard.rapport_ia")

NB_PAIRES = 10
ABSENT = "—"
_TYPES_CONNUS = {"action": "action", "etf": "etf", "fonds": "fonds", "obligation": "obligation"}
_STATUTS_DIVIDENDES = {"verse": "versé", "aucun": "aucun versement", "indisponible": "indisponible"}


# --- Mise en forme -----------------------------------------------------------
def _nb(valeur, decimales: int = 2, suffixe: str = "", signe: bool = False) -> str:
    v = dl._num(valeur)
    if v is None:
        return ABSENT
    v = round(v, decimales) + 0.0  # + 0.0 : jamais « -0,0 »
    return f"{v:{'+' if signe else ''},.{decimales}f}".replace(",", " ").replace(".", ",") + suffixe


def _pct(valeur, decimales: int = 1, signe: bool = False) -> str:
    return _nb(valeur, decimales, " %", signe)


def _eur(valeur, decimales: int = 2, signe: bool = False) -> str:
    return _nb(valeur, decimales, " €", signe)


def _prix(valeur) -> str:
    v = dl._num(valeur)
    return _eur(v, 4 if v is not None and 0 < v < 1 else 2)


def _quantite(valeur) -> str:
    texte = _nb(valeur, 6)
    return texte.rstrip("0").rstrip(",") if "," in texte else texte


def _periode(brut) -> str:
    """« 1y » → « 1 an »."""
    m = re.fullmatch(r"(\d+)y", str(brut or ""))
    return f"{m.group(1)} an{'s' if int(m.group(1)) > 1 else ''}" if m else str(brut or "période inconnue")


def _une_ligne(texte) -> str:
    return " ".join(str(texte or "").split())


def _table(entetes: list[str], rangees: list[list[str]]) -> list[str]:
    def rangee(cellules):
        return "| " + " | ".join(_une_ligne(c).replace("|", "\\|") for c in cellules) + " |"
    return [rangee(entetes), "|" + "---|" * len(entetes), *map(rangee, rangees), ""]


def _connu(valeur, autorises) -> str:
    return str(valeur) if valeur in autorises else "Autre"


def _type(p: dict, masquer: bool) -> str:
    if config.est_liquidites(p.get("ticker"), p.get("type")):
        return "liquidités"
    brut = str(p.get("type") or "").strip()
    return _TYPES_CONNUS.get(brut.lower(), "Autre") if masquer else brut or ABSENT


def _classement(p: dict, cle: str, masquer: bool) -> str:
    """Secteur ou zone d'une ligne."""
    if cle == "type":
        return _type(p, masquer)
    valeur = p.get(cle) or config.NON_CLASSE
    autorises = config.SECTEURS_AUTORISES if cle == "secteur" else config.ZONES_AUTORISEES
    return config.libelle(_connu(valeur, [*autorises, config.NON_CLASSE]) if masquer else valeur)


def _designation(ligne: dict, masquer: bool) -> str:
    return ligne["ticker"] if masquer else f"{_une_ligne(ligne.get('nom') or ligne['ticker'])} ({ligne['ticker']})"


# --- Sources ------------------------------------------------------------------
def lire_strategie(chemin: Path | str | None = None) -> str | None:
    """Texte de strategie.md ; None s'il est absent ou vide. Un fichier illisible est signalé, pas confondu avec une absence."""
    chemin = Path(chemin) if chemin else Path(config.STRATEGIE_FILE)
    try:
        return chemin.read_text(encoding="utf-8-sig").strip() or None
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        log.error("Lecture de %s impossible : %s", chemin.name, exc)
        return f"*{chemin.name} existe mais n'a pas pu être lu : stratégie inconnue, ne pas la supposer.*"


# --- Sections -----------------------------------------------------------------
def _entete(data: dict, lignes: list[dict], masquer: bool) -> list[str]:
    moment = dl.moment_rapport(data) or ABSENT
    cours = data.get("cours_recuperes_le")
    dates = sorted({l["date_cours"] for l in lignes if l.get("date_cours")})
    md = [f"# Rapport Quant — {moment[:10]}", "",
          "Portefeuille boursier d'un particulier, analysé par une application locale. Ce document se suffit à lui-même. "
          "S'il manque une information pour conclure, la demander plutôt que la supposer.", "",
          f"- **Rapport généré le** : {moment.replace('T', ' à ')}",
          "- **Date des cours** : " + (ABSENT if not dates else dates[0] if len(dates) == 1 else f"du {dates[0]} au {dates[-1]} selon la ligne")
          + (f" (téléchargés le {cours.replace('T', ' à ')})" if isinstance(cours, str) else ""),
          "- **Conventions** : virgule décimale, dates AAAA-MM-JJ" + ("" if masquer else ", montants en euros")
          + f". « {ABSENT} » : donnée absente ou non calculable, jamais zéro.",
          "- **Poids** : en % de la valeur totale, liquidités comprises. **Performance et plus-value** : depuis l'achat, hors liquidités."]
    if masquer:
        md.append("- **Version sans montants** : valeurs en euros, prix et quantités retirés, ainsi que les textes libres qui "
                  "pourraient en contenir (stratégie, notes, noms des lignes). Les lignes sont désignées par leur ticker Yahoo Finance.")
    return [*md, ""]


def _section_strategie(strategie: str | None, masquer: bool) -> list[str]:
    md = ["## 1. Stratégie", ""]
    if masquer:
        return [*md, "Retirée de cette version sans montants. La demander avant tout conseil : objectif, horizon, perte "
                     "supportable, type de compte, cibles, règles d'achat et de vente.", ""]
    if not strategie:
        return [*md, "Aucune stratégie écrite (fichier strategie.md absent ou vide) : objectif, horizon, perte supportable, type "
                     "de compte et règles sont inconnus. Ne pas les supposer.", ""]
    # Titres du fichier décalés sous celui de la section, pour ne pas casser le plan du rapport
    return [*md, re.sub(r"^(#{1,6})(?=\s)", lambda m: "#" * min(len(m.group(1)) + 2, 6), strategie, flags=re.MULTILINE), ""]


def _avertissements(data: dict, lignes: list[dict], masquer: bool) -> list[str]:
    messages = [a for a in data.get("avertissements") or [] if isinstance(a, str)]
    if not masquer:
        return messages
    noms = [str(p["nom"]) for p in data.get("positions") or [] if p.get("nom")]
    gardes = [m for m in messages if not any(nom in m for nom in noms)]  # les autres sont refaits avec les tickers
    jour = date.fromisoformat((dl.moment_rapport(data) or date.today().isoformat())[:10])
    perimes = [f"{l['ticker']} ({l['date_cours']})" for l in lignes
               if l.get("date_cours") and (jour - date.fromisoformat(l["date_cours"])).days > config.COURS_PERIME_JOURS]
    sans_prix = [l["ticker"] for l in lignes if l["lots_sans_prix"]]
    if perimes:
        gardes.append(f"Cours périmés, poids à vérifier : {', '.join(perimes)}.")
    if sans_prix:
        gardes.append(f"Prix d'achat absent, exclus de la performance : {', '.join(sans_prix)}.")
    return gardes


def _texte_alerte(alerte: dict, masquer: bool) -> str:
    if not masquer or alerte["type"] in ("core", "liquidites"):  # ces messages ne citent aucun nom
        return alerte["message"]
    tickers = " et ".join(t for t in (alerte.get("ticker"), alerte.get("ticker_lie")) if t)
    return al._message(alerte["type"], tickers, alerte["valeur"], alerte["seuil"])


def _section_synthese(data: dict, lignes: list[dict], masquer: bool) -> list[str]:
    mg, positions = data["metriques_globales"], data["positions"]
    total = mg.get("valeur_totale")
    liquidites, core = dl.calculer_liquidites(positions, total), dl.calculer_core_satellite(positions, total)
    md = ["## 2. Synthèse et alertes", ""]
    if not masquer:
        md += [f"- **Valeur totale du portefeuille** : {_eur(total)}",
               f"- **Plus-value latente (hors liquidités)** : {_eur(mg.get('plus_value'), signe=True)}, pour "
               f"{_eur(mg.get('valeur_achat'))} investis"]
    md += [f"- **Performance globale pondérée (hors liquidités)** : {_pct(mg.get('performance_globale'), 2, signe=True)}",
           f"- **Liquidités** : {_pct(liquidites['pct'])}" + ("" if masquer else f", soit {_eur(liquidites['valeur'])}"),
           *([f"- **Part Core** : {_pct(core['pct_core'])} (cible : {_nb(core['cible_min'], 0)} à {_nb(core['cible_max'], 0)} %, voir section 5)"]
             if config.CORE_TICKERS else [])]
    reelle = _performance_reelle(data)
    if reelle:
        annuel = reelle.get("annualisable")
        twr, tri = (_pct(reelle.get(f"{m}_annuel_pct" if annuel else f"{m}_pct"), 1, True) for m in ("twr", "tri"))
        md.append(f"- **Performance réelle depuis le {reelle['debut']}{', par an' if annuel else ', non annualisée'}** : TWR {twr}, TRI {tri} "
                  "(liquidités, ventes et dividendes compris, voir section 9)")
    md += [f"- **⚠️ Avertissement** : {_une_ligne(a)}" for a in _avertissements(data, lignes, masquer)]
    alertes, s = al.alertes_du_rapport(data), dl.seuils_alerte(data)
    if alertes:
        md.append("- **Alertes** :")
        md += [f"  - [{a['gravite']}] {_texte_alerte(a, masquer)}" for a in alertes]
    else:
        md.append(f"- **Alertes** : {'non calculables' if alertes is None else 'aucune'}")
    return [*md, "", f"Une alerte signale un seuil franchi, ce n'est pas un ordre. Seuils : performance < {al._seuil(s['perte_pct'])} %, "
            f"volatilité > {al._seuil(s['volatilite_pct'])} %, cours à plus de {al._seuil(s['surchauffe_pct'])} % au-dessus de sa "
            f"moyenne mobile sur {config.FENETRE_MM} jours (MM50), corrélation > {al._seuil(s['correlation_forte'])}, part Core hors cible, liquidités > "
            f"{al._seuil(s['liquidites_max_pct'])} % ou au-dessus de leur cible si elle est plus haute ; avec des cibles fixées par l'utilisateur, ligne hors de "
            "sa tolérance ou liquidités sous leur minimum.", ""]


def _changement(l: dict, masquer: bool) -> str:
    avant, apres = l["quantite_avant"], l["quantite_apres"]
    if avant is None or apres is None:
        sens = "modifiée"
    else:
        sens = "renforcée" if apres > avant else "allégée" if apres < avant else "prix d'achat modifié"
    if l["liquidites"]:
        sens = {"renforcée": "en hausse", "allégée": "en baisse"}.get(sens, sens)
    if masquer:
        return sens
    details = [] if avant == apres else [f"quantité {_quantite(avant)} → {_quantite(apres)}"]
    if not l["liquidites"] and l["prix_achat_avant"] != l["prix_achat_apres"]:
        details.append(f"prix d'achat {_prix(l['prix_achat_avant'])} → {_prix(l['prix_achat_apres'])}")
    return f"{sens} ({', '.join(details)})" if details else sens


def _section_evolution(comparaison: dict | None, masquer: bool) -> list[str]:
    md = ["## 3. Évolution depuis le mercredi précédent", ""]
    c = comparaison or {}
    precedent = c.get("precedent")
    if not precedent:
        return [*md, "Pas de rapport comparable, au plus tard du mercredi précédent.", ""]
    variation = _pct(c["variation_pct"], 2, signe=True)
    md += [f"- **Rapport comparé** : {str(precedent['moment']).replace('T', ' à ')}",
           "- **Variation de la valeur totale** : " + (variation if masquer else f"{_eur(c['variation_eur'], signe=True)} ({variation})")
           + ", achats, ventes et versements compris : ce n'est pas une performance"]
    if c["lignes"] is None:
        return [*md, "- **Lignes et alertes** : non comparables, le fichier de ce rapport n'est plus disponible", ""]
    ajoutees, retirees, modifiees = (c["lignes"][k] for k in ("ajoutees", "retirees", "modifiees"))
    md.append("- **Lignes ajoutées** : " + (", ".join(_designation(l, masquer) for l in ajoutees) or "aucune"))
    md.append("- **Lignes retirées** : " + (", ".join(_designation(l, masquer) for l in retirees) or "aucune"))
    md.append("- **Lignes modifiées** :" + ("" if modifiees else " aucune"))
    md += [f"  - {_designation(l, masquer)} : {_changement(l, masquer)}" for l in modifiees]
    for titre, cle in (("Alertes nouvelles", "nouvelles"), ("Alertes résolues", "resolues")):
        liste = (c["alertes"] or {}).get(cle) or []
        md.append(f"- **{titre}** :" + ("" if liste else " aucune"))
        md += [f"  - {_texte_alerte(a, masquer)}" for a in liste]
    return [*md, ""]


def _section_positions(lignes: list[dict], notes: dict | None, masquer: bool, jour: str) -> list[str]:
    md = ["## 4. Positions", ""]
    lignes = sorted(lignes, key=lambda l: -(l["poids_pct"] or 0.0))
    communes = [[_classement(l, c, masquer) for c in ("type", "secteur", "zone_geo")] for l in lignes]
    if masquer:
        md += _table(["Ticker", "Poids", "Performance", "Date du cours", "Type", "Secteur", "Zone"],
                     [[l["ticker"], _pct(l["poids_pct"]), _pct(l["performance_pct"], 2, True), l.get("date_cours") or ABSENT, *c]
                      for l, c in zip(lignes, communes)])
        return [*md, "Les notes de chaque ligne (thèse, condition de sortie, date de révision) sont retirées de cette version.", ""]
    md += _table(["Ticker", "Nom", "Quantité", "Prix d'achat", "Dernier cours", "Date du cours", "Valeur", "Poids", "Plus-value",
                  "Performance", "Type", "Secteur", "Zone"],
                 [[l["ticker"], l["nom"], *([ABSENT] * 3 if l["liquidites"] else
                                            [_quantite(l.get("quantite")), _prix(l["prix_achat"]), _prix(l.get("prix_actuel"))]),
                   l.get("date_cours") or ABSENT, _eur(l.get("valeur")), _pct(l["poids_pct"]), _eur(l["plus_value"], signe=True),
                   _pct(l["performance_pct"], 2, True), *c] for l, c in zip(lignes, communes)])
    for l in lignes:
        if l["lots"] > 1 and not l["liquidites"]:
            sans = l["lots_sans_prix"]
            md += [f"{l['ticker']} : {l['lots']} lots réunis" + (f", dont {sans} sans prix d'achat, exclus de la plus-value." if sans else
                   ", prix d'achat moyen."), ""]

    md += ["### Thèse et condition de sortie", ""]
    if notes is None:
        return [*md, "Le fichier des notes est illisible : thèses inconnues, ne pas les supposer.", ""]
    sans_note = []
    for l in (l for l in lignes if not l["liquidites"]):
        note = notes.get(l["ticker"]) or {}
        these, sortie, revision = (_une_ligne(note.get(c)) for c in ("these", "condition_sortie", "date_revision"))
        if not (these or sortie or revision):
            sans_note.append(l["ticker"])
            continue
        md += [f"- **{_designation(l, False)}**", f"  - Thèse : {these or 'non écrite'}", f"  - Condition de sortie : {sortie or 'non écrite'}"]
        if revision:
            md.append(f"  - À réviser le : {revision}" + (" (date dépassée)" if revision < jour else ""))
    if sans_note:
        md.append(f"- Sans note : {', '.join(sans_note)}. Raisons d'achat et conditions de sortie inconnues, ne pas les supposer.")
    return [*md, ""]


def _section_repartition(data: dict, lignes: list[dict], masquer: bool) -> list[str]:
    positions, total = data["positions"], dl._num(data["metriques_globales"].get("valeur_totale"))
    core = dl.calculer_core_satellite(positions, total)
    top3, top5 = dl.calculer_top_concentrations(positions, total)
    ecart = core["ecart_points"]
    detenus = sorted(config.CORE_TICKERS - set(core["non_detenus"]))
    md = ["## 5. Répartition et cible Core", "",
          "Le Core regroupe les lignes désignées comme socle du portefeuille, avec une cible en % de la valeur totale.", "",
          "- **Lignes Core** : aucune désignée, donc aucune cible" if not config.CORE_TICKERS else f"- **Lignes Core** : {', '.join(detenus) or 'aucune détenue'}"
          + (f" ; prévues mais non détenues : {', '.join(core['non_detenus'])}" if core["non_detenus"] else ""),
          *([f"- **Part Core** : {_pct(core['pct_core'])}, cible {_nb(core['cible_min'], 0)} à {_nb(core['cible_max'], 0)} % : "
             + (ABSENT if ecart is None else "dans la cible" if not ecart else
                f"{_nb(abs(ecart), 1)} points {'sous' if ecart < 0 else 'au-dessus de'} la cible")] if config.CORE_TICKERS else []),
          f"- **Concentration (hors liquidités)** : première ligne {_pct(dl.calculer_poids_max(positions, total))}, "
          f"3 premières {_pct(top3)}, 5 premières {_pct(top5)}", ""]
    for titre, entete, cle in (("Par type", "Type", "type"), ("Par secteur", "Secteur", "secteur"),
                               ("Par zone géographique", "Zone", "zone_geo")):
        sommes: dict[str, float] = {}
        for p in positions:
            nom = _classement(p, cle, masquer)
            sommes[nom] = sommes.get(nom, 0.0) + (dl._num(p.get("valeur")) or 0.0)
        md += [f"### {titre}", ""]
        md += _table([entete, "Poids", *([] if masquer else ["Valeur"])],
                     [[nom, _pct(v / total * 100 if total else None), *([] if masquer else [_eur(v)])]
                      for nom, v in sorted(sommes.items(), key=lambda x: -x[1])])
    return md


def comparer_a_l_indice(data: dict) -> dict | None:
    """Performance et baisse maximale de la courbe reconstituée, de l'indice, et de l'indice tenu avec la même part de
    liquidités, entre les mêmes dates (premier et dernier jour où tous sont connus). None sans indice."""
    courbe = data.get("courbe_nav") or {}
    dates, indice, egale = courbe.get("dates") or [], courbe.get("benchmark") or {}, dl.indice_exposition_egale(data)
    series = [courbe.get("valeurs"), indice.get("valeurs"), (egale or {}).get("valeurs")]
    if egale is None or any(not isinstance(s, list) or len(s) != len(dates) for s in series):
        return None
    rangees: list[tuple] = list(zip(dates, *series))
    points = [r for r in rangees if all((dl._num(v) or 0) > 0 for v in r[1:])]
    if len(points) < 2:
        return None

    def mesures(valeurs) -> dict:
        haut, baisse = valeurs[0], 0.0
        for v in valeurs:
            haut = max(haut, v)
            baisse = min(baisse, v / haut - 1)
        return {"performance_pct": (valeurs[-1] / valeurs[0] - 1) * 100, "baisse_max_pct": baisse * 100}

    jours, *colonnes = zip(*points)
    return {"debut": jours[0], "fin": jours[-1], "indice": indice.get("nom") or "indice", "part_investie_pct": egale["part_investie_pct"],
            **{cle: mesures(v) for cle, v in zip(("portefeuille", "indice_seul", "indice_exposition_egale"), colonnes)}}


def _section_risque(data: dict, lignes: list[dict], masquer: bool) -> list[str]:
    mg, m, r = data["metriques_globales"], data.get("methodologie") or {}, dl.calculer_profil_risque(data)
    total, var = dl._num(mg.get("valeur_totale")), r["var95"]
    couverture = r["beta_couverture_pct"]
    benchmark = m.get("benchmark") or (data.get("courbe_nav") or {}).get("benchmark", {}).get("nom") or ABSENT
    # Ligne relue par data_loader._RE_VAR_MD : libellé à garder, et aucun autre pourcentage avant la valeur
    ligne_var = (f"- **VaR 95% Portefeuille Global** : {_pct(var, 2)} *(VaR historique sur 1 jour : perte qui n'est pas dépassée "
                 "19 jours sur 20 ; diversification et liquidités comprises)*")
    if not masquer and var is not None and total:
        ligne_var += f", soit {_eur(total * var / 100, 0)}"
    md = ["## 6. Risque", "", f"*Benchmark utilisé : {benchmark} (ETF {config.BENCHMARK_INDICE})*", "",
          f"Période d'analyse : {_periode(m.get('periode_analyse'))}"
          + (f" ({m['observations_analyse']} jours de cours)" if m.get("observations_analyse") else "")
          + ". Les poids actuels sont appliqués aux cours passés.", "",
          "### Portefeuille", "",
          f"- **Volatilité annualisée** : {_pct(r['volatilite'])}", ligne_var,
          f"- **Baisse maximale** : {_pct(r['max_drawdown'])} (plus forte chute depuis un plus haut, sur la période)",
          f"- **Bêta investi** : {_nb(r['beta'])} (lignes investies seulement" + (
              f" ; {_pct(couverture)} de leur valeur couverte)" if couverture is not None and couverture < 100 else ")"),
          f"- **Bêta total** : {_nb(r['beta_total'])} (liquidités comptées à 0). Un bêta de 1 suit l'indice.",
          f"- **Ratio de Sharpe** : {_nb(r['sharpe'])} (peu fiable sur un an, voir section {_numero_limites(data)})",
          f"- **Corrélation moyenne entre les lignes** : {_nb(r['correlation'])}", "",
          "### Comparaison à l'indice", ""]
    c = comparer_a_l_indice(data)
    if c is None:
        md += ["Indisponible dans ce rapport.", ""]
    else:
        reference = c["portefeuille"]["performance_pct"]
        md += [f"Du {c['debut']} au {c['fin']}. Courbe reconstituée : ce n'est pas la performance réelle du portefeuille"
               + (" (voir section 9)." if _performance_reelle(data) else "."), ""]
        md += _table(["Courbe", "Performance", "Écart du portefeuille", "Baisse maximale"],
                     [[nom, _pct(c[cle]["performance_pct"], 1, True),
                       ABSENT if cle == "portefeuille" else _nb(reference - c[cle]["performance_pct"], 1, " points", True),
                       _pct(c[cle]["baisse_max_pct"])]
                      for nom, cle in (("Portefeuille reconstitué", "portefeuille"), (f"Indice seul ({c['indice']})", "indice_seul"),
                                       (f"Indice à exposition égale ({_pct(c['part_investie_pct'])} investis)", "indice_exposition_egale"))])
        md += ["À exposition égale, l'indice est tenu avec la même part de liquidités que le portefeuille : l'écart vient alors du choix des lignes, "
               "pas des liquidités.", ""]

    s = dl.seuils_alerte(data)
    md += ["### Par ligne", ""]
    md += _table(["Ticker", "Volatilité", "Bêta", "Corrélation à l'indice", "VaR 95 % 1 jour", "Baisse maximale", "Écart à la MM50", "Sharpe"],
                 [[l["ticker"], _pct(l.get("volatilite_pct")), _nb(l.get("beta")), _nb(l.get("correlation")), _pct(l.get("var95_pct"), 2),
                   _pct(l.get("max_drawdown")), _pct(l.get("surchauffe"), 1, True)
                   + (" 🔴" if (dl._num(l.get("surchauffe")) or 0) > s["surchauffe_pct"] else ""), _nb(l.get("sharpe"))]
                  for l in lignes if not l["liquidites"]])

    paires = sorted(al.paires_correlees(data.get("matrice_correlation"), al.lignes_detenues(data["positions"])), key=lambda x: -x[2])
    md += ["### Paires les plus corrélées", ""]
    if not paires:
        return [*md, "Corrélations indisponibles.", ""]
    forte = s["correlation_forte"]
    redondantes = sum(p[2] > forte for p in paires)
    md += [f"{redondantes or 'Aucune'} paire{'s' if redondantes > 1 else ''} au-delà de {al._seuil(forte)}, seuil de redondance, sur "
           f"{len(paires)}. Une paire redondante diversifie peu.", ""]
    md += _table(["Ligne", "Ligne", "Corrélation", "Redondante"],
                 [[a, b, _nb(v), "oui" if v > forte else "non"] for a, b, v in paires[:max(NB_PAIRES, redondantes)]])
    return md


def _scenarios_de_choc(data: dict, masquer: bool) -> list[str]:
    """Suite de la section 6. Le scénario libre, saisi à l'écran, n'y est pas."""
    s = scenarios_de_choc(data)
    md = ["### Scénarios de choc", ""]
    if s is None:
        return [*md, "Indisponibles dans ce rapport.", ""]
    m, total = s["marche"], data["metriques_globales"]["valeur_totale"]
    cas = [(f"Marché {_pct(m['choc_pct'], 0, True)}, transmis par le bêta de chaque ligne", m),
           *((f"{' + '.join(map(config.libelle, r['secteurs']))} {_pct(r['choc_pct'], 0, True)}, sans contagion aux autres lignes", r) for r in s["banque"])]
    md += ["Choc immédiat appliqué aux positions du rapport, liquidités inchangées. Effet en % de la valeur totale.", ""]
    md += _table(["Scénario", "Effet"] + ([] if masquer else ["Montant"]),
                 [[nom, _pct(r["effet_pct"], 1, True)] + ([] if masquer else [_eur(r["effet_eur"], 0, True)]) for nom, r in cas])
    if m["lignes"]:
        md += [f"Détail du scénario de marché ({_pct(m['choc_pct'], 0, True)}) :", ""]
        md += _table(["Ticker", "Bêta", "Variation de la ligne", "Effet sur le total"] + ([] if masquer else ["Montant"]),
                     [[l["ticker"], _nb(l["beta"]), _pct(l["choc_pct"], 1, True),
                       _nb(None if l["effet_eur"] is None else l["effet_eur"] / total * 100, 2, " points", True)]
                      + ([] if masquer else [_eur(l["effet_eur"], 0, True)]) for l in m["lignes"]])
    if m["gains_beta_negatif_eur"] > 0:
        md += [f"- **Bêta négatif** : certaines lignes gagnent dans ce calcul, ce qui est peu sûr en crise. Sans ces gains : {_pct(m['effet_sans_gains_pct'], 1, True)}."]
    if m["non_couvertes"]:
        md += [f"- **⚠️ Effet inconnu**, hors du total : {', '.join(m['non_couvertes'])}. Calcul fait sur {_pct(m['part_couverte_pct'])} des placements."]
    return [*md, "- **Limite** : un bêta calculé sur un an peut sous-estimer une crise. Les banques contenues dans les ETF ne sont pas comptées.", ""]


def _rejeu_2022(data: dict, masquer: bool) -> list[str]:
    r = data.get("rejeu_2022")
    md = ["### Rejeu de 2022", ""]
    if not isinstance(r, dict) or not isinstance(r.get("lignes"), list):
        return [*md, "Indisponible dans ce rapport.", ""]
    b = r.get("baisse_max") or {}

    def montant(v) -> str:
        return "" if masquer or dl._num(v) is None else f", soit {_eur(v, 0, True)}"

    md += [f"Positions actuelles gardées sans rien changer du {r['debut']} au {r['fin']}, dividendes réinvestis, liquidités constantes. Ce n'est pas "
           "la performance réelle du portefeuille en 2022.", "",
           f"- **Sur l'année** : {_pct(r.get('effet_pct'), 1, True)}{montant(r.get('effet_eur'))}",
           f"- **Baisse maximale** : {_pct(b.get('pct'))}{montant(b.get('eur'))}" + (f" (du {b['pic']} au {b['creux']})" if dl._num(b.get("pct")) else ""),
           f"- **Simulé par un indice de substitution** : {_pct(r.get('part_substituts_pct'))} de la valeur totale, pour des ETF qui n'existaient pas encore"]
    exclues = [l["ticker"] for l in r["lignes"] if l["statut"] == "absent"]
    if exclues:
        md.append(f"- **⚠️ Exclu du calcul** : {', '.join(exclues)}, {_pct(r.get('part_exclue_pct'))} de la valeur totale, sans cours en 2022 ni substitut. "
                  "Les pourcentages portent sur le reste.")
    if not r["lignes"]:
        return [*md, ""]
    sources = {"reel": "ses propres cours", "absent": "aucun, ligne exclue"}
    return [*md, "", *_table(["Ticker", "Cours utilisés", "Variation en 2022", "Baisse maximale"] + ([] if masquer else ["Montant"]), [
        [l["ticker"], sources.get(l["statut"]) or f"{l['substitut']['nom']} ({l['substitut']['ticker']})", _pct(l["variation_pct"], 1, True),
         _pct(l["baisse_max_pct"])] + ([] if masquer else [_eur(l["effet_eur"], 0, True)]) for l in r["lignes"]])]


def _section_dividendes(data: dict, masquer: bool) -> list[str]:
    d = data.get("dividendes")
    md = ["## 7. Dividendes", ""]
    if not isinstance(d, dict) or not d.get("lignes"):
        return [*md, "Indisponibles dans ce rapport.", ""]
    md += [f"- **Rendement du portefeuille** : {_pct(d.get('rendement_portefeuille_pct'), 2)} de la valeur totale par an, avant impôt"]
    if not masquer:
        md.append(f"- **Revenu annuel** : {_eur(d.get('revenu_annuel_eur'))}")
    md += [f"- **Couverture** : versements connus pour {_pct(d.get('couverture_pct'))} de la valeur investie", "",
           "Versements des 12 derniers mois, supposés se répéter à l'identique. « Indisponible » n'est pas zéro.", ""]
    entetes = ["Ticker", "Statut", "Versements", "Dernier versement", "Rendement actuel", "Rendement sur prix d'achat"]
    rangees = [[l["ticker"], _STATUTS_DIVIDENDES.get(l.get("statut"), ABSENT), _nb(l.get("nb_versements_12m"), 0),
                l.get("dernier_versement") or ABSENT, _pct(l.get("rendement_courant_pct"), 2), _pct(l.get("yoc_pct"), 2)]
               + ([] if masquer else [_prix(l.get("dividende_12m_par_action")), _eur(l.get("revenu_annuel_eur"))]) for l in d["lignes"]]
    return md + _table(entetes + ([] if masquer else ["Par action", "Revenu annuel"]), rangees)


def _section_monte_carlo(data: dict, masquer: bool) -> list[str]:
    mc = data.get("monte_carlo")
    md = ["## 8. Simulation de Monte Carlo (hypothèses, pas des prévisions)", ""]
    scenarios = mc.get("scenarios") if isinstance(mc, dict) else None
    if not isinstance(mc, dict) or not scenarios:
        erreur = "" if masquer or not isinstance(mc, dict) or not mc.get("erreur") else f" : {_une_ligne(mc['erreur'])}"
        return [*md, f"Simulation indisponible dans ce rapport{erreur}.", ""]
    par = mc.get("parametres") or {}
    depart = dl._num(par.get("valeur_initiale")) or dl._num(data["metriques_globales"].get("valeur_totale"))

    def fin(s: dict, cle: str) -> float | None:
        return dl._num((s.get(cle) or [None])[-1])

    def variation(s: dict, cle: str) -> str:
        v = fin(s, cle)
        return _pct((v / depart - 1) * 100 if v is not None and depart else None, 1, True)

    def proba(s: dict, cle: str) -> str:
        return _pct((s.get("probabilites") or {}).get(cle))

    nouvelle = all("rendement_total_pct" in s for s in scenarios)  # avant le 24/12/2026 : rendement imposé aussi aux liquidités
    rangees = [["Rendement annuel imposé aux placements" if nouvelle else "Rendement annuel imposé",
                *(_pct(s.get("rendement_annuel_pct"), 0, True) for s in scenarios)],
               *([["Rendement total obtenu, liquidités comprises", *(_pct(s["rendement_total_pct"], 1, True) for s in scenarios)]] if nouvelle else []),
               ["Variation médiane à 1 an", *(variation(s, "p50") for s in scenarios)],
               ["Fourchette P10 à P90", *(f"{variation(s, 'p10')} à {variation(s, 'p90')}" for s in scenarios)]]
    if not masquer:
        rangees += [["Valeur médiane à 1 an", *(_eur(fin(s, "p50"), 0) for s in scenarios)],
                    ["Valeurs P10 à P90", *(f"{_eur(fin(s, 'p10'), 0)} à {_eur(fin(s, 'p90'), 0)}" for s in scenarios)]]
    seuil = (scenarios[0].get("drawdown") or {}).get("seuil_pct")
    rangees += [["Probabilité de perte à 1 an", *(proba(s, "perte_1an_pct") for s in scenarios)],
                ["Probabilité de perte de plus de 10 %", *(proba(s, "perte_sup_10_pct") for s in scenarios)],
                ["Probabilité de perte de plus de 20 %", *(proba(s, "perte_sup_20_pct") for s in scenarios)],
                ["Perte moyenne des 5 % pires cas", *(proba(s, "perte_moyenne_5_pires_pct") for s in scenarios)],
                [f"Probabilité de baisser de {_pct(seuil, 0)} en cours d'année",
                 *(_pct((s.get("drawdown") or {}).get("proba_sup_seuil_pct")) for s in scenarios)]]
    md += [f"{_nb(par.get('n_simulations'), 0)} trajectoires sur {_nb(par.get('horizon_jours'), 0)} jours de bourse. Risque tiré des cours "
           f"passés ({_periode(par.get('periode_historique'))}, {_nb(par.get('observations_historique'), 0)} jours), "
           "« Régime agité » : seulement de leurs périodes les plus volatiles. Rendements imposés, jamais déduits du passé.", "",
           f"Liquidités ({_pct(100 - par['part_investie_pct'])} du total) : poche à part, à {_pct(par.get('rendement_liquidites_pct'), 1, True)} par an, sans volatilité."
           if nouvelle and dl._num(par.get("part_investie_pct")) is not None else
           "⚠️ Ancienne méthode : le rendement imposé s'applique aussi aux liquidités, ce qui surestime le résultat.", ""]
    return md + _table(["Indicateur", *(str(s.get("nom")) for s in scenarios)], rangees)


def _performance_reelle(data: dict) -> dict | None:
    """Section `performance_reelle` du rapport si elle a pu être calculée."""
    p = data.get("performance_reelle")
    return p if isinstance(p, dict) and not p.get("erreur") and isinstance(p.get("resultat"), dict) else None


def _numero_limites(data: dict) -> int:
    return 10 if isinstance(data.get("performance_reelle"), dict) else 9


def _section_performance_reelle(data: dict, masquer: bool) -> list[str]:
    """Absente sans journal des transactions : le rapport est alors le même qu'avant ce calcul."""
    brute = data.get("performance_reelle")
    if not isinstance(brute, dict):
        return []
    md, p = ["## 9. Performance réelle", ""], _performance_reelle(data)
    if p is None:
        detail = "" if masquer or not brute.get("erreur") else f" {_une_ligne(brute['erreur'])}"
        return [*md, f"Un journal des transactions existe, mais le calcul a échoué.{detail} Ne pas supposer ces chiffres.", ""]
    i, r = p.get("indice") or {}, p["resultat"]
    md += [f"Du {p['debut']} au {p['fin']} ({p['jours']} jours), d'après le journal des transactions : quantités détenues chaque jour, "
           "lignes vendues et liquidités comprises, dividendes et frais comptés, avant impôt. C'est ce que le portefeuille a rapporté, "
           "contrairement à la courbe reconstituée de la section 6.", "",
           "- **TWR** (pondéré par le temps) : neutralise les versements et les retraits, il juge les placements. À comparer à l'indice.",
           "- **TRI** (pondéré par l'argent) : tient compte du montant et de la date des versements, il mesure le rendement obtenu. Celui de "
           "l'indice suppose les mêmes versements, aux mêmes dates.", ""]

    def ecart(cle: str) -> str:
        a, b = dl._num(p.get(cle)), dl._num(i.get(cle))
        return ABSENT if a is None or b is None else _nb(a - b, 1, " points", True)

    mesures = [("TWR sur la période", "twr_pct"), ("TRI sur la période", "tri_pct")]
    if p.get("annualisable"):
        mesures += [("TWR annualisé", "twr_annuel_pct"), ("TRI annualisé", "tri_annuel_pct")]
    md += _table(["Mesure", "Portefeuille", f"Indice ({i.get('nom') or 'indisponible'}, dividendes réinvestis)", "Écart"],
                 [[nom, _pct(p.get(cle), 1, True), _pct(i.get(cle), 1, True), ecart(cle)] for nom, cle in mesures])
    if not p.get("annualisable"):
        md += ["Moins d'un an de suivi : rien n'est annualisé, et aucune conclusion solide n'est possible.", ""]
    md += [f"- **⚠️ Donnée manquante** : {_une_ligne(m)}" for m in p.get("messages") or []]

    parts = [("Gains réalisés (ventes)", r.get("realise")), ("Gains latents", r.get("latent")), ("Dividendes et intérêts", r.get("dividendes")),
             ("Frais isolés, à déduire", r.get("frais_isoles")), ("Résultat total", r.get("total"))]
    apports = dl._num(p.get("apports_nets"))
    md += ["", "### Décomposition du résultat", ""]
    if masquer:
        if not apports or apports <= 0:
            return [*md, "Non calculable en % des apports nets.", ""]
        return [*md, "En % des apports nets (versements moins retraits, positions initiales comprises).", "",
                *(f"- **{nom}** : {_pct(None if v is None else v / apports * 100, 1, nom != 'Frais isolés, à déduire')}" for nom, v in parts), ""]
    md += [f"- **{nom}** : {_eur(v, signe=nom != 'Frais isolés, à déduire')}" for nom, v in parts]
    md += [f"- **Contrôle** : valeur finale {_eur(p.get('valeur_finale'))} − apports nets {_eur(apports)} = résultat total",
           f"- **Frais d'achat et de vente** : {_eur(r.get('frais_transactions'))}, déjà déduits des gains"]
    if dl._num(p.get("gain_avant_suivi")):
        md.append(f"- **Acquis avant le suivi** : {_eur(p['gain_avant_suivi'], signe=True)} de plus-value des positions initiales, comprise dans le "
                  "résultat mais ni dans le TWR ni dans le TRI")
    if dl._num(i.get("valeur_simulee")) is not None:
        md.append(f"- **Mêmes versements dans l'indice** : ils vaudraient {_eur(i['valeur_simulee'])} "
                  f"(portefeuille − indice : {_eur(i.get('ecart_eur'), signe=True)})")
    md += ["", "### Résultat par ligne", ""]
    return md + _table(["Ticker", "Nom", "État", "Réalisé", "Latent", "Dividendes", "Frais isolés", "Résultat"],
                       [[l["ticker"], l.get("nom") or ABSENT, "détenue" if l.get("detenue") else "vendue",
                         _eur(l.get("realise"), signe=True) if l.get("ventes") else "aucune vente", _eur(l.get("latent"), signe=True) if l.get("detenue") else "aucun titre",
                         _eur(l.get("dividendes")), _eur(l.get("frais")), _eur(l.get("resultat"), signe=True)] for l in p.get("lignes") or []])


def _section_limites(data: dict) -> list[str]:
    gains = ("- **Gains réalisés non comptés** : la plus-value porte seulement sur les lignes encore détenues. Ventes passées, "
             "dividendes encaissés et frais sont suivis à part, dans un journal qui n'est pas repris ici ; les impôts ne le sont pas.")
    if _performance_reelle(data):
        gains = ("- **Performance réelle** : elle vaut ce que vaut le journal, saisi à la main ou importé ; une opération oubliée la fausse. Un "
                 "dividende y compte le jour de son versement, pas de son détachement. Les impôts ne sont pas comptés. La plus-value des "
                 "sections 2 et 4 porte seulement sur les lignes encore détenues.")
    return [f"## {_numero_limites(data)}. Limites des calculs", "",
            "- **Courbe reconstituée** : les poids actuels sont appliqués aux cours passés. Volatilité, VaR, baisse maximale, Sharpe et "
            "comparaison à l'indice décrivent le portefeuille d'aujourd'hui, pas ce qu'il a réellement rapporté.",
            "- **Biais de sélection** : des lignes gardées parce qu'elles ont monté embellissent cette courbe.",
            "- **Ratio de Sharpe** : peu fiable sur un an de cours, son incertitude est d'environ ±1. Ne pas en tirer de conclusion.",
            "- **Scénarios de choc et rejeu de 2022** : ils décrivent un choc donné, pas sa probabilité. Une autre crise frapperait d'autres lignes.",
            "- **Monte Carlo** : le rendement de chaque scénario est imposé. Les probabilités dépendent de cette hypothèse, ce ne sont "
            "pas des prévisions.",
            "- **Cryptos exclues** : suivies à part, elles ne figurent dans aucun chiffre de ce rapport, pas même la valeur totale.",
            gains,
            "- **VaR, volatilité et corrélations** : mesurées sur un passé récent, elles peuvent sous-estimer une crise.",
            "- **Cours** : ajustés des dividendes, issus de Yahoo Finance ; ils peuvent dater de la veille ou plus (voir leur date).",
            "- **Secteurs et zones** : saisis à la main, un seul par ligne ; le contenu des ETF n'est pas détaillé.", ""]


# --- Assemblage ---------------------------------------------------------------
def construire(data: dict, comparaison: dict | None = None, strategie: str | None = None, notes: dict | None = None,
               masquer: bool = False) -> str:
    """Markdown du rapport. `notes` = None : fichier illisible ({} : aucune note)."""
    lignes = construire_lignes(data)
    jour = (dl.moment_rapport(data) or date.today().isoformat())[:10]
    texte = "\n".join([
        *_entete(data, lignes, masquer), *_section_strategie(strategie, masquer), *_section_synthese(data, lignes, masquer),
        *_section_evolution(comparaison, masquer), *_section_positions(lignes, notes, masquer, jour),
        *_section_repartition(data, lignes, masquer), *_section_risque(data, lignes, masquer),
        *_scenarios_de_choc(data, masquer), *_rejeu_2022(data, masquer),
        *_section_dividendes(data, masquer), *_section_monte_carlo(data, masquer), *_section_performance_reelle(data, masquer),
        *_section_limites(data)])
    if masquer and "€" in texte:  # dernier filet : tous les montants passent par _eur()
        raise RuntimeError("un montant subsiste dans la version sans montants")
    return texte


def rediger(data: dict, historique: list[dict], masquer: bool = False) -> str:
    """Rapport avec la stratégie, les notes et la comparaison du moment. Sans montants, la stratégie et les notes ne sont pas lues."""
    comparaison = cp.comparer_au_precedent(data, historique)
    if masquer:
        return construire(data, comparaison, masquer=True)
    try:
        notes = lire_notes()
    except NotesIllisibles:
        notes = None
    return construire(data, comparaison, lire_strategie(), notes)
