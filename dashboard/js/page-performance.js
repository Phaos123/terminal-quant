// --- PAGE PERFORMANCE : courbe reconstituée et indices (la réelle est dans performance-reelle.js), évolution entre les rapports, dividendes ---
// (l'évolution entre les rapports est dessinée par loadHistory, une fois l'historique lu)
function hydratePerformance() {
  renderPerformanceReelle();
  renderNavChart();
  renderDividends();
}

// --- Courbe reconstituée (NAV) : poids actuels appliqués au passé ---
// Gestion des boutons d'horizon temporel (5J, 1M, 6M, 1A, 3A, MAX)
document.querySelectorAll('.time-btn[data-per]').forEach(btn => {
  btn.addEventListener('click', () => {
    appState.currentNavPeriod = btn.getAttribute('data-per') || 'MAX';
    renderNavChart();
  });
});

const JOURS_PERIODE = { '5J': 7, '1M': 31, '6M': 182, '1A': 365, '3A': 365 * 3 };

// Un horizon plus long que l'historique donnerait la même courbe que « Max » sous un autre nom : il est désactivé.
// Tolérance de 10 % : un an de cours couvre 364 jours ou un peu moins (week-ends, jours fériés).
function majHorizonsDisponibles(dates) {
  const jours = Math.round(etendueJours(dates));
  const nb = (n, mot, s = 's') => `${n} ${mot}${n > 1 ? s : ''}`;
  const duree = jours >= 330 ? nb(Math.round(jours / 365), 'an') : (jours >= 45 ? nb(Math.round(jours / 30.4), 'mois', '') : nb(jours, 'jour'));
  document.querySelectorAll('.time-btn[data-per]').forEach(b => {
    const trop = (JOURS_PERIODE[b.dataset.per] || 0) * 0.9 > jours;
    b.disabled = trop;
    b.title = trop ? (jours ? `Historique disponible : ${duree}` : 'Historique indisponible') : '';
  });
  const choisi = document.querySelector(`.time-btn[data-per="${appState.currentNavPeriod}"]`);
  if (choisi && choisi.disabled) appState.currentNavPeriod = 'MAX';
  choisirBouton('.time-btn[data-per]', 'per', appState.currentNavPeriod);
}

function filterNavByPeriod(dates, values, period, bench, expo) {
  const brut = { dates: dates || [], values: values || [], bench: bench || null, expo: expo || null };
  if (!dates || !values || dates.length !== values.length || dates.length <= 1) return brut;
  if (period === 'MAX') return brut;

  const limitDays = JOURS_PERIODE[period] || 365 * 10;
  const lastDate = new Date(dates[dates.length - 1]);
  const cutoff = new Date(lastDate.getTime() - limitDays * 24 * 3600 * 1000);

  let keep = [];
  for (let i = 0; i < dates.length; i++) {
    if (new Date(dates[i]) >= cutoff) keep.push(i);
  }
  if (keep.length <= 1) keep = dates.map((_, i) => i).slice(-5);
  return {
    dates: keep.map(i => dates[i]),
    values: keep.map(i => values[i]),
    bench: bench ? keep.map(i => bench[i]) : null,
    expo: expo ? keep.map(i => expo[i]) : null
  };
}

function renderNavChart() {
  const courbe = (appState.data && appState.data.courbe_nav) || {};
  majHorizonsDisponibles(courbe.dates || []);
  // Benchmark réel uniquement : courbe_nav.benchmark = { nom, valeurs[] } aligné sur courbe_nav.dates
  const bm = courbe.benchmark;
  const bmValide = !!(bm && Array.isArray(bm.valeurs) && bm.valeurs.length === (courbe.dates || []).length);
  // Même indice avec autant de liquidités que le portefeuille, calculé par Python (data_loader.indice_exposition_egale)
  const ex = bmValide ? (appState.derived || {}).indice_exposition_egale : null;
  const { dates, values, bench, expo } = filterNavByPeriod(courbe.dates || [], courbe.valeurs || [], appState.currentNavPeriod, bmValide ? bm.valeurs : null, ex && ex.valeurs);

  const canvas = document.getElementById('performanceChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (perfChart) perfChart.destroy();

  const textColor = cv('--c-axe');
  const gridColor = cv('--c-grid');

  // Indices rebasés sur la valeur de départ de la période affichée (comparaison à base égale)
  const debut = serie => (serie || []).find(v => isNum(v) && v > 0) || null;
  const rebaser = serie => { const b = debut(serie); return b && values.length ? serie.map(v => isNum(v) ? values[0] * v / b : null) : null; };
  const benchmarkVals = rebaser(bench), expoVals = rebaser(expo);
  const bmLabel = (bm && bm.nom) ? String(bm.nom) : 'Benchmark', expoLabel = `${bmLabel} à exposition égale`;
  const legende = (id, serie, nom) => {
    document.getElementById(`legend-${id}`).style.display = serie ? '' : 'none';
    document.getElementById(`legend-${id}-name`).textContent = nom;
  };
  legende('benchmark', benchmarkVals, bmLabel);
  legende('expo', expoVals, expoLabel);
  if (expoVals) document.getElementById('legend-expo').title = `L’indice tenu comme votre portefeuille : ${fmtPct(ex.part_investie_pct, 1)} investis, le reste en liquidités sans rendement.`;

  // Performance de la période sélectionnée pour clarification immédiate
  const v0 = values[0];
  const vEnd = values[values.length - 1];
  const portPerf = (v0 && vEnd) ? ((vEnd - v0) / v0) * 100 : null;
  const portEl = document.getElementById('legend-port-perf');
  if (portEl) {
    portEl.textContent = portPerf !== null ? `(${fmtPctSigne(portPerf, 2)})` : '';
    portEl.style.color = couleurGain(portPerf);
  }
  const couleur = couleurCourbe(portPerf);  // verte ou rouge selon la période affichée
  document.getElementById('legend-port-dot').style.background = `var(${couleur})`;

  [['legend-bm-perf', bench], ['legend-expo-perf', expo]].forEach(([id, serie]) => {
    const b = debut(serie), fin = serie && serie.length ? serie[serie.length - 1] : null, el = document.getElementById(id);
    const perf = b && fin ? (fin / b - 1) * 100 : null;
    el.textContent = perf !== null ? `(${fmtPctSigne(perf, 2)})` : '';
    el.style.color = couleurGain(perf);
  });

  const resume = [['Poids actuels', values], [bmLabel, benchmarkVals], [expoLabel, expoVals]].filter(([, v]) => v && isNum(v[0]) && isNum(v[v.length - 1]))
    .map(([nom, v]) => `${nom} ${fmtPctSigne((v[v.length - 1] / v[0] - 1) * 100, 2)}`).join(', ');
  decrireGraphique('performanceChart', dates.length ? `Courbe reconstituée du ${fmtJour(dates[0])} au ${fmtJour(dates[dates.length - 1])} : ${resume}` : 'Courbe reconstituée indisponible');
  perfChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels: dates,
      datasets: [
        {
          label: 'Poids actuels',
          data: values,
          borderColor: cv(couleur),
          backgroundColor: degrade(couleur),
          pointFinal: couleur,
          borderWidth: 2.2,
          fill: 'start',
          tension: 0.35,
          pointRadius: 0,
          pointHoverRadius: 5,
          pointHoverBackgroundColor: cv(couleur)
        },
        ...(benchmarkVals ? [{
          label: bmLabel,
          data: benchmarkVals,
          borderColor: cv('--c-bench'),
          borderWidth: 1.6,
          borderDash: [5, 5],
          fill: false,
          spanGaps: true,
          tension: 0.3,
          pointRadius: 0
        }] : []),
        ...(expoVals ? [{
          label: expoLabel,
          data: expoVals,
          borderColor: cv('--c-bench-expo'),
          borderWidth: 1.8,
          borderDash: [2, 3],
          fill: false,
          spanGaps: true,
          tension: 0.3,
          pointRadius: 0
        }] : [])
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: 10 } },
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            title: (items) => items.length ? fmtJour(dates[items[0].dataIndex]) : '',
            label: (ctx) => {
              const val = ctx.parsed.y;
              const baseVal = ctx.dataset.data.find(isNum);
              let perfStr = '';
              if (baseVal && isNum(val)) {
                const p = ((val - baseVal) / baseVal) * 100;
                perfStr = ` (${fmtPctSigne(p, 2)})`;
              }
              return ` ${ctx.dataset.label} : ${formatEuro(val, 2)}${perfStr}`;
            }
          }
        }
      },
      scales: {
        x: {
          grid: { display: false },
          ticks: {
            color: textColor, font: { size: 10 }, maxTicksLimit: 7, maxRotation: 0,
            callback: (_v, i) => fmtDateAxe(dates[i], etendueJours(dates))
          }
        },
        y: {
          grid: { color: gridColor },
          ticks: {
            color: textColor,
            font: { size: 10 },
            callback: (val) => fr(val / 1000, 1) + '\u00a0k€'
          }
        }
      }
    }
  });
}

// --- Évolution entre les rapports ---
appState.history = [];
appState.histMetric = 'valeur_totale';
const HIST_METRICS = {
  valeur_totale: { label: 'Valeur totale', fmt: v => formatEuro(v, 0) },
  performance_globale: { label: 'Performance', fmt: v => fmtPct(v, 2) },
  sharpe: { label: 'Sharpe (1 an, peu fiable)', fmt: v => fmtNum(v, 2) },
  volatilite: { label: 'Volatilité', fmt: v => fmtPct(v, 2) },
  var95: { label: 'VaR historique 95 %', fmt: v => fmtPct(v, 2) },
  max_drawdown: { label: 'Baisse maximale', fmt: v => fmtPct(v, 2) },
  revenu_dividendes: { label: 'Revenu dividendes', fmt: v => formatEuro(v, 0) }
};

async function loadHistory() {
  try {
    const h = (window.pywebview && window.pywebview.api && window.pywebview.api.get_history) ? await window.pywebview.api.get_history() : [];
    appState.history = Array.isArray(h) ? h : [];
  } catch (err) { console.error('[Historique]', err); appState.history = []; }
  renderHistory();
}

// Instant d'un rapport, en heure locale ; midi si son heure est inconnue
function instantRapport(r) {
  const t = r.moment ? new Date(r.moment.length > 10 ? r.moment : `${r.moment}T12:00:00`).getTime() : NaN;
  return isNaN(t) ? null : t;
}

// Graduations d'un axe de temps réel (Chart.js demande sinon une bibliothèque de dates) : heures, jours ou débuts de
// mois ronds, avec le pas le plus fin qui donne au plus `max` graduations
function graduationsTemps(debut, fin, max = 8) {
  const HEURE = 3600000, JOUR = 24 * HEURE;
  const serie = (depart, avancer) => {
    const t = [], d = new Date(depart);
    for (; d.getTime() <= fin && t.length <= max; avancer(d)) if (d.getTime() >= debut) t.push(d.getTime());
    return t;
  };
  const minuit = new Date(debut); minuit.setHours(0, 0, 0, 0);
  const pas = [
    ...(fin - debut <= 2 * JOUR ? [1, 3, 6, 12].map(n => ({ unite: 'heure', liste: () => serie(minuit, d => d.setHours(d.getHours() + n)) })) : []),
    ...[1, 2, 7, 14].map(n => ({ unite: 'jour', liste: () => serie(minuit, d => d.setDate(d.getDate() + n)) })),
    ...[1, 2, 3, 6, 12].map(n => ({ unite: 'mois', liste: () => serie(new Date(minuit.getFullYear(), 0, 1), d => d.setMonth(d.getMonth() + n)) }))
  ];
  for (const p of pas) {
    const liste = p.liste();
    if (liste.length <= max) return { unite: p.unite, liste };
  }
  return { unite: 'mois', liste: [debut, fin] };  // plusieurs décennies
}

function renderHistory() {
  const H = appState.history || [], retenus = H.filter(r => !r.exclu && instantRapport(r) !== null), nbExclus = H.filter(r => r.exclu).length;
  const sel = document.getElementById('hist-metrics'), table = document.getElementById('hist-table');
  const wrap = document.getElementById('hist-chart-wrap'), sub = document.getElementById('hist-subtitle');
  redessinerAvecFocus(sel, Object.entries(HIST_METRICS).map(([k, v]) => `<button type="button" class="mc-scn-btn ${k === appState.histMetric ? 'active' : ''}" data-hm="${k}" aria-pressed="${k === appState.histMetric}">${v.label}</button>`).join(''));
  if (historyChart) { historyChart.destroy(); historyChart = null; }
  const exclus = nbExclus ? ` · ${nbExclus} exclu${nbExclus > 1 ? 's' : ''}` : '';
  if (retenus.length < 2) {
    wrap.style.display = 'none';
    sub.textContent = (retenus.length === 1 ? 'Un seul rapport sur la courbe : elle apparaîtra à partir de deux.' : 'Aucun rapport à afficher.') + exclus;
  } else {
    wrap.style.display = '';
    sub.textContent = `${retenus.length} rapports sur la courbe${exclus}. L’écart entre deux points est proportionnel au temps écoulé.`;
    const met = HIST_METRICS[appState.histMetric], txt = cv('--c-axe');
    const points = retenus.map(r => ({ x: instantRapport(r), y: isNum(r[appState.histMetric]) ? r[appState.histMetric] : null }));
    const connus = points.filter(p => p.y !== null), extremes = [connus[0], connus[connus.length - 1]];
    decrireGraphique('historyChart', `${met.label} : ${connus.length ? extremes.map(p => `${met.fmt(p.y)} le ${_dateJour.format(p.x)}`).join(', puis ') : 'aucune donnée'}`);
    const debut = points[0].x, fin = points[points.length - 1].x, grad = graduationsTemps(debut, fin);
    const format = { heure: _dateHeure, jour: _dateJour, mois: _dateMois }[grad.unite];
    historyChart = new Chart(document.getElementById('historyChart').getContext('2d'), {
      type: 'line',
      // Segments droits : une courbe lissée inventerait des valeurs entre deux rapports éloignés
      data: { datasets: [{ label: met.label, data: points, borderColor: cv('--c-main'), backgroundColor: degrade('--c-main', 0.22), fill: 'start', spanGaps: true, tension: 0, pointRadius: 3, clip: 6, borderWidth: 2, pointFinal: '--c-main' }] },
      options: {
        responsive: true, maintainAspectRatio: false, layout: { padding: { right: 10 } },
        interaction: { mode: 'nearest', axis: 'x', intersect: false },
        plugins: { legend: { display: false }, tooltip: { callbacks: { title: i => i.length ? fmtMoment(retenus[i[0].dataIndex].moment) : '', label: c => ` ${met.label} : ${met.fmt(c.parsed.y)}` } } },
        scales: {
          x: {
            type: 'linear', min: debut, max: fin, grid: { display: false },
            afterBuildTicks: axe => { axe.ticks = grad.liste.map(value => ({ value })); },
            ticks: { color: txt, maxRotation: 0, callback: v => format.format(new Date(v)) }
          },
          y: { grid: { color: cv('--c-grid') }, ticks: { color: txt, callback: v => met.fmt(v) } }
        }
      }
    });
  }
  const cols = ['valeur_totale', 'performance_globale', 'sharpe', 'volatilite', 'var95', 'revenu_dividendes'];
  redessinerAvecFocus(table, `<thead><tr><th>Rapport</th>${cols.map(c => `<th>${HIST_METRICS[c].label}</th>`).join('')}<th>Lignes</th><th>Courbe</th></tr></thead><tbody>${
    [...H].reverse().map(r => `<tr class="${r.exclu ? 'rapport-exclu' : ''}"><td class="cell-mono">${escapeHtml(fmtMoment(r.moment))}</td>${cols.map(c => `<td class="cell-mono">${isNum(r[c]) ? HIST_METRICS[c].fmt(r[c]) : '—'}</td>`).join('')}<td class="cell-mono">${fmtNum(r.nb_positions, 0)}</td><td><button type="button" class="btn-table-action" data-rapport="${escapeHtml(r.fichier)}" data-exclure="${r.exclu ? '' : '1'}" aria-label="${r.exclu ? 'Rétablir' : 'Exclure'} le rapport du ${escapeHtml(fmtMoment(r.moment))}">${r.exclu ? 'Rétablir' : 'Exclure'}</button></td></tr>`).join('')}</tbody>`);
}

// Exclure ou rétablir un rapport : Python ne modifie que la liste des exclus et recalcule la comparaison de l'accueil
async function basculerRapport(bouton) {
  const rendreFocus = memoriserFocus(document.getElementById('hist-table'));
  bouton.disabled = true;
  try {
    const res = await window.pywebview.api.set_report_excluded(bouton.dataset.rapport, bouton.dataset.exclure === '1');
    if (!res || !res.success) throw new Error((res && res.error) || 'Modification impossible.');
    appState.history = res.historique;
    appState.derived = res.derived;
    renderHistory();
    hydrateAccueil();
  } catch (err) {
    bouton.disabled = false;
    alert((err && err.message) || 'Modification impossible.');
  }
  rendreFocus();
}

document.getElementById('hist-metrics').addEventListener('click', (e) => {
  const b = e.target.closest('[data-hm]');
  if (b) { appState.histMetric = b.dataset.hm; renderHistory(); }
});
document.getElementById('hist-table').addEventListener('click', (e) => {
  const b = e.target.closest('[data-rapport]');
  if (b) basculerRapport(b);
});

// --- Dividendes ---
sortState.divs = { key: null, dir: 1 };
const DIV_SORT = {
  ticker: l => l.ticker, nom: l => l.nom, statut: l => l.statut, div: l => toNum(l.dividende_12m_par_action),
  dernier: l => l.dernier_versement, rendement: l => toNum(l.rendement_courant_pct), yoc: l => toNum(l.yoc_pct),
  revenu: l => toNum(l.revenu_annuel_eur)
};
const DIV_COLS = ['ticker', 'nom', 'statut', 'div', 'dernier', 'rendement', 'yoc', 'revenu'];

function renderDividends() {
  const dv = (appState.data && appState.data.dividendes) || null;
  const set = (id, t) => { const e = document.getElementById(id); if (e) e.textContent = t; };
  const tbody = document.getElementById('div-tbody');
  const help = document.getElementById('div-help');
  if (!tbody) return;
  if (!dv || dv.erreur || !Array.isArray(dv.lignes)) {
    ['div-total', 'div-yield', 'div-coverage'].forEach(id => set(id, '—'));
    tbody.innerHTML = '';
    if (help) help.textContent = dv && dv.erreur ? `Dividendes indisponibles : ${dv.erreur}` : "Ce rapport ne contient pas de dividendes : actualisez le rapport pour les récupérer.";
    return;
  }
  set('div-total', isNum(dv.revenu_annuel_eur) ? formatEuro(dv.revenu_annuel_eur, 0) : '—');
  set('div-yield', fmtPct(dv.rendement_portefeuille_pct, 2));
  set('div-coverage', fmtPct(dv.couverture_pct, 0));
  set('div-subtitle', `${dv.source || 'Source inconnue'} — hypothèse : les versements se répètent à l'identique.`);
  const rows = sortRows(dv.lignes, sortState.divs, DIV_SORT, (a, b) => (b.revenu_annuel_eur || 0) - (a.revenu_annuel_eur || 0));
  const statut = { verse: ['pill-neutral', 'versé'], aucun: ['pill-amber', 'aucun versement'], indisponible: ['pill-fort', 'indisponible'] };
  tbody.innerHTML = rows.map(l => {
    const [cls, lib] = statut[l.statut] || ['pill-amber', escapeHtml(l.statut)];
    return `<tr>
      <td class="cell-mono" style="font-weight:500;">${escapeHtml(l.ticker)}</td>
      <td>${escapeHtml(l.nom)}</td>
      <td><span class="pill-badge ${cls}">${lib}</span></td>
      <td class="cell-mono">${isNum(l.dividende_12m_par_action) ? formatEuro(l.dividende_12m_par_action, 2) : '—'}</td>
      <td class="cell-mono">${escapeHtml(fmtJour(l.dernier_versement))}</td>
      <td class="cell-mono">${fmtPct(l.rendement_courant_pct, 2)}</td>
      <td class="cell-mono">${fmtPct(l.yoc_pct, 2)}</td>
      <td class="cell-mono" style="font-weight:500;">${isNum(l.revenu_annuel_eur) ? formatEuro(l.revenu_annuel_eur, 0) : '—'}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="8">Aucune ligne suivie dans ce rapport.</td></tr>';
  if (help) help.textContent = "« Aucun versement » : typiquement un ETF capitalisant (les dividendes sont réinvestis dans le cours). « Indisponible » : montant inconnu, jamais compté comme zéro.";
}

setupSortableTable('div-table', 'divs', DIV_COLS, () => renderDividends());
