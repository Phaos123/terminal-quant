// --- MONTE CARLO (page Prévision) : courbe reconstituée, prolongée par la fourchette des trajectoires simulées (monte_carlo.py) ---
const HORIZONS_MC = [[21, '1 mois', 63], [63, '3 mois', 126], [126, '6 mois', 252], [252, '1 an', 252]];  // jours de bourse, libellé, jours de passé affichés
let horizonMC = 21;

// Jours de bourse qui suivent une date, week-ends exclus (les jours fériés ne le sont pas : l'écart est de quelques jours)
function joursDeBourseApres(iso, n) {
  const jour = new Date(`${iso}T12:00:00`), dates = [];
  while (dates.length < n) {
    jour.setDate(jour.getDate() + 1);
    if (jour.getDay() % 6) dates.push(jour.toLocaleDateString('sv-SE'));
  }
  return dates;
}

function noteMonteCarlo(scenario, par) {
  const an = v => `${fmtPctSigne(v, 1)} par an`, notes = [];
  if (isNum(scenario.rendement_annuel_pct)) {
    notes.push(isNum(scenario.rendement_total_pct)
      ? `Hypothèse : placements à ${an(scenario.rendement_annuel_pct)}, liquidités à ${an(par.rendement_liquidites_pct)} (${fmtPct(100 - par.part_investie_pct, 1)} du total), soit ${an(scenario.rendement_total_pct)} pour l’ensemble.`
      : `Hypothèse : ${an(scenario.rendement_annuel_pct)}. Ancienne méthode, qui l’appliquait aussi aux liquidités : actualisez le rapport.`);
  }
  notes.push(`Risque mesuré sur ${par.periode_historique ? fmtPeriode(par.periode_historique) : 'l’historique'}${isNum(par.n_simulations) ? `, ${fr(par.n_simulations, 0)} trajectoires` : ''}.`);
  if (isNum(par.couverture_poids_moyenne_pct) && par.couverture_poids_moyenne_pct < 99.5) notes.push(`Des lignes trop récentes manquent au début : ${fmtPct(par.couverture_poids_moyenne_pct, 0)} du poids observé en moyenne.`);
  return notes.join(' ');
}

function tableRisqueMonteCarlo(scenarios, courant) {
  const dernier = a => (Array.isArray(a) && a.length ? a[a.length - 1] : null), p = s => s.probabilites || {}, d = s => s.drawdown || {};
  const lignes = [
    ['Rendement total obtenu, liquidités comprises', s => fmtPctSigne(s.rendement_total_pct)],
    ['Valeur médiane', s => formatEuro(dernier(s.p50), 0)],
    ['8 cas sur 10', s => `${formatEuro(dernier(s.p10), 0)} – ${formatEuro(dernier(s.p90), 0)}`],
    ['Probabilité de perte', s => fmtPct(p(s).perte_1an_pct)],
    ['Probabilité de perte de plus de 10 %', s => fmtPct(p(s).perte_sup_10_pct)],
    ['Probabilité de perte de plus de 20 %', s => fmtPct(p(s).perte_sup_20_pct)],
    ['Perte moyenne des 5 % pires cas', s => fmtPct(p(s).perte_moyenne_5_pires_pct)],
    ['Baisse maximale en cours d’année (médiane)', s => fmtPct(d(s).median_pct)],
    ['Baisse maximale (5 % pires cas)', s => fmtPct(d(s).pires_5_pct)],
    [`Probabilité de toucher −${fmtPct(d(scenarios[0]).seuil_pct, 0)} en cours d’année`, s => fmtPct(d(s).proba_sup_seuil_pct)]
  ];
  const actif = s => (s.id === courant.id ? ' mc-col-active' : '');
  return `<thead><tr><th>Indicateur</th>${scenarios.map(s => `<th class="${actif(s)}">${escapeHtml(s.nom)}${s.regime === 'agite' ? '' : ` (${fmtPctSigne(s.rendement_annuel_pct, 0)})`}</th>`).join('')}</tr></thead>
    <tbody>${lignes.map(([nom, f]) => `<tr><td>${nom}</td>${scenarios.map(s => `<td class="cell-mono${actif(s)}">${f(s)}</td>`).join('')}</tr>`).join('')}</tbody>`;
}

function renderMonteCarlo() {
  const el = id => document.getElementById(id), mc = appState.data.monte_carlo || {}, par = mc.parametres || {}, depart = par.valeur_initiale;
  const scenarios = (mc.scenarios || []).filter(s => ['p10', 'p50', 'p90'].every(c => Array.isArray(s[c]) && s[c].length));
  if (monteCarloChart) { monteCarloChart.destroy(); monteCarloChart = null; }
  const utilisable = scenarios.length > 0 && isNum(depart) && depart > 0;
  el('mc-corps').hidden = !utilisable;
  el('mc-vide').hidden = utilisable;
  if (!utilisable) {
    el('mc-vide').textContent = mc.erreur ? `Simulation indisponible : ${mc.erreur}` : 'Aucune simulation utilisable dans ce rapport. Utilisez « Actualiser le rapport ».';
    return;
  }
  const s = scenarios.find(x => x.id === appState.mcScenario) || scenarios.find(x => x.id === mc.scenario_reference) || scenarios[0];
  const horizons = HORIZONS_MC.filter(h => h[0] <= s.p50.length);
  const [jours, duree, recul] = horizons.find(h => h[0] === horizonMC) || horizons[0] || [s.p50.length, `${s.p50.length} jours`, 63];
  appState.mcScenario = s.id;
  redessinerAvecFocus(el('mc-scenario-selector'), scenarios.map(x => `<button type="button" class="mc-scn-btn ${x.id === s.id ? 'active' : ''}" data-scn="${escapeHtml(x.id)}" aria-pressed="${x.id === s.id}">${escapeHtml(x.nom)}${x.regime === 'agite' || !isNum(x.rendement_annuel_pct) ? '' : ` · ${fmtPctSigne(x.rendement_annuel_pct, 0)}/an`}</button>`).join(''));
  redessinerAvecFocus(el('mc-horizons'), horizons.map(h => `<button type="button" class="mc-scn-btn ${h[0] === jours ? 'active' : ''}" data-horizon="${h[0]}" aria-pressed="${h[0] === jours}">${h[1]}</button>`).join(''));

  const a = cle => s[cle][jours - 1], ecart = v => fmtGain((v / depart - 1) * 100, x => fmtPct(x));
  el('mc-chiffres').innerHTML = carteScenario('Aujourd’hui', formatEuro(depart, 0), 'Point de départ') + [['p10', 'Bas : 1 cas sur 10 fait pire'], ['p50', 'Médiane'], ['p90', 'Haut : 1 cas sur 10 fait mieux']]
    .map(([c, nom]) => carteScenario(nom, formatEuro(a(c), 0), ecart(a(c)))).join('');
  el('mc-note').textContent = noteMonteCarlo(s, par);
  el('mc-probas').hidden = !s.probabilites;
  el('mc-proba-table').innerHTML = s.probabilites ? tableRisqueMonteCarlo(scenarios, s) : '';

  // Passé puis avenir sur le même axe ; les deux se rejoignent au dernier cours
  const nav = appState.data.courbe_nav || {}, n = Math.min(recul, (nav.dates || []).length);
  const datesPassees = n ? nav.dates.slice(-n) : [String(appState.data.date || appState.data.genere_le || '').slice(0, 10)], passe = n ? nav.valeurs.slice(-n) : [depart];
  const dates = [...datesPassees, ...joursDeBourseApres(datesPassees[datesPassees.length - 1], jours)];
  const vide = Array(passe.length - 1).fill(null), avenir = cle => [...vide, depart, ...s[cle].slice(0, jours)];
  const couleur = couleurCourbe(passe[passe.length - 1] - passe[0]), etendue = etendueJours(dates);
  el('mc-dot-passe').style.background = `var(${couleur})`;
  decrireGraphique('monteCarloChart', `Scénario ${s.nom}, à ${duree} : médiane ${formatEuro(a('p50'), 0)}, 8 cas sur 10 entre ${formatEuro(a('p10'), 0)} et ${formatEuro(a('p90'), 0)}, pour ${formatEuro(depart, 0)} aujourd’hui`);
  const bord = { borderColor: cv('--c-bench-expo'), borderWidth: 1.5, borderDash: [4, 4], pointRadius: 0 };
  monteCarloChart = new Chart(el('monteCarloChart').getContext('2d'), {
    type: 'line',
    data: { labels: dates, datasets: [
      { label: 'Haut (1 cas sur 10 fait mieux)', data: avenir('p90'), ...bord, fill: '+2', backgroundColor: cva('--c-bench-expo', 0.14) },
      { label: 'Médiane', data: avenir('p50'), borderColor: cv('--c-neutral'), borderWidth: 2.2, fill: false, pointRadius: 0 },
      { label: 'Bas (1 cas sur 10 fait pire)', data: avenir('p10'), ...bord, fill: false },
      { label: 'Courbe reconstituée', data: passe, borderColor: cv(couleur), borderWidth: 2.2, fill: false, pointRadius: 0 }
    ] },
    options: {
      responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { display: false }, tooltip: { callbacks: { title: c => fmtJour(c[0].label), label: c => ` ${c.dataset.label} : ${formatEuro(c.parsed.y, 0)}` } } },
      scales: {
        x: { grid: { display: false }, ticks: { color: cv('--c-axe'), maxTicksLimit: 8, maxRotation: 0, callback: (_v, i) => fmtDateAxe(dates[i], etendue) } },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: cv('--c-axe'), callback: v => formatEuro(v, 0) } }
      }
    }
  });
}

document.getElementById('mc-corps').addEventListener('click', (e) => {
  const scenario = e.target.closest('[data-scn]'), horizon = e.target.closest('[data-horizon]');
  if (scenario) appState.mcScenario = scenario.dataset.scn;
  if (horizon) horizonMC = Number(horizon.dataset.horizon);
  if (scenario || horizon) renderMonteCarlo();
});
