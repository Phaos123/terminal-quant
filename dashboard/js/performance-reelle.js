// --- PERFORMANCE RÉELLE (page Performance) : tirée du journal des transactions par performance_reelle.py ---
// Tout est calculé par Python à la génération du rapport ; sans journal, les deux blocs restent cachés.
let reelChart = null;
appState.vueReelle = 'euros';
sortState.reel = { key: null, dir: 1 };
const REEL_COLS = ['ticker', 'nom', 'etat', 'realise', 'latent', 'dividendes', 'frais', 'resultat'];
const elReel = nom => document.getElementById(`reel-${nom}`);
const pctSigne = (v, d = 1) => fmtGain(v, x => fmtPct(x, d));
const euroSigne = v => fmtGain(v, x => formatEuro(x));

function renderPerformanceReelle() {
  const p = (appState.data || {}).performance_reelle, aJour = !journal.charge || !p || p.journal_version === journal.version;
  const saisi = journal.lignes.length > 0, calcule = !!(p && !p.erreur);
  document.getElementById('reel-panel').hidden = !p && !saisi;
  document.getElementById('reel-lignes-panel').hidden = !calcule;
  elReel('contenu').hidden = !calcule;
  if (reelChart) { reelChart.destroy(); reelChart = null; }
  const avis = [];
  if (!p && saisi) avis.push('Ce rapport a été généré sans votre journal. Cliquez sur « Actualiser le rapport » pour calculer votre performance réelle.');
  else if (p && !aJour) avis.push('Le journal a changé depuis ce rapport. Cliquez sur « Actualiser le rapport » pour mettre ces chiffres à jour.');
  if (p && p.erreur) avis.push(`Performance réelle indisponible. ${p.erreur}`);
  if (calcule) {
    avis.push(...p.messages);
    // Au-delà de 1 € et de 0,1 % : les deux valeurs peuvent venir de cours téléchargés à quelques secondes d'écart
    const rapport = ((appState.data || {}).metriques_globales || {}).valeur_totale, ecart = isNum(rapport) && isNum(p.valeur_finale) ? p.valeur_finale - rapport : 0;
    if (Math.abs(ecart) > Math.max(1, rapport * 0.001)) avis.push(`Le journal donne ${formatEuro(p.valeur_finale)}, le rapport ${formatEuro(rapport)} d’après positions.csv. Voir « Rapprochement avec positions.csv », page Positions.`);
  }
  elReel('avis').innerHTML = avis.map(a => `<p>${escapeHtml(a)}</p>`).join('');
  elReel('sous-titre').textContent = calcule ? `D’après votre journal, du ${fmtJour(p.debut)} au ${fmtJour(p.fin)}, liquidités comprises.` : 'D’après votre journal des transactions.';
  if (!calcule) return;
  renderChiffresReels(p);
  renderCourbeReelle(p);
  renderLignesReelles();
}

function renderChiffresReels(p) {
  const r = p.resultat, i = p.indice, nom = i ? escapeHtml(i.nom || 'indice') : '';
  // À partir d'un an, le taux annuel d'abord ; avant, seulement celui de la période
  const taux = (b, cle) => p.annualisable ? `${pctSigne(b[`${cle}_annuel_pct`])}${isNum(b[`${cle}_annuel_pct`]) ? ' <small>par an</small>' : ''}` : pctSigne(b[`${cle}_pct`]);
  const total = (b, cle) => !isNum(b[`${cle}_pct`]) ? 'non calculable, voir ci-dessus' : (p.annualisable ? `${pctSigne(b[`${cle}_pct`])} au total` : `sur ${p.jours} jours, non annualisé`);
  elReel('chiffres').innerHTML = [
    ['Résultat total', euroSigne(r.total), 'depuis le début du suivi, avant impôt'],
    ['Rendement des placements (TWR)', taux(p, 'twr'), `${total(p, 'twr')} · sans l’effet des versements`],
    ['Rendement de votre argent (TRI)', taux(p, 'tri'), `${total(p, 'tri')} · selon la date des versements`],
    ['Écart avec l’indice', i ? fmtGain(i.ecart_points, v => `${fr(v, 1)}\u00a0pts`) : '—', i ? `TWR de ${nom} : ${pctSigne(i.twr_pct)}${p.annualisable ? `, soit ${pctSigne(i.twr_annuel_pct)} par an` : ''}` : 'indice indisponible']
  ].map(([titre, valeur, aide]) => `<div class="mc-stat-card"><div class="mc-stat-title">${titre}</div><div class="mc-stat-val">${valeur}</div><div class="mc-stat-sub">${aide}</div></div>`).join('');

  const terme = (signe, titre, valeur, classe = '') => `${signe ? `<span class="reel-signe" aria-hidden="true">${signe}</span>` : ''}<div class="reel-terme ${classe}"><span>${titre}</span><strong class="cell-mono">${valeur}</strong></div>`;
  elReel('decomposition').innerHTML = terme('', 'Gains réalisés', euroSigne(r.realise)) + terme('+', 'Gains latents', euroSigne(r.latent))
    + terme('+', 'Dividendes et intérêts', formatEuro(r.dividendes)) + terme('−', 'Frais isolés', formatEuro(r.frais_isoles)) + terme('=', 'Résultat total', euroSigne(r.total), 'reel-total');

  const phrases = [];
  if (isNum(r.total) && isNum(p.valeur_finale)) phrases.push(`Contrôle : valeur finale ${formatEuro(p.valeur_finale)} − apports nets ${formatEuro(p.apports_nets)} = ${formatEuro(r.total)}.`);
  phrases.push(`Les frais d’achat et de vente (${formatEuro(r.frais_transactions)}) sont déjà déduits des gains.`);
  if (isNum(p.gain_avant_suivi) && Math.abs(p.gain_avant_suivi) >= 0.01) phrases.push(`Le résultat compte ${formatEuro(p.gain_avant_suivi)} de plus-value déjà acquise par vos positions initiales ; le TWR et le TRI partent de leur valeur au début du suivi.`);
  if (i && isNum(i.valeur_simulee)) {
    const e = i.ecart_eur, compare = !isNum(e) ? '' : (Math.abs(e) < 0.01 ? ', comme votre portefeuille' : `, soit ${formatEuro(Math.abs(e), 0)} de ${e > 0 ? 'moins' : 'plus'} que votre portefeuille`);
    const tri = p.annualisable ? i.tri_annuel_pct : i.tri_pct;
    phrases.push(`Les mêmes versements placés dans ${i.nom || 'l’indice'} aux mêmes dates vaudraient ${formatEuro(i.valeur_simulee, 0)}${compare}${isNum(tri) ? ` (TRI de ${fmtPct(tri, 1)}${p.annualisable ? ' par an' : ''})` : ''}.`);
  }
  elReel('notes').textContent = phrases.join(' ');
}

function renderCourbeReelle(p) {
  const c = p.courbe, euros = appState.vueReelle === 'euros', nomIndice = (p.indice && p.indice.nom) || 'Indice';
  choisirBouton('#reel-vues [data-vue]', 'vue', appState.vueReelle);
  const series = (euros ? [
    ['Valeur réelle', c.valeurs, '--c-reel', {}],
    ['Apports nets', c.apports, '--c-neutral', { borderWidth: 1.3, stepped: true }],
    [`Mêmes versements dans ${nomIndice}`, c.simulation, '--c-bench', { borderDash: [5, 5] }]
  ] : [
    ['Portefeuille (TWR)', c.twr, '--c-reel', {}],
    [`${nomIndice}, dividendes réinvestis`, c.indice, '--c-bench', { borderDash: [5, 5] }]
  ]).filter(([, v]) => v && v.some(isNum));
  const f = v => euros ? formatEuro(v, 0) : fmtPctSigne(v);
  elReel('legende').innerHTML = series.map(([nom, v, couleur]) => {
    const fin = v[v.length - 1];
    return `<div class="legend-item"><span class="dot" style="background: var(${couleur});"></span> ${escapeHtml(nom)} <strong>${isNum(fin) ? f(fin) : '—'}</strong></div>`;
  }).join('');
  const x = c.dates.map(d => new Date(`${d}T12:00:00`).getTime()), debut = x[0], fin = x[x.length - 1];
  document.getElementById('reel-courbe-wrap').hidden = !series.length || debut === fin;
  if (!series.length || debut === fin) return;
  const grad = graduationsTemps(debut, fin), format = { heure: _dateHeure, jour: _dateJour, mois: _dateMois }[grad.unite], axe = cv('--c-axe');
  decrireGraphique('reelChart', `Du ${fmtJour(c.dates[0])} au ${fmtJour(c.dates[c.dates.length - 1])}, valeurs finales : ${series.map(([nom, v]) => `${nom} ${isNum(v[v.length - 1]) ? f(v[v.length - 1]) : 'inconnue'}`).join(', ')}`);
  reelChart = new Chart(document.getElementById('reelChart').getContext('2d'), {
    type: 'line',
    data: {
      datasets: series.map(([label, valeurs, couleur, options]) => ({
        // Un jour de valeur inconnue coupe la courbe : le relier inventerait des valeurs
        label, data: valeurs.map((y, k) => ({ x: x[k], y })), borderColor: cv(couleur), backgroundColor: couleur === '--c-reel' ? degrade(couleur, 0.24) : cv(couleur),
        fill: couleur === '--c-reel' ? 'start' : false, pointFinal: couleur === '--c-reel' ? couleur : null, borderWidth: couleur === '--c-reel' ? 2.2 : 1.6, tension: 0, pointRadius: 0, pointHoverRadius: 4,
        pointHoverBackgroundColor: cv(couleur), spanGaps: false, ...options
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false, layout: { padding: { right: 10 } },
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            title: i => i.length ? _dateJour.format(new Date(i[0].parsed.x)) : '',
            label: i => ` ${i.dataset.label} : ${isNum(i.parsed.y) ? f(i.parsed.y) : '—'}`
          }
        }
      },
      scales: {
        x: {
          type: 'linear', min: debut, max: fin, grid: { display: false }, afterBuildTicks: a => { a.ticks = grad.liste.map(value => ({ value })); },
          ticks: { color: axe, maxRotation: 0, callback: v => format.format(new Date(v)) }
        },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: axe, callback: v => euros ? `${fr(v / 1000, 1)}\u00a0k€` : fmtPct(v, 0) } }
      }
    }
  });
}

function renderLignesReelles() {
  const p = (appState.data || {}).performance_reelle;
  if (!p || p.erreur) return;
  const rows = sortRows(p.lignes, sortState.reel, {
    ticker: l => l.ticker, nom: l => l.nom, etat: l => l.detenue ? 'Détenue' : 'Vendue', realise: l => l.ventes ? l.realise : null, latent: l => l.detenue ? l.latent : null,
    dividendes: l => l.dividendes, frais: l => l.frais, resultat: l => l.resultat
  }, (a, b) => (b.ventes > 0) - (a.ventes > 0) || (b.resultat ?? -Infinity) - (a.resultat ?? -Infinity));  // d'abord les lignes qui ont des ventes
  const sans = texte => `<span class="reel-sans">${texte}</span>`;
  elReel('tbody').innerHTML = rows.map(l => `<tr>
      <td class="cell-mono" style="font-weight:500;">${escapeHtml(l.ticker)}</td>
      <td>${escapeHtml(l.nom || '—')}</td>
      <td><span class="pill-badge ${l.detenue ? 'pill-blue' : 'pill-neutral'}">${l.detenue ? 'Détenue' : 'Vendue'}</span></td>
      <td class="cell-mono">${l.ventes ? euroSigne(l.realise) : sans('aucune vente')}</td>
      <td class="cell-mono">${l.detenue ? euroSigne(l.latent) : sans('aucun titre')}</td>
      <td class="cell-mono">${formatEuro(l.dividendes)}</td>
      <td class="cell-mono">${formatEuro(l.frais)}</td>
      <td class="cell-mono" style="font-weight:500;">${euroSigne(l.resultat)}</td>
    </tr>`).join('');
  const h = p.hors_lignes, r = p.resultat;
  elReel('tfoot').innerHTML = (h.dividendes || h.frais ? `<tr><td></td><td colspan="4">Intérêts et frais sans titre</td><td class="cell-mono">${formatEuro(h.dividendes)}</td><td class="cell-mono">${formatEuro(h.frais)}</td><td class="cell-mono">${euroSigne(h.dividendes - h.frais)}</td></tr>` : '')
    + `<tr class="reel-ligne-total"><td></td><td colspan="2">Total</td><td class="cell-mono">${euroSigne(r.realise)}</td><td class="cell-mono">${euroSigne(r.latent)}</td><td class="cell-mono">${formatEuro(r.dividendes)}</td><td class="cell-mono">${formatEuro(r.frais_isoles)}</td><td class="cell-mono">${euroSigne(r.total)}</td></tr>`;
}

document.getElementById('reel-vues').addEventListener('click', (e) => {
  const b = e.target.closest('[data-vue]');
  if (!b) return;
  appState.vueReelle = b.dataset.vue;
  if (reelChart) { reelChart.destroy(); reelChart = null; }
  renderCourbeReelle(appState.data.performance_reelle);
});
setupSortableTable('reel-table', 'reel', REEL_COLS, renderLignesReelles);
