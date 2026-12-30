# Terminal Quant

Application pour Mac qui analyse un portefeuille d'actions et d'ETF : valeur, performance, risque, dividendes, simulations. Vous saisissez vos lignes, elle télécharge les cours et calcule le reste. Tout reste sur votre Mac : ni compte, ni serveur, ni publicité.

> **Ceci n'est pas un conseil financier.** Terminal Quant est un outil personnel de calcul et d'affichage, fourni sans garantie. Il ne recommande aucun achat ni aucune vente et ne passe aucun ordre. Les cours peuvent être faux, en retard ou manquants, et les simulations reposent sur des hypothèses. Les performances passées ne préjugent pas des performances futures. Vos décisions n'engagent que vous.

![Page Accueil : valeur totale, comparaison au MSCI World, marchés et lignes qui ont fait bouger le portefeuille](docs/captures/accueil.png)

*Portefeuille, cours et montants inventés, sur toutes les images de cette page.*

**Sommaire** : [En images](#en-images) · [Pour qui ?](#pour-qui-) · [Installer](#installer) · [Premiers pas](#premiers-pas) · [Le fichier positions.csv](#le-fichier-positionscsv) · [Essentiel ou gadget ?](#essentiel-ou-gadget-) · [Toutes les fonctions](#toutes-les-fonctions) · [Réglages](#réglages-facultatifs) · [Vos données](#vos-données) · [En cas de problème](#en-cas-de-problème) · [Limites](#limites)

## En images

**Performance** : la valeur réelle d'après votre journal, comparée aux mêmes versements placés dans un fonds indiciel mondial.

![Page Performance : résultat total, rendements et courbe de la valeur réelle](docs/captures/performance.png)

**Risque** : les indicateurs de risque, et chaque ligne placée selon son gain et ses variations.

![Page Risque : six indicateurs, matrice risque et performance, écarts à la moyenne mobile](docs/captures/risque.png)

**Prévision** : les indicateurs économiques, et la fourchette où le portefeuille pourrait se trouver.

![Page Prévision : indicateurs macro et simulation de Monte Carlo](docs/captures/prevision.png)

**Positions, répartition** : la part de chaque type d'actif, zone et secteur.

![Page Positions : répartition par type d'actif, par zone et par secteur](docs/captures/repartition.png)

**Positions, poids** : chaque ligne selon son poids et son gain, puis les actualités.

![Page Positions : carte des poids colorée selon la performance, puis dépêches](docs/captures/poids.png)

## Pour qui ?

Pour un particulier qui a un Mac, quelques lignes cotées en euros ou en dollars, et qui veut comprendre ce qu'il détient. Aucune connaissance en programmation n'est nécessaire, à part copier trois commandes à l'installation.

Il vous faut :
- un Mac (l'application ne fonctionne ni sur Windows ni sur Linux) ;
- Python 3.13, à télécharger sur [python.org](https://www.python.org/downloads/macos/). Des versions plus anciennes, à partir de la 3.9, peuvent marcher, mais c'est avec la 3.13 que l'application est testée ;
- une connexion internet, pour télécharger les cours ;
- environ 250 Mo d'espace disque.

## Installer

1. Installez Python 3.13 depuis python.org.
2. Ouvrez l'application **Terminal** du Mac et collez ces commandes, une par une :

   ```bash
   git clone https://github.com/Phaos123/terminal-quant.git
   ```
   ```bash
   cd terminal-quant
   ```
   ```bash
   bash "outils/Réparer (nouveau Mac).command"
   ```

   La première copie le projet. Si le Mac propose d'installer les « outils de développement en ligne de commande », acceptez, puis relancez-la. La dernière installe les composants nécessaires, ce qui prend quelques minutes, puis ouvre l'application.
3. Les fois suivantes, double-cliquez sur **Terminal Quant.app** dans le dossier. Vous pouvez la glisser dans le Dock, mais elle doit rester dans son dossier.

**Vous avez téléchargé le ZIP au lieu d'utiliser `git clone` ?** macOS peut refuser d'ouvrir l'application, car elle n'est pas signée auprès d'Apple. Le plus simple est de repasser par `git clone`.

**Mettre à jour** : `git pull` dans le dossier, puis relancez « Réparer ». Vos données ne sont pas touchées.

**Désinstaller** : si vous avez activé le rapport automatique, lancez d'abord `outils/Désinstaller automatisation rapport.command`. Supprimez ensuite le dossier. Il contient aussi vos données : gardez une copie de `positions.csv` si vous y tenez.

## Premiers pas

1. Ouvrez la page **Positions**, puis « Nouvelle position », et ajoutez vos lignes. Le **ticker** est le code de la valeur sur [Yahoo Finance](https://finance.yahoo.com), avec sa place de cotation : `AI.PA` pour Air Liquide à Paris, `ALV.DE` pour Allianz en Allemagne, `AAPL` pour Apple.
2. Enregistrez, puis cliquez sur **Actualiser le rapport**, en haut à droite. Comptez une trentaine de secondes, parfois davantage la première fois.
3. Lisez l'**Accueil** : valeur, gain ou perte, ce qui a bougé.

Un « — » veut dire que la donnée est absente ou impossible à calculer. L'application n'invente jamais un chiffre et n'affiche jamais 0 à la place.

Pour essayer sans saisir vos lignes, copiez l'exemple fourni, puis actualisez le rapport :

```bash
cp -n positions.exemple.csv positions.csv
```

## Le fichier positions.csv

Vos lignes sont enregistrées dans `positions.csv`. L'application l'écrit pour vous ; vous pouvez aussi le remplir à la main.

```csv
ticker,nom,type,quantite,prix_achat,secteur,zone_geo,a_verifier
CW8.PA,Amundi MSCI World,etf,4,480,Multi_Sectoriel,Monde,non
AI.PA,Air Liquide,action,10,155.5,Industrie,France,non
SAN.PA,Sanofi,action,12,"92,30",Sante,France,non
CASH,Liquidités,Liquidités,1500,1,Cash,Cash,non
```

| Colonne | À écrire |
|---|---|
| `ticker` | code Yahoo Finance de la valeur |
| `nom` | le nom que vous voulez voir affiché |
| `type` | `action`, `etf`, `crypto` ou `Liquidités` |
| `quantite` | nombre de titres |
| `prix_achat` | prix d'achat moyen d'un titre, en euros ; vide si vous ne le connaissez pas (pas de performance pour cette ligne) |
| `secteur` | `Energie`, `Assurance`, `Banque`, `Luxe`, `Industrie`, `Sante`, `Ressources_Base`, `Defense`, `Multi_Sectoriel`, `Services_Financiers`, `Consommation_Base`, `Consommation_Discretionnaire`, `Technologie`, `Telecoms`, `Immobilier`, `Services_Publics`, `Cash` ou `Crypto` |
| `zone_geo` | `France`, `Europe`, `Allemagne`, `Royaume_Uni`, `Etats_Unis`, `Japon`, `Monde`, `Marches_Emergents` ou `Cash` |
| `a_verifier` | `oui` pour vous rappeler de contrôler la ligne, sinon `non` |

- **Liquidités** : ticker `CASH`, le montant dans `quantite` et `1` dans `prix_achat`.
- **Plusieurs achats d'une même valeur** : une ligne par achat ou une seule au prix moyen, l'application les réunit.
- **Séparateur** : des virgules. Excel et Numbers en français écrivent des points-virgules : ces fichiers sont refusés, avec une explication.
- **Décimales** : `12.5`, ou `"12,5"` entre guillemets.
- Un autre secteur ou une autre zone sont acceptés, avec un avertissement et sans les effets macro.

## Essentiel ou gadget ?

Vous pouvez ignorer tout ce qui n'est pas essentiel : rien d'autre n'en dépend.

| Fonction | Statut | À préparer |
|---|---|---|
| Positions et rapport | **Essentiel** | vos lignes |
| Accueil : valeur, gain, ce qui a bougé | **Essentiel** | rien |
| Risque : volatilité, perte probable, corrélations | **Essentiel** | rien |
| Répartition par classe, zone et secteur | **Essentiel** | rien |
| Dividendes attendus | Utile | rien |
| Fiche et notes par ligne | Utile | rien |
| Simulateur de poids | Utile | rien |
| Scénarios de choc et rejeu de 2022 | Utile | rien |
| Simulation de Monte Carlo | Utile | rien |
| Journal et performance réelle | Utile | vos opérations |
| Rééquilibrage | Utile | vos poids cibles |
| Rapport automatique en semaine | Utile | un script à lancer une fois |
| Copier pour l'IA | Utile | rien |
| Indicateurs macro | Curiosité | rien |
| Allocation « Core » | Curiosité | vos lignes Core, dans les réglages |
| Page Crypto | Curiosité | des lignes de type `crypto` |
| Alertes et cloche | **Gadget** | rien |
| Dépêches d'actualité | **Gadget** | rien |
| Clé Marketaux | **Gadget** | une clé d'API, facultative |
| Ordres à seuil, avis d'une IA et leur bilan | Avancé | des fichiers JSON |

## Toutes les fonctions

### Partout
- **Actualiser le rapport** : télécharge les cours et refait tous les calculs. Sans ce clic, vous voyez le dernier rapport ; sa date est en haut à gauche.
- **Recherche** (⌘K) : trouve une ligne, une page ou un bloc.
- **Fiche d'une ligne** (clic sur une ligne) : cours sur un an, prix d'achat, risque, dividendes, dépêches et vos notes.
- **À droite de la fenêtre** : alertes, thème clair ou sombre, réglages.

### Accueil
- **Valeur totale et plus-value** : la performance ne compte que les placements, sans les liquidités.
- **Performance** sur une semaine ou un mois : l'effet des cours seulement, sans vos versements.
- **Face au MSCI World** : votre portefeuille actuel comparé à un indice d'actions mondiales, à part investie égale.
- **Marchés** : CAC 40, Stoxx 600, S&P 500, VIX, taux américain, euro/dollar, Brent et or, au moment du rapport.
- **Ce qui a fait bouger le portefeuille** : la part de chaque ligne dans la variation depuis le mercredi précédent.
- **Prévu et réalisé** : une ancienne simulation comparée à ce qui s'est vraiment passé. Demande quelques jours de recul.
- **Copier pour l'IA** : copie un résumé à coller dans l'assistant de votre choix. « Masquer les montants » retire euros, prix et quantités.

### Performance
- **Courbe reconstituée** : vos lignes d'aujourd'hui, comme si vous les aviez toujours eues. Ce n'est pas votre historique réel.
- **Performance réelle** et **gains réalisés** : votre vrai historique, calculé à partir du journal des transactions. Deux taux sont donnés : le **TWR** mesure vos placements sans l'effet des versements ; le **TRI** tient compte du montant et de la date de chaque versement.
- **Évolution entre les rapports** : la valeur dans le temps. « Exclure » écarte un rapport fait pendant une saisie incomplète.
- **Dividendes attendus** : ceux des douze derniers mois, supposés se répéter.

### Risque
- **Volatilité** : ampleur habituelle des variations sur un an.
- **VaR 95 %** : perte dépassée environ un jour sur vingt, d'après l'année passée. Ce n'est pas une perte maximale.
- **Bêta** : sensibilité au marché. À 1,2, une baisse de 10 % du marché va avec une baisse d'environ 12 %.
- **Ratio de Sharpe** : rendement obtenu par unité de risque. Peu fiable sur un an.
- **Surchauffe** : écart entre le cours et sa moyenne sur 50 jours.
- **Corrélations** : lignes qui montent et baissent ensemble, donc qui diversifient peu.
- **Scénarios de choc** : effet d'une baisse du marché, des banques, ou de la vôtre au choix.
- **Rejeu de 2022** : ce que vos lignes actuelles auraient donné pendant l'année 2022. Une ligne trop récente pour avoir des cours en 2022 est exclue et signalée.

### Prévision
- **Simulation de Monte Carlo** : 10 000 trajectoires tirées des variations passées. Le rendement annuel est une hypothèse que vous choisissez (0, 5 ou 8 %). Lisez-la ainsi : « si le rendement est de 5 %, voici l'éventail des résultats ».
- **Indicateurs macro** : taux, inflation, croissance, pétrole, euro/dollar, avec les prévisions publiques et l'effet habituel sur chaque secteur. Cet effet est une opinion écrite à la main.
- **Ordres du plan, avis par ligne, calendrier et bilan** (avancé) : l'application suit des seuils que **vous** avez fixés dans un fichier JSON. Elle peut aussi enregistrer les avis d'une IA, puis mesurer s'ils étaient justes. « Copier la consigne » donne le format à demander à l'IA. Sans ces fichiers, les blocs restent vides.

### Positions
- **Répartition** par classe d'actifs, zone et secteur, et carte des poids.
- **Tableau** de toutes vos lignes, à trier d'un clic sur un en-tête.
- **Modifier vos lignes** : ajout, modification et suppression. Une copie est faite dans `sauvegardes/` avant chaque enregistrement.
- **Journal des transactions** : achats, ventes, dividendes, frais, versements, retraits et divisions. Il sert à la performance réelle et ne modifie jamais vos positions. Pour commencer sans tout ressaisir, choisissez « Partir de positions.csv ».
- **Importer un export du courtier** : lit l'historique des opérations de BoursoBank, Fortuneo, Trade Republic et DEGIRO (fichier « Transactions », en anglais). Seul BoursoBank a été essayé avec un vrai export ; les autres suivent des exemples publiés, alors relisez bien l'aperçu. Pour un autre courtier, enregistrez un CSV avec les colonnes `Date`, `Type`, `Nom`, `ISIN`, `Quantité`, `Prix`, `Frais` et `Montant`. Achats, ventes et dividendes en euros sont reconnus ; le reste est montré, à saisir à la main. Rien n'est ajouté sans votre accord.
- **Rapprochement** : signale les écarts entre le journal et vos positions.
- **Dépêches** (gadget) : titres de presse sur vos lignes, avec un lien vers l'article. Fonctionne sans clé.

### Simulateur
- **Changement de poids** : déplacez les curseurs, le risque et les dividendes se recalculent. Rien n'est enregistré.
- **Rééquilibrage** : vous saisissez vos poids cibles, l'application calcule les ordres pour s'en rapprocher, avec ou sans ventes, frais compris. Elle ne propose aucune cible et ne passe aucun ordre.

### Crypto
Les lignes de type `crypto` sont tenues à part : elles n'entrent ni dans la valeur totale, ni dans le risque. Leur rapport se fait depuis cette page. Les tickers s'écrivent en euros : `BTC-EUR`, `ETH-EUR`.

### Rapport automatique
`outils/Installer automatisation rapport.command` programme un rapport du lundi au vendredi à 18 h 30, même application fermée, avec une notification. Si le Mac dormait, le rapport se fait au réveil. Pour l'arrêter : `outils/Désinstaller automatisation rapport.command`. Si vous déplacez le dossier, relancez l'installation.

## Réglages facultatifs

L'application marche sans aucun réglage. Pour en changer, créez un fichier `config_dashboard.json` dans le dossier, avec seulement les lignes utiles :

```json
{
  "core_tickers": ["CW8.PA"],
  "core_cible_min": 50,
  "core_cible_max": 70,
  "rendement_liquidites_pct": 0,
  "marketaux_api_key": "votre-clé"
}
```

| Réglage | Effet |
|---|---|
| `core_tickers` | lignes qui forment le socle de votre portefeuille ; la jauge « Core » suit leur poids total |
| `core_cible_min`, `core_cible_max` | fourchette visée pour ce socle, en % de la valeur totale |
| `rendement_liquidites_pct` | rendement annuel de vos liquidités dans les simulations |
| `marketaux_api_key` | **gadget** : ajoute [Marketaux](https://www.marketaux.com) comme source de dépêches. Sans clé, elles viennent de Yahoo. Ne partagez jamais ce fichier |

Les seuils d'alerte et les autres paramètres sont dans `dashboard/config.py`. Les tickers des lignes Core s'écrivent comme dans `positions.csv`.

## Vos données

- Positions, journal, notes et rapports sont des fichiers dans le dossier de l'application. Aucun n'est envoyé.
- Pour obtenir les cours et les dépêches, l'application envoie **les tickers** de vos lignes à Yahoo Finance, et à Marketaux si vous avez mis une clé. Jamais les quantités ni les montants.
- Les indicateurs macro viennent de la BCE, d'Eurostat, de la Bundesbank, de l'OCDE, de la Fed de Philadelphie et de Yahoo. Rien sur votre portefeuille ne leur est envoyé.
- Si vous publiez votre copie du projet, laissez le fichier `.gitignore` tel quel : il évite d'y joindre vos données.

## En cas de problème

| Ce que vous voyez | Que faire |
|---|---|
| « L'environnement Python est absent ou cassé » | relancez `outils/Réparer (nouveau Mac).command` |
| macOS refuse d'ouvrir l'application | installez-la avec `git clone` plutôt qu'avec le ZIP |
| « Cours introuvable pour… » | vérifiez le ticker sur Yahoo Finance, avec sa place (`.PA`, `.DE`, `.AS`…) |
| « Aucun cours n'a pu être téléchargé » | vérifiez votre connexion, puis réessayez : Yahoo est parfois indisponible |
| « Colonnes séparées par des points-virgules » | enregistrez le fichier avec des virgules, ou saisissez vos lignes dans l'application |
| « Cours périmés » | le dernier cours connu a plus de 7 jours : la ligne n'est peut-être plus cotée |
| Un « — » | donnée absente ou historique trop court |

Les détails techniques d'une erreur sont dans le dossier `logs/`.

## Limites

- Euros et dollars seulement : une ligne cotée dans une autre devise est refusée.
- Les cours viennent de Yahoo Finance par un accès non officiel ([yfinance](https://github.com/ranaroussi/yfinance)). Ils ne sont pas en temps réel et peuvent cesser d'arriver sans préavis.
- Les calculs de risque portent sur un an de cours : une année calme sous-estime une crise.
- Impôts et taxe sur les transactions ne sont pas comptés. Les gains réalisés ne sont pas un document fiscal.
- L'interface est en français.

## Licence

**Le code de Terminal Quant** est publié sous licence [MIT](LICENSE). Vous pouvez l'utiliser, le modifier et le redistribuer, même dans un projet commercial, à condition de conserver le texte de la licence et la mention de l'auteur. Il est fourni sans garantie : l'auteur n'est pas responsable des conséquences de son utilisation.

**Les composants fournis avec le projet** gardent leur propre licence :

| Composant | Rôle | Licence |
|---|---|---|
| [Chart.js](https://www.chartjs.org), qui inclut @kurkle/color | graphiques | MIT |
| [Lucide](https://lucide.dev) | icônes | ISC, et MIT pour celles issues de Feather |

Leurs textes complets sont dans [LICENCES_TIERS.md](LICENCES_TIERS.md).

**Les bibliothèques Python**, comme pandas, NumPy, yfinance et pywebview, ne sont pas incluses dans le projet. Elles sont téléchargées à l'installation, chacune sous sa propre licence.

**Les cours, dépêches et indicateurs** ne sont pas couverts par la licence MIT. Ils appartiennent à leurs fournisseurs, dont les conditions d'utilisation s'appliquent : vérifiez-les avant tout usage autre que personnel.
