// --- PAGE RÉGLAGES : méthodologie, seuils et cibles (lecture seule) ---
function hydrateReglages() {
  renderMethodology();
  renderSeuils();
}

function remplirTableReglages(id, colonnes, lignes) {
  document.getElementById(id).innerHTML = `<thead><tr>${colonnes.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${lignes.map(r => `<tr><td style="font-weight:500;">${escapeHtml(r[0])}</td><td>${escapeHtml(r[1])}</td><td style="color:var(--text-muted);">${escapeHtml(r[2])}</td></tr>`).join('')}</tbody>`;
}

function renderMethodology() {
  const d = appState.data || {}, m = d.methodologie || {}, par = (d.monte_carlo && d.monte_carlo.parametres) || {};
  const sc = ((d.monte_carlo && d.monte_carlo.scenarios) || []).filter(s => s.regime !== 'agite').map(s => `${s.nom} ${avecSigne(s.rendement_annuel_pct, fmtQuantite(s.rendement_annuel_pct))}\u00a0%`).join(', ');
  const inconnu = 'non fourni par ce rapport';
  const rows = [
    ['Période d’analyse', m.periode_analyse ? `${fmtPeriode(m.periode_analyse)}${isNum(m.observations_analyse) ? ` (${m.observations_analyse} jours)` : ''}` : inconnu, 'Volatilité, Sharpe, VaR, bêta, corrélation et courbe de valeur.'],
    ['Performance globale', m.performance || inconnu, 'Mesure les placements. Les liquidités n’y comptent pas.'],
    ['Corrélation', m.correlation ? m.correlation.replace(/\b\d+y\b/, fmtPeriode) : inconnu, 'Demi-matrice affichée : la matrice est symétrique et la diagonale vaut toujours 1.'],
    ['Taux sans risque', isNum(m.taux_sans_risque_pct) ? `${fmtQuantite(m.taux_sans_risque_pct)}\u00a0%` : inconnu, m.sharpe || 'Utilisé pour le ratio de Sharpe.'],
    ['Ratio de Sharpe', 'peu fiable sur un an', 'Sur un an de cours, son incertitude est d’environ ±1 : il ne permet pas de juger un portefeuille, d’où l’absence de verdict.'],
    ['VaR', m.var || inconnu, 'Perte qui ne devrait pas être dépassée 19 jours sur 20 (hypothèse : le futur ressemble à la période d’analyse). Le simulateur utilise une VaR paramétrique, qui peut différer.'],
    ['Bêta', m.benchmark ? `vs ${m.benchmark}` : inconnu, 'Bêta de chaque ligne contre le benchmark ; bêta investi = moyenne pondérée des lignes investies ayant un bêta ; bêta total = bêta investi × part investie (liquidités à 0).'],
    ...(m.performance_reelle ? [['Performance réelle', m.performance_reelle, 'Quantités du journal × cours de chaque jour, non ajustés des dividendes. TWR : sans l’effet des versements. TRI : selon leur montant et leur date.']] : []),
    ['Courbe reconstituée', m.courbe_valeur || inconnu, 'Ce n’est pas votre valeur passée réelle : les poids d’aujourd’hui sont appliqués à l’historique.'],
    ['Indice à exposition égale', (expo => expo ? `${expo.nom || 'indice'} × ${fmtPct(expo.part_investie_pct, 1)} investis` : inconnu)((appState.derived || {}).indice_exposition_egale), 'Rendement quotidien de l’indice multiplié par votre part investie, puis composé : les liquidités ne faussent plus la comparaison.'],
    ['Poids', m.poids || inconnu, 'Même convention partout : Core, Top 3, poids max, treemap, simulateur.'],
    ['Dividendes', m.dividendes || inconnu, 'Montants versés, jamais estimés ; « indisponible » n’est pas compté comme zéro.'],
    ['Monte Carlo', isNum(par.n_simulations) ? `${fr(par.n_simulations, 0)} trajectoires · blocs de ${par.taille_bloc_jours} jours · risque sur ${fmtPeriode(par.periode_historique)} (${fmtNum(par.observations_historique, 0)} jours)` : inconnu, `Rendement imposé par scénario${sc ? ' (' + sc + ')' : ''}, jamais déduit du passé. Graine fixe : mêmes données, mêmes résultats.`],
    ['Monte Carlo : liquidités', isNum(par.rendement_liquidites_pct) ? `${fmtPct(par.rendement_liquidites_pct, 1)}/an · placements : ${fmtPct(par.part_investie_pct, 1)} du total` : 'ancienne méthode dans ce rapport', 'Le rendement imposé ne porte que sur les placements ; les liquidités suivent leur propre taux, sans volatilité. Taux à régler dans config_dashboard.json (rendement_liquidites_pct), 0 % par défaut.'],
    ['Scénarios de choc', 'valeur × choc, ligne par ligne', 'Marché : choc multiplié par le bêta de la ligne. Secteur : sans contagion aux autres lignes. Une ligne ne perd jamais plus de 100 %, et les liquidités ne bougent pas. Un bêta calculé sur un an peut sous-estimer une crise.'],
    ['Rejeu de 2022', 'poids actuels, du 31/12/2021 au 30/12/2022', 'Cours à dates fixes, gardés à part. Un ETF trop récent n’est remplacé que par un indice que vous avez validé ; sinon il est exclu et signalé.'],
    ['Simulateur de poids', 'volatilités + corrélations du rapport', 'VaR paramétrique (loi normale) ; aucun rendement futur supposé.'],
    ['Part du risque', 'volatilités + corrélations du rapport', 'Contribution de chaque ligne à la volatilité du portefeuille, avec le même calcul que le simulateur ; le total fait 100 %. « — » si l’historique de la ligne est trop court.'],
    ['Rapport affiché', fmtMoment(d.genere_le || d.date), (appState.status && appState.status.report_file) || '']
  ];
  remplirTableReglages('methodo-table', ['Paramètre', 'Valeur', 'Explication'], rows);
}

// Seuils du rapport affiché (SEUILS_ALERTE dans config.py) et cible Core (config_dashboard.json)
function renderSeuils() {
  const d = appState.derived || {}, core = d.core_info || {}, tickers = d.core_tickers || [];
  const cible = isNum(core.cible_min) && isNum(core.cible_max) ? `${fr(core.cible_min, 0)} à ${fmtPct(core.cible_max, 0)} de la valeur totale` : '—';
  remplirTableReglages('seuils-table', ['Seuil ou cible', 'Valeur', 'Où il sert'], [
    ['Perte', `performance < ${fmtPct(seuil('perte_pct'), 0)}, gravité haute < ${fmtPct(seuil('perte_grave_pct'), 0)}`, 'Par ligne, depuis l’achat, lots réunis. Comme les alertes suivantes : accueil, rapport Markdown et notification.'],
    ['Volatilité', `au-delà de ${fmtPct(seuil('volatilite_pct'), 0)}, gravité haute au-delà de ${fmtPct(seuil('volatilite_grave_pct'), 0)}`, 'Par ligne, annualisée.'],
    ['Surchauffe MM50', `au-delà de +${fmtPct(seuil('surchauffe_pct'), 0)}, gravité haute au-delà de +${fmtPct(seuil('surchauffe_grave_pct'), 0)}`, 'Écart du cours à sa moyenne mobile sur 50 jours.'],
    ['Redondance', `corrélation > ${fmtNum(seuil('correlation_forte'), 2)}, gravité haute > ${fmtNum(seuil('correlation_grave'), 2)}`, 'Entre deux lignes ; même seuil dans la page Risque.'],
    ['Niveaux du portefeuille', `volatilité modérée > ${fmtPct(seuil('volatilite_portefeuille_moderee_pct'), 0)}, élevée > ${fmtPct(seuil('volatilite_portefeuille_elevee_pct'), 0)} · bêta agressif > ${fmtNum(seuil('beta_agressif'), 1)}`, 'Mentions affichées dans la page Risque.'],
    ['Cible de la part Core', cible, `Alerte hors de la cible, gravité haute à plus de ${fmtNum(seuil('core_ecart_grave_points'), 0, ' points')}. Jauge « Allocation Core » de la page Positions.`],
    ['Liquidités', `au-delà de ${fmtPct(seuil('liquidites_max_pct'), 0)}, gravité haute au-delà de ${fmtPct(seuil('liquidites_max_grave_pct'), 0)}`, 'Part de la valeur totale. Une cible de liquidités plus haute, saisie dans la page Simulateur, remplace ces seuils.'],
    ['Cibles par ligne', 'saisies dans la page Simulateur', 'Alerte pour une ligne hors de sa tolérance, et de gravité haute pour des liquidités sous leur minimum.'],
    ['Lignes Core', tickers.length ? tickers.join(', ') : '—', 'Comptées dans la part Core ; une ligne non détenue compte pour 0.']
  ]);
}
