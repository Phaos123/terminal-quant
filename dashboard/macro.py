# -*- coding: utf-8 -*-
"""
Indicateurs macroéconomiques : valeur actuelle, prévision et effet sur les lignes (page Prévision).

Quatre choses distinctes, à ne jamais confondre dans un libellé :
- la valeur ACTUELLE : dernier chiffre publié (chaque jour, mois ou trimestre selon l'indicateur), avec sa période ;
- la PRÉVISION pour `annee_cible`, toujours comparée à la valeur actuelle : chances de baisse, de stabilité et de hausse d'après deux enquêtes
  trimestrielles auprès de prévisionnistes (BCE, et Fed de Philadelphie pour les États-Unis), et chiffre de l'OCDE. Aucune chance n'est
  calculée par l'application quand aucune enquête n'en donne (taux à 10 ans, Chine) ;
- l'effet ATTENDU d'une hausse, d'une baisse (l'inverse) ou d'une stabilité (aucun effet nouveau) sur chaque ligne : lecture économique
  habituelle de son secteur (tables EFFETS et STABLE), écrite à la main. Une opinion raisonnée, pas un calcul ; elle ignore ce qui est
  propre à l'entreprise ;
- l'effet MESURÉ : de combien la ligne a varié en moyenne, semaine par semaine, quand l'indicateur bougeait. Seulement pour ceux qui cotent
  tous les jours (taux, pétrole, change). Un lien passé, pas une cause.

`releve` lit les sources (sans clé) et garde leurs réponses dans un cache : la page l'appelle à son ouverture, sans attendre un nouveau rapport.
Le générateur ne fait que les mesures (`mesurer`, section `macro` du JSON), qui demandent 5 ans de cours. `lecture` assemble le tout.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
import urllib.request
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from dashboard import config
from dashboard import data_loader as dl
from dashboard import risk_module as rm
from dashboard.actualites import _contexte_ssl
from dashboard.io_utils import ecrire_atomique

log = logging.getLogger("dashboard.macro")

DELAI_REQUETE_S = 35       # la BCE met souvent 5 à 15 s
DELAI_MAX_S = 45           # pour l'ensemble : au-delà, on affiche ce qui est arrivé
CACHE_MAX = timedelta(hours=6)
SEMAINES_MIN = 52          # avant, aucun effet mesuré
T_NET = 2.0                # en dessous, le lien passé ne se distingue pas du hasard
REPONSES_MIN = 10          # une enquête à moins de réponses n'est pas utilisée
OCDE = "https://sdmx.oecd.org/public/rest"
BCE = "https://data-api.ecb.europa.eu/service/data"
EUROSTAT = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
BUNDESBANK = "https://api.statistiken.bundesbank.de/rest/data/BBSIS/D.I.ZST.ZI.EUR.S1311.B.A604.{}.R.A.A._Z._Z.A"
FED = ("https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/historical-data/prob.xlsx")
# Tranches de croissance de l'enquête américaine, dans l'ordre des colonnes, pour chacune des quatre années
TRANCHES_FED = [(15.95, None), (9.95, 15.95), (6.95, 9.95), (3.95, 6.95), (2.45, 3.95), (1.45, 2.45), (-0.05, 1.45), (-3.05, -0.05),
                (-6.05, -3.05), (-12.05, -6.05), (None, -12.05)]

# serie : zone et mesure de l'OCDE. marge : écart avec la valeur actuelle sous lequel l'indicateur est dit stable (en % si `relatif`).
# enquete : sujet dans l'enquête de la BCE. marche : cours quotidien servant à mesurer l'effet, pour une hausse de `choc` (en points,
# ou en % si `relatif`). ocde_nom : ce que l'OCDE prévoit, si ce n'est pas exactement l'indicateur ; ocde_note : précaution à afficher.
# L'OCDE ne prévoit pas les changes (elle garde le dernier cours connu) : l'euro / dollar n'a donc pas de `serie`.
INDICATEURS: list[dict] = [
    {"id": "taux_courts", "nom": "Taux de la BCE", "serie": ("EA17", "IRS"), "ocde_nom": "taux à 3 mois, qui le suivent de près",
     "enquete": ("ASSU", "IR"), "unite": " %", "decimales": 2, "marge": 0.25,
     "marche": {"nom": "Emprunt allemand à 1 an", "source": "R01XX", "choc": 0.5},
     "aide": "Taux de dépôt fixé par la BCE : il commande le coût du crédit à court terme."},
    {"id": "taux_longs", "nom": "Taux à 10 ans, zone euro", "serie": ("EA17", "IRL"), "unite": " %", "decimales": 1, "marge": 0.25,
     "marche": {"nom": "Emprunt allemand à 10 ans", "source": "R10XX", "choc": 0.5},
     "aide": "Ce que paient les États pour emprunter à 10 ans. Plus il monte, moins les bénéfices lointains valent cher aujourd'hui."},
    {"id": "inflation", "nom": "Inflation, zone euro", "serie": ("EA17", "CPIH_YTYPCT"), "enquete": ("HICP", None), "unite": " %", "decimales": 1,
     "marge": 0.25, "aide": "Hausse des prix sur un an. La BCE vise 2 %."},
    {"id": "croissance_euro", "nom": "Croissance, zone euro", "serie": ("EA17", "GDPV_ANNPCT"), "enquete": ("RGDP", None), "unite": " %",
     "decimales": 1, "marge": 0.25, "aide": "Hausse du PIB sur un an, inflation déduite."},
    {"id": "croissance_us", "nom": "Croissance, États-Unis", "serie": ("USA", "GDPV_ANNPCT"), "unite": " %", "decimales": 1, "marge": 0.25,
     "aide": "Hausse du PIB sur un an, inflation déduite."},
    {"id": "croissance_chine", "nom": "Croissance, Chine", "serie": ("CHN", "GDPV_ANNPCT"), "unite": " %", "decimales": 1, "marge": 0.25,
     "aide": "Hausse du PIB sur un an, inflation déduite."},
    {"id": "petrole", "nom": "Pétrole Brent", "serie": ("W", "WPBRENT"), "ocde_note": "C'est une hypothèse tirée des marchés, plus qu'une prévision.",
     "enquete": ("ASSU", "OIL"), "unite": " $", "decimales": 0, "marge": 5.0, "relatif": True,
     "marche": {"nom": "Brent", "source": "BZ=F", "choc": 10.0}, "aide": "Prix du baril de référence en Europe."},
    {"id": "euro_dollar", "nom": "Euro / dollar", "enquete": ("ASSU", "USD"), "unite": " $", "decimales": 2, "marge": 2.0, "relatif": True,
     "marche": {"nom": "Euro / dollar", "source": "EURUSD=X", "choc": 5.0}, "aide": "Une hausse veut dire que l'euro s'apprécie."},
]
NOMS_SOURCES = {"ocde": "prévisions de l'OCDE", "enquete_bce": "enquête de la BCE", "enquete_fed": "enquête de la Fed de Philadelphie",
                "taux_bce": "taux de la BCE", "taux_longs": "taux à 10 ans (Eurostat)", "inflation": "inflation (Eurostat)", "pib": "croissance (OCDE)"}

# Effet attendu d'une HAUSSE de l'indicateur, par secteur : de -2 (freine nettement) à +2 (aide nettement), et pourquoi ; puis pourquoi une
# BAISSE fait l'inverse, avec la même force. Secteur absent : peu sensible. « Monde » et « Marches_Emergents » (zones) l'emportent sur le secteur des ETF multisectoriels.
EFFETS: dict[str, dict[str, tuple[int, str, str]]] = {
    "taux_courts": {
        "Immobilier": (-2, "Emprunts plus chers, pour les sociétés foncières comme pour les acheteurs.",
                       "Emprunts moins chers, pour les sociétés foncières comme pour les acheteurs."),
        "Technologie": (-1, "Actions chères : leur prix supporte mal des taux plus hauts.",
                        "Des taux plus bas rendent plus supportable le prix élevé de ces actions."),
        "Telecoms": (-1, "Secteur endetté : les emprunts à renouveler coûtent plus cher.",
                     "Secteur endetté : les emprunts à renouveler coûtent moins cher."),
        "Services_Publics": (-1, "Réseaux et centrales sont financés par des emprunts, qui coûtent plus cher.",
                             "Réseaux et centrales sont financés par des emprunts, qui coûtent moins cher."),
        "Consommation_Discretionnaire": (-1, "Crédit plus cher : les ménages reportent voitures et gros achats.",
                                         "Crédit moins cher : les ménages se décident pour une voiture ou un gros achat."),
        "Banque": (2, "L'écart entre crédits et dépôts rapporte davantage, tant que les emprunteurs remboursent.",
                   "L'écart entre crédits et dépôts se resserre : les banques gagnent moins sur chaque crédit."),
        "Services_Financiers": (2, "La trésorerie des clients, placée à court terme, rapporte davantage.",
                                "La trésorerie des clients, placée à court terme, rapporte moins."),
        "Assurance": (1, "La trésorerie et les nouveaux placements rapportent davantage.",
                      "La trésorerie et les nouveaux placements rapportent moins."),
        "Luxe": (-1, "Actions chères : leur prix supporte mal des taux plus hauts.",
                 "Des taux plus bas rendent plus supportable le prix élevé de ces actions."),
        "Industrie": (-1, "Crédit plus cher : des clients reportent leurs investissements.",
                      "Crédit moins cher : des clients relancent leurs investissements."),
        "Ressources_Base": (-1, "La construction et l'industrie, qui achètent les métaux, ralentissent.",
                            "La construction et l'industrie, qui achètent les métaux, repartent."),
        "Multi_Sectoriel": (-1, "Crédit plus cher et concurrence des placements sans risque.",
                            "Crédit moins cher, et placements sans risque moins attirants."),
        "Monde": (-1, "Crédit plus cher et concurrence des placements sans risque.",
                  "Crédit moins cher, et placements sans risque moins attirants."),
    },
    "taux_longs": {
        "Technologie": (-2, "Une grande part des bénéfices attendus est lointaine : elle vaut moins.",
                        "Une grande part des bénéfices attendus est lointaine : elle vaut davantage."),
        "Immobilier": (-2, "Les immeubles valent moins, et leurs loyers sont concurrencés par les obligations.",
                       "Les immeubles valent davantage, et leurs loyers sont plus recherchés que les obligations."),
        "Services_Publics": (-2, "Secteur endetté, acheté pour ses dividendes, que les obligations concurrencent.",
                             "Secteur endetté, acheté pour ses dividendes, que les obligations concurrencent moins."),
        "Telecoms": (-1, "Dette plus chère, et dividendes concurrencés par les obligations.",
                     "Dette moins chère, et dividendes moins concurrencés par les obligations."),
        "Consommation_Discretionnaire": (-1, "Crédits longs plus chers pour les ménages.",
                                         "Crédits longs moins chers pour les ménages."),
        "Etats_Unis": (-1, "Les obligations concurrencent les actions, surtout les valeurs de croissance.",
                       "Les obligations concurrencent moins les actions, surtout les valeurs de croissance."),
        "Assurance": (2, "Les primes sont placées en obligations, qui rapportent davantage.",
                      "Les primes sont placées en obligations, qui rapportent moins."),
        "Banque": (1, "Les crédits longs rapportent davantage.",
                   "Les nouveaux crédits longs rapportent moins."),
        "Services_Financiers": (1, "Les placements rapportent davantage, mais les clients achètent moins d'actions.",
                                "Les placements rapportent moins, même si les clients reviennent vers les actions."),
        "Luxe": (-1, "Actions chères : leurs bénéfices lointains valent moins.",
                 "Actions chères : leurs bénéfices lointains valent davantage."),
        "Industrie": (-1, "Investissements plus chers à financer, et bénéfices lointains qui valent moins.",
                      "Investissements moins chers à financer, et bénéfices lointains qui valent davantage."),
        "Sante": (-1, "Secteur défensif, concurrencé par des obligations mieux rémunérées.",
                  "Secteur défensif, plus recherché quand les obligations rapportent moins."),
        "Defense": (-1, "Actions chères, et États qui empruntent plus cher pour s'équiper.",
                    "Actions chères mieux soutenues, et États qui empruntent moins cher pour s'équiper."),
        "Multi_Sectoriel": (-1, "Les obligations concurrencent les actions.",
                            "Les obligations concurrencent moins les actions."),
        "Monde": (-1, "Les obligations concurrencent les actions, surtout les valeurs de croissance.",
                  "Les obligations concurrencent moins les actions, surtout les valeurs de croissance."),
        "Marches_Emergents": (-1, "Les capitaux reviennent vers les obligations des pays développés.",
                              "Les capitaux cherchent du rendement hors des pays développés."),
    },
    "inflation": {
        "Immobilier": (1, "Beaucoup de loyers suivent les prix.",
                       "Les loyers qui suivent les prix augmentent moins vite."),
        "Technologie": (-1, "Banques centrales plus strictes, ce que supportent mal des actions chères.",
                        "Banques centrales plus souples, ce qui soutient des actions chères."),
        "Telecoms": (-1, "Salaires et énergie plus chers, alors que la concurrence retient le prix des abonnements.",
                     "Les coûts ralentissent, alors que les abonnements sont déjà signés."),
        "Services_Publics": (-1, "Tarifs souvent encadrés, relevés après la hausse des coûts.",
                             "Les coûts ralentissent, alors que les tarifs ont déjà été relevés."),
        "Consommation_Discretionnaire": (-1, "Les ménages gardent leur budget pour l'essentiel.",
                                         "Les ménages retrouvent du budget pour les achats non essentiels."),
        "Energie": (1, "Les prix de l'énergie sont souvent la cause de l'inflation : les ventes suivent.",
                    "Une inflation qui ralentit va souvent avec une énergie moins chère : les ventes suivent."),
        "Ressources_Base": (1, "Les prix des matières premières montent souvent en même temps.",
                            "Les prix des matières premières ralentissent souvent en même temps."),
        "Assurance": (-2, "Les sinistres coûtent plus cher avant que les primes ne soient relevées.",
                      "Les sinistres coûtent moins cher que prévu, alors que les primes ont déjà été relevées."),
        "Consommation_Base": (-1, "Marges faibles : les coûts montent avant les prix en rayon.",
                              "Les coûts ralentissent avant les prix en rayon : les marges respirent."),
        "Industrie": (-1, "Salaires et composants plus chers, répercutés avec retard.",
                      "Salaires et composants augmentent moins vite que les prix de vente déjà signés."),
        "Sante": (-1, "Coûts en hausse, alors que le prix des médicaments est encadré.",
                  "Les coûts ralentissent, alors que le prix des médicaments est encadré."),
        "Defense": (-1, "Contrats longs, dont le prix est en partie fixé d'avance.",
                    "Contrats longs au prix en partie fixé d'avance : des coûts plus sages améliorent la marge."),
        "Multi_Sectoriel": (-1, "Marges sous pression et banques centrales plus strictes.",
                            "Marges soulagées et banques centrales plus souples."),
        "Monde": (-1, "Marges sous pression et banques centrales plus strictes.",
                  "Marges soulagées et banques centrales plus souples."),
    },
    "croissance_euro": {
        "Consommation_Discretionnaire": (2, "Des ménages plus confiants achètent davantage de voitures, de vêtements et de loisirs.",
                                         "Des ménages plus prudents reportent voitures, vêtements et loisirs."),
        "Technologie": (1, "Les entreprises achètent davantage d'équipements et de logiciels.",
                        "Les entreprises reportent leurs achats d'équipements et de logiciels."),
        "Immobilier": (1, "Moins de bureaux et de commerces vides.",
                       "Plus de bureaux et de commerces vides."),
        "Banque": (2, "Plus de crédits, moins d'impayés.",
                   "Moins de crédits, plus d'impayés."),
        "Industrie": (2, "Les entreprises et les États investissent davantage.",
                      "Les entreprises et les États reportent leurs investissements."),
        "Assurance": (1, "Plus de biens et d'activités à assurer.",
                      "Moins de biens et d'activités à assurer."),
        "Services_Financiers": (1, "Des ménages plus confiants investissent davantage.",
                                "Des ménages plus prudents investissent moins."),
        "Luxe": (1, "Consommation et tourisme en Europe.",
                 "Consommation et tourisme en Europe ralentissent."),
        "Energie": (1, "Demande de carburants et d'électricité.",
                    "Moins de demande de carburants et d'électricité."),
        "Ressources_Base": (1, "Demande de métaux pour l'industrie et la construction.",
                            "Moins de demande de métaux pour l'industrie et la construction."),
        "Multi_Sectoriel": (1, "Bénéfices plus élevés dans la plupart des secteurs.",
                            "Bénéfices plus faibles dans la plupart des secteurs."),
    },
    "croissance_us": {
        "Technologie": (2, "Les entreprises américaines sont les premiers acheteurs de puces, de machines et de logiciels.",
                        "Les entreprises américaines, premiers acheteurs de puces, de machines et de logiciels, en commandent moins."),
        "Etats_Unis": (2, "Des entreprises qui vendent d'abord dans leur pays.",
                       "Des entreprises qui vendent d'abord dans leur pays : leurs bénéfices ralentissent."),
        "Consommation_Discretionnaire": (1, "Un grand marché pour l'automobile et les loisirs.",
                                         "Un grand marché pour l'automobile et les loisirs ralentit."),
        "Luxe": (2, "Un des premiers marchés du luxe.",
                 "Un des premiers marchés du luxe achète moins."),
        "Industrie": (2, "Grands chantiers, centres de données et usines : un marché majeur.",
                      "Grands chantiers, centres de données et usines sont reportés sur un marché majeur."),
        "Monde": (2, "Les États-Unis pèsent environ 70 % de l'indice mondial.",
                  "Les États-Unis pèsent environ 70 % de l'indice mondial : il ralentit avec eux."),
        "Banque": (1, "Activité de marché et financement des entreprises.",
                   "Moins d'activité de marché et de financement des entreprises."),
        "Assurance": (1, "Un marché important de la réassurance.",
                      "Un marché important de la réassurance ralentit."),
        "Sante": (1, "Le premier marché des laboratoires européens.",
                  "Le premier marché des laboratoires européens ralentit, même si les soins résistent mieux que le reste."),
        "Energie": (1, "Premier consommateur mondial de pétrole.",
                    "Le premier consommateur mondial de pétrole en demande moins."),
        "Ressources_Base": (1, "Demande de métaux.",
                            "Moins de demande de métaux."),
        "Multi_Sectoriel": (1, "Bénéfices plus élevés dans la plupart des secteurs.",
                            "Bénéfices plus faibles dans la plupart des secteurs."),
        "Marches_Emergents": (1, "Leurs exportations vers les États-Unis augmentent.",
                              "Leurs exportations vers les États-Unis diminuent."),
    },
    "croissance_chine": {
        "Technologie": (1, "Un grand marché pour les puces et l'électronique.",
                        "Un grand marché pour les puces et l'électronique ralentit."),
        "Consommation_Discretionnaire": (1, "Le premier marché automobile du monde.",
                                         "Le premier marché automobile du monde ralentit."),
        "Luxe": (2, "Les clients chinois sont parmi les premiers acheteurs du luxe.",
                 "Les clients chinois, parmi les premiers acheteurs du luxe, dépensent moins."),
        "Ressources_Base": (2, "La Chine consomme environ la moitié des métaux industriels du monde.",
                            "La Chine, qui consomme environ la moitié des métaux industriels du monde, en achète moins."),
        "Marches_Emergents": (2, "La Chine est l'un des plus gros poids de l'indice, et achète aux autres pays émergents.",
                              "La Chine est l'un des plus gros poids de l'indice, et achète moins aux autres pays émergents."),
        "Industrie": (1, "Un grand marché pour les équipements industriels.",
                      "Un grand marché pour les équipements industriels ralentit."),
        "Energie": (1, "Premier importateur mondial de pétrole.",
                    "Le premier importateur mondial de pétrole en demande moins."),
        "Multi_Sectoriel": (1, "Exportations vers l'Asie.",
                            "Moins d'exportations vers l'Asie."),
        "Monde": (1, "Exportations vers l'Asie.",
                  "Moins d'exportations vers l'Asie."),
    },
    "petrole": {
        "Consommation_Discretionnaire": (-1, "Le plein coûte plus cher : il reste moins pour les autres achats.",
                                         "Le plein coûte moins cher : il reste plus pour les autres achats."),
        "Energie": (2, "Le prix de vente monte plus vite que les coûts.",
                    "Le prix de vente baisse plus vite que les coûts."),
        "Industrie": (-1, "Transport, énergie et matériaux plus chers.",
                      "Transport, énergie et matériaux moins chers."),
        "Consommation_Base": (-1, "Transport plus cher, et clients qui dépensent moins.",
                              "Transport moins cher, et clients qui gardent plus d'argent pour leurs courses."),
        "Ressources_Base": (-1, "Extraire et fondre les métaux demande beaucoup d'énergie.",
                            "Extraire et fondre les métaux, gourmand en énergie, coûte moins cher."),
        "Multi_Sectoriel": (-1, "Coûts plus élevés pour la plupart des secteurs.",
                            "Coûts plus faibles pour la plupart des secteurs."),
        "Marches_Emergents": (-1, "La Chine, l'Inde, la Corée et Taïwan importent leur pétrole.",
                              "La Chine, l'Inde, la Corée et Taïwan paient moins cher le pétrole qu'ils importent."),
    },
    "euro_dollar": {
        "Etats_Unis": (-2, "Les titres du fonds sont en dollars, qui valent alors moins d'euros.",
                       "Les titres du fonds sont en dollars, qui valent alors plus d'euros."),
        "Technologie": (-1, "Une part importante des ventes est en dollars.",
                        "Les ventes en dollars, une part importante, valent plus d'euros."),
        "Consommation_Discretionnaire": (-1, "Les ventes hors d'Europe valent moins en euros.",
                                         "Les ventes hors d'Europe valent davantage en euros."),
        "Luxe": (-2, "Ventes en dollars et en monnaies asiatiques, fabrication en euros.",
                 "Les ventes en dollars et en monnaies asiatiques valent plus d'euros, pour une fabrication en euros."),
        "Monde": (-2, "Une grande partie du fonds est en dollars, qui valent alors moins d'euros.",
                  "Une grande partie du fonds est en dollars, qui valent alors plus d'euros."),
        "Industrie": (-1, "Une part importante des ventes est en dollars.",
                      "Les ventes en dollars, une part importante, valent plus d'euros."),
        "Sante": (-1, "Les ventes américaines valent moins en euros.",
                  "Les ventes américaines valent davantage en euros."),
        "Energie": (-1, "Le pétrole se vend en dollars, le cours est en euros.",
                    "Le pétrole se vend en dollars, qui valent alors plus d'euros."),
        "Ressources_Base": (-1, "Les métaux se vendent en dollars.",
                            "Les métaux se vendent en dollars, qui valent alors plus d'euros."),
        "Assurance": (-1, "Les primes encaissées en dollars valent moins en euros.",
                      "Les primes encaissées en dollars valent davantage en euros."),
        "Multi_Sectoriel": (-1, "Les ventes hors d'Europe valent moins en euros.",
                            "Les ventes hors d'Europe valent davantage en euros."),
        "Marches_Emergents": (-1, "Les titres du fonds sont en monnaies étrangères, qui valent alors moins d'euros.",
                              "Les titres du fonds sont en monnaies étrangères, qui valent alors plus d'euros."),
    },
}

# Ce que veut dire une stabilité : aucun effet nouveau sur les lignes, donc une phrase par indicateur et non par secteur
STABLE: dict[str, str] = {
    "taux_courts": "Le coût du crédit et la rémunération de la trésorerie ne changent pas : les banques et les assureurs gardent leurs revenus actuels, les emprunteurs leurs charges actuelles.",
    "taux_longs": "Les obligations ne deviennent ni plus ni moins attirantes face aux actions, et les assureurs placent leurs primes aux conditions actuelles.",
    "inflation": "Les coûts augmentent au même rythme qu'aujourd'hui : pas de pression nouvelle sur les marges, ni de raison nouvelle pour la BCE de changer ses taux.",
    "croissance_euro": "Crédits, commandes et impayés gardent leur rythme actuel.",
    "croissance_us": "La demande américaine garde son rythme actuel : ni élan ni coup de frein nouveau.",
    "croissance_chine": "La demande chinoise garde son rythme actuel : rien de nouveau pour le luxe, les métaux et les pays émergents.",
    "petrole": "Les recettes des pétroliers et les factures d'énergie des autres entreprises restent à leur niveau actuel.",
    "euro_dollar": "Les ventes et les fonds en dollars gardent la même valeur en euros : seule compte leur activité.",
}


def annee_cible(jour: date) -> str:
    """Année prévue : la suivante, ou celle en cours avant juillet."""
    return str(jour.year + (jour.month >= 7))


# --- Accès au réseau : les deux seules fonctions qui y touchent ------------------------------
def lire_adresse(url: str) -> bytes:
    requete = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(requete, timeout=DELAI_REQUETE_S, context=_contexte_ssl()) as reponse:  # noqa: S310 - adresses https fixes
        return reponse.read()


def cours_yahoo(symbole: str) -> pd.Series:
    import yfinance as yf  # import différé, comme dans risk_module
    data = yf.Ticker(symbole).history(period=config.HISTORIQUE_RISQUE, auto_adjust=False)
    if data.empty or "Close" not in data:
        raise ValueError("aucun cours")
    return rm.jours_ouvres(rm._normaliser_index(data["Close"].dropna()))


def telecharger(url: str) -> str:
    return lire_adresse(url).decode("utf-8-sig")


# --- Valeurs actuelles ---------------------------------------------------------------------
def _actuel(serie: list[tuple[str, float]]) -> dict:
    """Dernière valeur publiée et la précédente, chacune avec sa période (« 2026-12-24 », « 2026-11 » ou « 2026-Q3 »)."""
    if not serie:
        raise ValueError("aucune valeur")
    points = [{"valeur": round(v, 4), "periode": p} for p, v in sorted(serie)[-2:]]
    return {**points[-1], "precedent": points[0] if len(points) == 2 else None}


def taux_bce() -> dict:
    """Taux de dépôt, date de sa dernière modification et niveau d'avant."""
    texte = telecharger(f"{BCE}/FM/D.U2.EUR.4F.KR.DFR.LEV?startPeriod={date.today() - timedelta(days=900):%Y-%m-%d}&format=csvdata&detail=dataonly")
    jours = sorted((l["TIME_PERIOD"], float(l["OBS_VALUE"])) for l in csv.DictReader(io.StringIO(texte)) if l.get("OBS_VALUE"))
    changements = [j for n, j in enumerate(jours) if n == 0 or j[1] != jours[n - 1][1]]
    actuel = _actuel(changements)
    return {**actuel, "depuis": actuel["precedent"] is not None}


def eurostat(adresse: str) -> dict:
    """Une seule zone et une seule série : les valeurs sont rangées par période."""
    reponse = json.loads(telecharger(f"{EUROSTAT}/{adresse}&lastTimePeriod=2"))
    periodes = {str(rang): periode for periode, rang in reponse["dimension"]["time"]["category"]["index"].items()}
    if math.prod(reponse["size"]) != len(periodes):
        raise ValueError("réponse inattendue : plusieurs séries")
    return _actuel([(periodes[rang], float(v)) for rang, v in reponse["value"].items()])


def croissances() -> dict:
    texte = telecharger(f"{OCDE}/data/OECD.SDD.STES,DSD_KEI@DF_KEI,/CHN+USA+EA20.Q.B1GQ_Q.GR._T.Y.GY?lastNObservations=2&format=csvfile")
    zones: dict[str, list] = {}
    for ligne in csv.DictReader(io.StringIO(texte)):
        if ligne.get("OBS_VALUE"):
            zones.setdefault(ligne["REF_AREA"], []).append((ligne["TIME_PERIOD"], float(ligne["OBS_VALUE"])))
    return {cle: _actuel(zones[zone]) for cle, zone in (("croissance_euro", "EA20"), ("croissance_us", "USA"), ("croissance_chine", "CHN")) if zone in zones}


def taux_allemand(echeance: str) -> pd.Series:
    """Rendement quotidien des emprunts d'État allemands (Bundesbank). Un jour sans valeur contient « . »."""
    annees = int(re.sub(r"\D", "", config.HISTORIQUE_RISQUE) or 5)
    texte = telecharger(f"{BUNDESBANK.format(echeance)}?startPeriod={date.today() - timedelta(days=366 * annees):%Y-%m-%d}&format=csv&detail=dataonly")
    valeurs = {m[1]: float(m[2].replace(",", ".")) for m in re.finditer(r"^(\d{4}-\d\d-\d\d);(-?\d+(?:,\d+)?);", texte, re.MULTILINE)}
    if not valeurs:
        raise ValueError("aucune valeur")
    return pd.Series(valeurs.values(), index=pd.to_datetime(list(valeurs)), dtype=float).sort_index()


def _hebdo(serie: pd.Series) -> pd.Series:
    return serie.dropna().resample("W-FRI").last().dropna()


def serie_marche(source: str) -> dict:
    """Dernier cours, celui d'il y a un mois, et une valeur par semaine pour les mesures."""
    serie = (taux_allemand(source) if re.fullmatch(r"R\d\dXX", source) else cours_yahoo(source)).dropna()
    avant = serie[serie.index <= serie.index[-1] - pd.Timedelta(days=30)]
    points = [(f"{s.index[-1]:%Y-%m-%d}", float(s.iloc[-1])) for s in (avant, serie) if len(s)]
    return {**_actuel(points), "hebdo": {f"{j:%Y-%m-%d}": round(float(v), 5) for j, v in _hebdo(serie).items()}}


# --- Enquêtes auprès des prévisionnistes ------------------------------------------------------
def _tranche(code: str) -> tuple[float | None, float | None] | None:
    """« F1_3T1_7 » (1,3 à 1,7 %) -> (1.25, 1.75) ; « TN0_8 » et « F4_8 » sont ouvertes d'un côté ; N = négatif."""
    m = re.fullmatch(r"(?:F(N?\d+_\d))?(?:T(N?\d+_\d))?", code)
    if not m or not code:
        return None
    bas, haut = (None if x is None else float(x.replace("N", "-").replace("_", ".")) for x in m.groups())
    return (None if bas is None else round(bas - 0.05, 2), None if haut is None else round(haut + 0.05, 2))


def lire_enquete_bce(texte: str, annee: str) -> dict:
    """Dernière enquête : par indicateur, soit des tranches et leur probabilité moyenne, soit la prévision de chaque répondant."""
    reponses: dict[tuple, dict[str, float]] = {}
    for l in csv.DictReader(io.StringIO(texte)):
        # les codes non numériques (AVG, VAR…) sont des résumés, pas des répondants
        if l.get("FCT_HORIZON") == annee and (l.get("FCT_SOURCE") or "").isdigit() and l.get("OBS_VALUE"):
            reponses.setdefault((l["TIME_PERIOD"], l["FCT_TOPIC"], l["FCT_BREAKDOWN"]), {})[l["FCT_SOURCE"]] = float(l["OBS_VALUE"])
    if not reponses:
        raise ValueError("aucune réponse reconnue")
    resultat = {}
    for i in INDICATEURS:
        if "enquete" not in i:
            continue
        sujet, detail = i["enquete"]
        points = {p: v for (p, t, d), v in reponses.items() if (t, d) == (sujet, detail or "POINT") and len(v) >= REPONSES_MIN}
        if not points:
            continue
        periode = max(points)
        entree: dict = {"annee": annee, "periode": periode, "moyenne": round(sum(points[periode].values()) / len(points[periode]), 4)}
        if detail:
            entree.update(n=len(points[periode]), valeurs=sorted(points[periode].values()))
        else:
            tranches = [(b, v) for (p, t, d), v in reponses.items() if (p, t) == (periode, sujet) and (b := _tranche(d))]
            n = len(set().union(*(v for _, v in tranches))) if tranches else 0
            if n < REPONSES_MIN:
                continue
            entree.update(n=n, tranches=[[*b, round(sum(v.values()) / n, 4)] for b, v in tranches])
        resultat[i["id"]] = entree
    return resultat


def enquete_bce() -> dict:
    annee = annee_cible(date.today())
    sujets = "+".join(sorted({i["enquete"][0] for i in INDICATEURS if "enquete" in i}))
    debut = date.today() - timedelta(days=200)
    return lire_enquete_bce(telecharger(f"{BCE}/SPF/Q.U2.{sujets}..{annee}.Q.?startPeriod={debut.year}-Q{(debut.month + 2) // 3}&format=csvdata&detail=dataonly"), annee)


def lire_enquete_fed(contenu: bytes, annee: str) -> dict:
    """Classeur Excel de la Fed, première feuille : une ligne par trimestre, 4 années de 11 tranches. Lu sans dépendance supplémentaire."""
    with zipfile.ZipFile(io.BytesIO(contenu)) as z:
        textes = [re.sub(r"<[^>]+>", "", t) for t in re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.DOTALL)]
        lignes = re.findall(r"<row .*?</row>", z.read("xl/worksheets/sheet1.xml").decode("utf-8"), re.DOTALL)

    def cellules(ligne: str) -> dict[str, str]:
        return {c: textes[int(v)] if 't="s"' in attributs else v
                for c, attributs, v in re.findall(r'<c r="([A-Z]+)\d+"([^>]*)>\s*<v>([^<]*)</v>', ligne)}

    entete, derniere = cellules(lignes[0]), cellules(lignes[-1])
    valeurs = {nom: derniere.get(colonne, "") for colonne, nom in entete.items()}
    enquete, trimestre = int(float(valeurs["YEAR"])), int(float(valeurs["QUARTER"]))
    debut = (int(annee) - enquete) * len(TRANCHES_FED)
    parts = [float(valeurs[f"PRGDP{debut + n}"]) for n in range(1, len(TRANCHES_FED) + 1)]
    if abs(sum(parts) - 100) > 1:
        raise ValueError("les probabilités ne font pas 100 % : le format a changé")
    return {"annee": annee, "periode": f"{enquete}-Q{trimestre}", "moyenne": None, "n": None, "tranches": [[*b, p] for b, p in zip(TRANCHES_FED, parts)]}


def chances(enquete: dict, bas: float, haut: float) -> dict | None:
    """% de baisse (sous `bas`), de stabilité et de hausse (au-dessus de `haut`). Une tranche coupée est partagée au prorata."""
    if enquete.get("valeurs"):
        v = enquete["valeurs"]
        sous, sur = (100 * sum(test) / len(v) for test in ([x < bas for x in v], [x > haut for x in v]))
    else:
        def part_sous(seuil: float) -> float | None:
            total = 0.0
            for b, h, p in enquete["tranches"]:
                if h is not None and h <= seuil:
                    total += p
                elif b is None or b < seuil:
                    if (b is None or h is None) and p >= 0.5:
                        return None  # le seuil tombe dans une tranche ouverte : on ne sait pas la partager
                    total += p * (seuil - b) / (h - b) if b is not None and h is not None else p / 2
            return total
        a, c = part_sous(bas), part_sous(haut)
        if a is None or c is None:
            return None
        sous, sur = a, sum(p for *_, p in enquete["tranches"]) - c
    baisse, hausse = round(sous), round(sur)
    return {"baisse": baisse, "stable": max(0, 100 - baisse - hausse), "hausse": hausse}


# --- Prévisions de l'OCDE -----------------------------------------------------------------
def lire_projections(texte: str) -> dict[str, dict[str, float]]:
    """CSV de l'OCDE -> {indicateur: {année: valeur}}."""
    cherche = {i["serie"]: i["id"] for i in INDICATEURS if "serie" in i}
    projections: dict[str, dict[str, float]] = {}
    for ligne in csv.DictReader(io.StringIO(texte)):
        indicateur, annee = cherche.get((ligne.get("REF_AREA") or "", ligne.get("MEASURE") or "")), ligne.get("TIME_PERIOD") or ""
        try:
            valeur = float(ligne.get("OBS_VALUE") or "nan")
        except ValueError:
            continue
        if indicateur and re.fullmatch(r"\d{4}", annee) and math.isfinite(valeur):
            projections.setdefault(indicateur, {})[annee] = round(valeur, 4)
    if not projections:
        raise ValueError("aucune prévision reconnue dans la réponse")
    return projections


def _url_projections(suffixe: str) -> str:
    zones, mesures = ("+".join(sorted({i["serie"][n] for i in INDICATEURS if "serie" in i})) for n in (0, 1))
    return f"{OCDE}/data/OECD.ECO.MAD,DSD_EO{suffixe}@DF_EO{suffixe},/{zones}.{mesures}.A?startPeriod={date.today().year - 1}&format=csvfile"


def projections_ocde() -> dict:
    """Dernière édition et précédente. Sans la précédente, la révision est simplement inconnue."""
    numero = re.search(r"Economic Outlook No\D{0,3}(\d+)", telecharger(f"{OCDE}/dataflow/OECD.ECO.MAD/DSD_EO@DF_EO/latest"))
    edition = int(numero[1]) if numero else None
    resultat: dict = {"edition": edition, "projections": lire_projections(telecharger(_url_projections(""))), "precedentes": {}}
    if edition:
        try:
            resultat["precedentes"] = lire_projections(telecharger(_url_projections(f"_{edition - 1}")))
        except Exception as exc:  # noqa: BLE001
            log.warning("Édition %d de l'OCDE indisponible : %s", edition - 1, exc)
    return resultat


# --- Relevé et cache ------------------------------------------------------------------------
def sources() -> dict[str, Callable[[], dict]]:
    marches = {f"marche_{i['id']}": (lambda source=i["marche"]["source"]: serie_marche(source)) for i in INDICATEURS if "marche" in i}
    return {"ocde": projections_ocde, "enquete_bce": enquete_bce, "enquete_fed": lambda: lire_enquete_fed(lire_adresse(FED), annee_cible(date.today())),
            "taux_bce": taux_bce, "taux_longs": lambda: eurostat("irt_lt_mcby_m?geo=EA"),
            "inflation": lambda: eurostat("prc_hicp_minr?geo=EA&unit=RCH_A&coicop18=TOTAL"), "pib": croissances, **marches}


def _nom_source(cle: str) -> str:
    return NOMS_SOURCES.get(cle) or next(i["marche"]["nom"] for i in INDICATEURS if f"marche_{i['id']}" == cle)


def _lire_cache() -> dict:
    try:
        cache = json.loads(config.MACRO_CACHE_FILE.read_text(encoding="utf-8"))
        return cache if isinstance(cache, dict) else {}
    except (OSError, ValueError):
        return {}


def releve(reseau: bool = True) -> dict:
    """Réponse de chaque source, avec sa date de réception. Une source muette laisse sa dernière réponse connue, sinon rien, et figure
    dans `muettes`. reseau=False : cache seulement, donc immédiat."""
    maintenant, cache, demandes = datetime.now(), _lire_cache(), sources()

    def frais(entree) -> bool:
        try:
            return timedelta(0) <= maintenant - datetime.fromisoformat(entree["recupere_le"]) < CACHE_MAX
        except (KeyError, TypeError, ValueError):
            return False

    a_lire = {cle: f for cle, f in demandes.items() if reseau and not frais(cache.get(cle))}
    muettes = []
    if a_lire:
        executeur = ThreadPoolExecutor(max_workers=len(a_lire))
        taches = {cle: executeur.submit(f) for cle, f in a_lire.items()}
        wait(taches.values(), timeout=DELAI_MAX_S)
        executeur.shutdown(wait=False, cancel_futures=True)
        for cle, tache in taches.items():
            try:
                cache[cle] = {**tache.result(timeout=0), "recupere_le": maintenant.isoformat(timespec="seconds")}
            except Exception as exc:  # noqa: BLE001 - une source absente ne doit rien bloquer
                muettes.append(_nom_source(cle))
                log.warning("Macro, source « %s » indisponible : %s", cle, exc or type(exc).__name__)
        if len(muettes) < len(a_lire):
            try:
                config.MACRO_CACHE_FILE.parent.mkdir(exist_ok=True)
                ecrire_atomique(config.MACRO_CACHE_FILE, json.dumps(cache))
            except (OSError, ValueError) as exc:
                log.warning("Cache macro non écrit : %s", exc)
    return {**{cle: cache[cle] for cle in demandes if cle in cache}, "muettes": muettes}


# --- Effet mesuré (générateur) ----------------------------------------------------------------
def effet_mesure(rendements: pd.Series, facteur: pd.Series, choc: float, relatif: bool) -> dict | None:
    """Variation moyenne (en %) d'une ligne pour une hausse de `choc` du facteur, par régression sur les semaines communes.

    rendements : quotidiens, NaN sans cours ; facteur : dernière valeur de chaque semaine. `net` : lien distinct du hasard."""
    r = rendements.dropna()
    if r.empty:
        return None
    semaines = (1.0 + r).resample("W-FRI")
    y = semaines.prod()[semaines.count() >= 3] - 1.0
    x = facteur.pct_change(fill_method=None) * 100 if relatif else facteur.diff()
    commun = pd.concat([x, y], axis=1, keys=["x", "y"]).replace([np.inf, -np.inf], np.nan).dropna()
    n = len(commun)
    dx, dy = commun["x"] - commun["x"].mean(), commun["y"] - commun["y"].mean()
    if n < SEMAINES_MIN or not float((dx ** 2).sum()) > 0:
        return None
    pente = float((dx * dy).sum() / (dx ** 2).sum())
    erreur = math.sqrt(float(((dy - pente * dx) ** 2).sum()) / (n - 2) / float((dx ** 2).sum()))
    t = pente / erreur if erreur > 0 else math.inf
    return {"effet_pct": round(pente * choc * 100, 2), "net": abs(t) >= T_NET, "semaines": n}


def mesurer(df_rendements: pd.DataFrame, serie_placements: pd.Series, part_investie: float) -> dict:
    """Section `macro` du rapport. serie_placements : rendements quotidiens des placements, à poids actuels et hors liquidités."""
    recu, mesures = releve(), {}
    for i in INDICATEURS:
        source = recu.get(f"marche_{i['id']}")
        if not source:
            continue
        hebdo = pd.Series(source["hebdo"], dtype=float)
        hebdo.index = pd.to_datetime(hebdo.index)
        args = (hebdo, i["marche"]["choc"], bool(i.get("relatif")))
        mesures[i["id"]] = {"choc": i["marche"]["choc"], "portefeuille": effet_mesure(serie_placements * part_investie, *args),
                            "lignes": {t: effet_mesure(df_rendements[t], *args) for t in df_rendements.columns}}
    return {"mesures": mesures}


# --- Lecture (à l'ouverture de la page) ---------------------------------------------------------
ZONES_DE_FONDS = ("Monde", "Marches_Emergents", "Etats_Unis")  # ETF multisectoriel : la zone compte plus que le secteur
PEU_SENSIBLE = (0, "Peu sensible à cet indicateur.", "Peu sensible à cet indicateur.")

NON_EVALUE = (0, "Secteur absent de la liste : effet non évalué.", "Secteur absent de la liste : effet non évalué.")


def effet_attendu(indicateur: str, secteur: str, zone: str) -> tuple[int, str, str]:
    """Force d'une hausse (à inverser pour une baisse), raison d'une hausse, raison d'une baisse."""
    effets = EFFETS[indicateur]
    if secteur == "Multi_Sectoriel" and zone in ZONES_DE_FONDS:
        return effets.get(zone, PEU_SENSIBLE)
    return effets.get(secteur, PEU_SENSIBLE if secteur in config.SECTEURS_AUTORISES else NON_EVALUE)


def _valeur_actuelle(indicateur: dict, recu: dict) -> dict | None:
    cle = indicateur["id"]
    entree = {"taux_courts": recu.get("taux_bce"), "taux_longs": recu.get("taux_longs"), "inflation": recu.get("inflation"),
              "petrole": recu.get("marche_petrole"), "euro_dollar": recu.get("marche_euro_dollar")}.get(cle) or (recu.get("pib") or {}).get(cle)
    return {c: entree.get(c) for c in ("valeur", "periode", "precedent", "depuis")} if entree and dl._num(entree.get("valeur")) is not None else None


def _prevision(indicateur: dict, actuel: dict | None, recu: dict, jour: date) -> dict:
    """`sens`, par rapport à la valeur actuelle : 1 hausse, -1 baisse, 0 stable ou partagé, None si inconnu. L'enquête passe avant l'OCDE."""
    cle, annee, relatif, marge = indicateur["id"], annee_cible(jour), bool(indicateur.get("relatif")), indicateur["marge"]
    valeur = actuel["valeur"] if actuel else None

    def ecart(de: float | None, vers: float) -> float | None:
        if de is None or (relatif and de <= 0):
            return None
        return round((vers / de - 1) * 100 if relatif else vers - de, 2)

    enquete, sondage, sens = (recu.get("enquete_fed") if cle == "croissance_us" else (recu.get("enquete_bce") or {}).get(cle)), None, None
    if valeur is not None and enquete and enquete.get("annee") == annee:
        delta = valeur * marge / 100 if relatif else marge
        parts = chances(enquete, valeur - delta, valeur + delta)
        if parts:
            # « experts » : part des répondants ; « probabilite » : moyenne des probabilités que chacun attribue
            sondage = {**parts, "type": "experts" if enquete.get("valeurs") else "probabilite", "n": enquete.get("n"), "moyenne": enquete.get("moyenne"),
                       "periode": enquete["periode"], "source": "Fed de Philadelphie" if cle == "croissance_us" else "BCE"}
            sens = -1 if parts["baisse"] > 50 else 1 if parts["hausse"] > 50 else 0  # sans majorité, aucun sens annoncé

    source, ocde = recu.get("ocde") or {}, None
    prevu = dl._num(((source.get("projections") or {}).get(cle) or {}).get(annee))
    if prevu is not None:
        ancienne, variation = dl._num(((source.get("precedentes") or {}).get(cle) or {}).get(annee)), ecart(valeur, prevu)
        sens_ocde = None if variation is None else (0 if abs(variation) <= marge else (1 if variation > 0 else -1))
        ocde = {"valeur": prevu, "ancienne": ancienne, "revision": None if ancienne is None else ecart(ancienne, prevu), "sens": sens_ocde,
                "edition": source.get("edition"), "nom": indicateur.get("ocde_nom"), "note": indicateur.get("ocde_note")}
        sens = sens_ocde if sondage is None else sens
    return {"annee": annee, "sens": sens, "marge": marge, "sondage": sondage, "ocde": ocde}


def lecture(data: dict, recu: dict, aujourdhui: date | None = None) -> dict:
    """Tout ce qu'affiche le bloc. data : rapport affiché (lignes et mesures) ; recu : `releve()`."""
    brut = data.get("macro")
    mesures_rapport = (brut.get("mesures") if isinstance(brut, dict) else None) or {}
    total = dl._num((data.get("metriques_globales") or {}).get("valeur_totale"))
    detenues = [p for p in dl.agreger_positions(data.get("positions") or []) if not dl._est_cash(p) and (dl._num(p.get("valeur")) or 0) > 0]
    indicateurs = []
    for i in INDICATEURS:
        mesures, actuel = mesures_rapport.get(i["id"]) or {}, _valeur_actuelle(i, recu)
        lignes = []
        for p in detenues:
            force, raison, raison_baisse = effet_attendu(i["id"], p.get("secteur") or "", p.get("zone_geo") or "")
            mesure, valeur = (mesures.get("lignes") or {}).get(p["ticker"]), float(p["valeur"])
            lignes.append({"ticker": p["ticker"], "nom": p.get("nom") or p["ticker"], "force": force, "raison": raison, "raison_baisse": raison_baisse,
                           "evalue": raison != NON_EVALUE[1],
                           "valeur": valeur,
                           "poids_pct": round(valeur / total * 100, 1) if total else None, "mesure": mesure,
                           # l'historique ne contredit que s'il est net
                           "contredit": bool(mesure and mesure["net"] and force and mesure["effet_pct"] * force < 0)})
        lignes.sort(key=lambda l: (-abs(l["force"]), -l["valeur"]))
        indicateurs.append({
            **{c: i[c] for c in ("id", "nom", "unite", "decimales", "aide")}, "stable": STABLE[i["id"]], "relatif": bool(i.get("relatif")),
            "actuel": actuel,
            "prevision": _prevision(i, actuel, recu, aujourdhui or date.today()), "mesurable": "marche" in i, "marche_nom": (i.get("marche") or {}).get("nom"),
            "choc": mesures.get("choc"), "portefeuille": mesures.get("portefeuille"), "lignes": lignes})
    recues = [e["recupere_le"] for c, e in recu.items() if c != "muettes" and e.get("recupere_le")]
    return {"disponible": any(i["actuel"] for i in indicateurs), "recupere_le": max(recues, default=None), "muettes": recu.get("muettes") or [],
            "total": total, "indicateurs": indicateurs}
