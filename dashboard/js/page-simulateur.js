// --- PAGE SIMULATEUR : simulateur de poids (rééquilibrage : reequilibrage.js) ---
function hydrateSimulateur() {
  renderSimulator(poidsSimules());
  chargerCibles();
}

// Simulateur : poids en % de la valeur totale, le cash est la variable d'ajustement. `avecNulles` : garde aussi les lignes de
// quantité nulle, que le rééquilibrage peut acheter
function buildSimModel(avecNulles = false) {
  const data = appState.data || {}, mg = data.metriques_globales || {};
  const vt = isNum(mg.valeur_totale) && mg.valeur_totale > 0 ? mg.valeur_totale : null;
  const corr = data.matrice_correlation || {};
  const idx = new Map((corr.tickers || []).map((t, i) => [t, i]));
  const core = new Set((appState.derived && appState.derived.core_tickers) || []);
  const yields = new Map(((data.dividendes && data.dividendes.lignes) || []).map(l => [l.ticker, l]));
  const map = new Map();
  (data.positions || []).forEach(p => {
    const t = String(p.ticker || '').trim();
    if (!t || t.toUpperCase() === 'CASH' || String(p.type || '').toLowerCase() === 'cash') return;
    if (!map.has(t)) map.set(t, { ticker: t, nom: p.nom, valeur: 0, beta: isNum(p.beta) ? p.beta : null, vol: isNum(p.volatilite_pct) ? p.volatilite_pct / 100 : null });
    if (isNum(p.valeur)) map.get(t).valeur += p.valeur;
  });
  const lines = [...map.values()].filter(l => avecNulles || l.valeur > 0).sort((a, b) => b.valeur - a.valeur);
  lines.forEach(l => {
    l.mi = idx.has(l.ticker) ? idx.get(l.ticker) : -1;
    l.w0 = vt ? l.valeur / vt * 100 : 0;
    l.core = core.has(l.ticker);
    const d = yields.get(l.ticker);
    l.yield = d && d.statut === 'verse' && isNum(d.rendement_courant_pct) ? d.rendement_courant_pct : (d && d.statut === 'aucun' ? 0 : null);
  });
  return { vt, lines, cm: corr.valeurs || [], volReport: isNum(mg.volatilite_portefeuille) ? mg.volatilite_portefeuille : null,
    varReport: isNum(mg.var_95_portefeuille) ? mg.var_95_portefeuille : null };
}

function simCompute(m, w) {
  const L = m.lines, n = L.length;
  // Sans volatilité ou sans corrélations (historique trop court), une ligne n'est pas couverte : son risque est inconnu, pas nul
  const ok = L.map(l => l.mi >= 0 && l.vol !== null && Array.isArray(m.cm[l.mi]) && isNum(m.cm[l.mi][l.mi]));
  const wf = w.map(x => (isNum(x) ? x : 0) / 100);
  const cov = (i, j) => { const c = m.cm[L[i].mi][L[j].mi]; return (isNum(c) ? c : 0) * L[i].vol * L[j].vol; };
  let variance = 0;
  const marg = new Array(n).fill(0);
  for (let i = 0; i < n; i++) {
    if (!ok[i]) continue;
    for (let j = 0; j < n; j++) { if (ok[j]) marg[i] += cov(i, j) * wf[j]; }
    variance += wf[i] * marg[i];
  }
  const sigma = Math.sqrt(Math.max(variance, 0));
  const wInv = w.reduce((a, b) => a + (isNum(b) ? b : 0), 0);
  const wCov = w.reduce((a, b, i) => a + (ok[i] && isNum(b) ? b : 0), 0);
  const rc = L.map((_, i) => (ok[i] && variance > 0) ? wf[i] * marg[i] / variance * 100 : null);
  let bNum = 0, bDen = 0, core = 0, yNum = 0, yDen = 0;
  L.forEach((l, i) => {
    const x = wf[i];
    if (l.beta !== null) { bNum += x * l.beta; bDen += x; }
    if (l.core) core += w[i];
    if (l.yield !== null) { yNum += x * l.yield; yDen += x; }
  });
  const tri = [...w].sort((a, b) => b - a);
  const beta = bDen > 0 ? bNum / bDen : null;
  const dividendeConnu = yDen > 0 ? yNum : null;
  return {
    vol: sigma * 100, var95: 1.645 * sigma / Math.sqrt(252) * 100,
    beta, betaTotal: beta === null ? null : beta * wInv / 100, core, max: tri[0] || 0, top3: tri.slice(0, 3).reduce((a, b) => a + b, 0),
    cash: 100 - wInv, nb: w.filter(x => x > 0.05).length,
    rdt: dividendeConnu, couvertureModele: wInv > 0 ? wCov / wInv * 100 : null, rc
  };
}

// Part du risque avec les poids du rapport (ticker → %), pour le tableau des positions et la fiche ; `couverture` : part de
// l'investi que le modèle couvre
function partsDuRisque() {
  const m = buildSimModel(), r = simCompute(m, m.lines.map(l => l.w0));
  return { parts: new Map(m.lines.map((l, i) => [l.ticker, r.rc[i]])), couverture: r.couvertureModele };
}

// Poids réglés à la main (écart visible avec le poids actuel), par ticker : une actualisation du rapport les conserve
function poidsSimules() {
  const S = appState.sim;
  return new Map(S ? S.m.lines.map((l, i) => [l.ticker, S.w[i], l.w0]).filter(([, w, w0]) => Math.abs(w - w0) >= 0.05) : []);
}

// `conserves` : poids à réappliquer (ticker → %) ; sans lui, retour aux poids actuels
function renderSimulator(conserves = new Map()) {
  const table = document.getElementById('sim-table'), box = document.getElementById('sim-metrics');
  if (!table || !box) return;
  const m = buildSimModel();
  appState.sim = { m, w: m.lines.map(l => conserves.get(l.ticker) ?? l.w0) };
  if (!m.vt || !m.lines.length) {
    table.innerHTML = '';
    box.innerHTML = '<p class="mc-note">Simulateur indisponible : valeur totale ou positions manquantes dans le rapport.</p>';
    return;
  }
  const rows = m.lines.map((l, i) => {
    const w = appState.sim.w[i], smax = Math.max(30, Math.ceil(l.w0 * 2), Math.ceil(w));
    return `<tr data-i="${i}">
      <td class="cell-mono" style="font-weight:500;">${escapeHtml(l.ticker)}</td>
      <td>${escapeHtml(l.nom)}</td>
      <td class="cell-mono">${fmtPct(l.w0, 1)}</td>
      <td><div class="sim-slider-cell">
        <input type="range" min="0" max="${smax}" step="0.1" value="${w.toFixed(1)}" data-i="${i}" aria-label="Poids de ${escapeHtml(l.ticker)}">
        <input type="number" class="sim-num" min="0" max="100" step="0.1" value="${w.toFixed(1)}" data-i="${i}" aria-label="Poids de ${escapeHtml(l.ticker)} en pourcent">
      </div></td>
      <td class="cell-mono" data-delta="${i}">—</td>
      <td class="cell-mono" data-risk="${i}">—</td>
    </tr>`;
  }).join('');
  table.innerHTML = `<thead><tr><th>Ligne</th><th>Nom</th><th>Poids actuel</th><th>Nouveau poids</th><th>Écart (€)</th><th>Part du risque</th></tr></thead>
    <tbody>${rows}<tr class="sim-cash-row"><td class="cell-mono" style="font-weight:500;">CASH</td><td>Liquidités (ajustement)</td>
    <td class="cell-mono" id="sim-cash-before">—</td><td class="cell-mono" id="sim-cash-after">—</td><td class="cell-mono" id="sim-cash-delta">—</td><td>—</td></tr></tbody>`;
  updateSimOutputs();
}

// Rangée « indicateur, avant, après, écart ». `fEcart` : format de la colonne Écart, si différent (l'écart entre deux % se lit en
// points). Écarts sans vert ni rouge : ce ne sont ni des gains ni des pertes
function rangeeIndicateur(nom, a, b, f, fEcart = f) {
  if (!isNum(a) || !isNum(b)) return `<tr><td>${nom}</td><td class="cell-mono">${isNum(a) ? f(a) : '—'}</td><td class="cell-mono">${isNum(b) ? f(b) : '—'}</td><td class="cell-mono">—</td></tr>`;
  const d = b - a;
  return `<tr><td>${nom}</td><td class="cell-mono">${f(a)}</td><td class="cell-mono" style="font-weight:500;">${f(b)}</td><td class="cell-mono">${Math.abs(d) < 0.005 ? '—' : (d >= 0 ? '+' : '−') + fEcart(Math.abs(d))}</td></tr>`;
}
const rangeePct = (nom, a, b, d) => rangeeIndicateur(nom, a, b, v => fmtPct(v, d), v => `${fr(v, d)}\u00a0pts`);

function updateSimOutputs() {
  const S = appState.sim;
  if (!S) return;
  const { m, w } = S;
  const now = simCompute(m, w), base = simCompute(m, m.lines.map(l => l.w0));
  const delta = (a, b) => { const d = a - b; return `${d >= 0 ? '+' : '−'}${fr(Math.abs(d), 1)}`; };
  m.lines.forEach((l, i) => {
    const dEl = document.querySelector(`[data-delta="${i}"]`), rEl = document.querySelector(`[data-risk="${i}"]`);
    const dv = (w[i] - l.w0) / 100 * m.vt;
    if (dEl) dEl.textContent = Math.abs(dv) < 0.5 ? '—' : `${dv >= 0 ? '+' : '−'}${formatEuro(Math.abs(dv), 0)}`;
    if (rEl) rEl.textContent = isNum(now.rc[i]) ? `${fmtPct(now.rc[i], 1)}${isNum(base.rc[i]) && Math.abs(now.rc[i] - base.rc[i]) >= 0.05 ? ` (${delta(now.rc[i], base.rc[i])})` : ''}` : '—';
  });
  const cashEl = document.getElementById('sim-cash-after');
  document.getElementById('sim-cash-before').textContent = fmtPct(base.cash, 1);
  if (cashEl) { cashEl.textContent = fmtPct(now.cash, 1); cashEl.classList.toggle('val-ecart', now.cash < -0.05); }
  const cd = (now.cash - base.cash) / 100 * m.vt;
  document.getElementById('sim-cash-delta').textContent = Math.abs(cd) < 0.5 ? '—' : `${cd >= 0 ? '+' : '−'}${formatEuro(Math.abs(cd), 0)}`;

  const eurVar = v => formatEuro(v / 100 * m.vt, 0);
  const revenu = x => (x === null ? null : x / 100 * m.vt);
  const couv = now.couvertureModele;
  document.getElementById('sim-metrics').innerHTML = `
    ${now.cash < -0.05 ? '<div class="status-banner visible warn" style="position:static;margin-bottom:10px;">Le total dépasse 100 % (cash négatif = levier). Réduisez d’autres lignes.</div>' : ''}
    <table class="glass-table"><thead><tr><th>Indicateur</th><th>Actuel</th><th>Simulé</th><th>Écart</th></tr></thead><tbody>
      ${rangeePct('Volatilité annualisée (modèle)', base.vol, now.vol, 2)}
      ${rangeePct('VaR paramétrique 95 % à 1 jour (%)', base.var95, now.var95, 2)}
      ${rangeeIndicateur('VaR paramétrique 95 % à 1 jour (€)', base.var95, now.var95, eurVar)}
      ${rangeeIndicateur('Bêta investi', base.beta, now.beta, v => fr(v, 2))}
      ${rangeeIndicateur('Bêta total (liquidités à 0)', base.betaTotal, now.betaTotal, v => fr(v, 2))}
      ${rangeePct('Part Core', base.core, now.core, 1)}
      ${rangeePct('Poids de la plus grosse ligne', base.max, now.max, 1)}
      ${rangeePct('Top 3', base.top3, now.top3, 1)}
      ${rangeePct('Cash', base.cash, now.cash, 1)}
      ${rangeePct('Rendement dividende', base.rdt, now.rdt, 2)}
      ${rangeeIndicateur('Revenu dividendes annuel', revenu(base.rdt), revenu(now.rdt), v => formatEuro(v, 0))}
    </tbody></table>
    <p class="mc-note" style="margin-top:10px;">Modèle : volatilités par ligne et matrice de corrélation du rapport, VaR paramétrique (loi normale).
    ${isNum(m.volReport) ? `Volatilité mesurée dans le rapport : ${fmtPct(m.volReport, 2)} (modèle actuel : ${fmtPct(base.vol, 2)}).` : ''}
    ${isNum(m.varReport) ? `VaR historique de la page Risque : ${fmtPct(m.varReport, 2)}, lue dans les rendements passés ; la VaR paramétrique la déduit de la volatilité, d’où l’écart.` : ''}
    ${isNum(couv) && couv < 99.5 ? ` Le modèle couvre ${fmtPct(couv, 0)} des lignes investies.` : ''}
    ${m.lines.some(l => l.yield === null) ? ' Les lignes dont le dividende est indisponible ne sont pas comptées dans le revenu.' : ''}
    Aucun rendement futur n'est supposé : seuls le risque et la répartition changent.</p>`;
}

(function setupSimulator() {
  const table = document.getElementById('sim-table');
  if (!table) return;
  table.addEventListener('input', (e) => {
    const t = e.target;
    if (!t.matches || !t.matches('input[data-i]') || !appState.sim) return;
    const i = Number(t.dataset.i);
    let v = parseFloat(String(t.value).replace(',', '.'));
    if (!isFinite(v) || v < 0) v = 0;
    if (v > 100) v = 100;
    appState.sim.w[i] = v;
    table.querySelectorAll(`input[data-i="${i}"]`).forEach(o => {
      if (o !== t) { if (o.type === 'range' && v > Number(o.max)) o.max = Math.ceil(v); o.value = v; }
    });
    updateSimOutputs();
  });
  // Saisie hors limites (150, vide) : le champ reprend la valeur retenue par le calcul quand on le quitte
  table.addEventListener('change', (e) => {
    if (e.target.matches('.sim-num') && appState.sim) e.target.value = appState.sim.w[Number(e.target.dataset.i)];
  });
  const reset = document.getElementById('sim-reset');
  if (reset) reset.addEventListener('click', () => renderSimulator());
})();
