// --- PAGE RISQUE : indicateurs, nuage risque / performance, surchauffe MM50, corrélations ---
function hydrateRisque() {
  renderIndicateursRisque();
  renderScenarios();
  renderRejeu();
  renderCorrelations();
}

function renderIndicateursRisque() {
  const profil = (appState.derived && appState.derived.profil_risque) || {};
  const positions = (appState.data && appState.data.positions) || [];

  // KPI Cards
  const d = appState.derived || {}, mg = (appState.data && appState.data.metriques_globales) || {};
  const varPct = isNum(d.var_actuelle) ? d.var_actuelle : (isNum(mg.var_95_portefeuille) ? mg.var_95_portefeuille : null);
  ecrireChiffre('risk-var-val', fmtPct(varPct, 2));
  document.getElementById('risk-var-loss').textContent = varPct !== null && isNum(mg.valeur_totale) ? formatEuro(-mg.valeur_totale * varPct / 100, 0) : '—';
  // Au rapport du mercredi précédent, comme l'accueil
  document.getElementById('risk-var-sub').textContent = isNum(d.var_precedente) ? `sur 1 jour · ${fmtPct(d.var_precedente, 2)} le ${fmtJour(d.comparaison.precedent.moment)}` : 'sur 1 jour, dépassée 1 jour sur 20';

  const vol = isNum(profil.volatilite) ? profil.volatilite : null;
  ecrireChiffre('risk-vol-val', fmtPct(vol, 1));
  const volModeree = seuil('volatilite_portefeuille_moderee_pct'), volElevee = seuil('volatilite_portefeuille_elevee_pct');
  const volBadge = document.getElementById('risk-vol-badge');
  volBadge.textContent = vol === null ? '—' : (vol > volElevee ? 'Élevée' : (vol > volModeree ? 'Modérée' : 'Maîtrisée'));
  volBadge.className = `kpi-badge ${vol > volElevee ? 'pill-fort' : (vol > volModeree ? 'pill-amber' : 'pill-neutral')}`;

  const beta = isNum(profil.beta) ? profil.beta : null;
  ecrireChiffre('risk-beta-val', fmtNum(beta, 2));
  const betaBadge = document.getElementById('risk-beta-badge');
  const agressif = beta !== null && Math.abs(beta) > seuil('beta_agressif');
  betaBadge.textContent = beta === null ? '—' : (agressif ? 'Agressif' : 'Défensif');
  betaBadge.className = `kpi-badge ${agressif ? 'pill-fort' : 'pill-neutral'}`;
  const couv = profil.beta_couverture_pct;
  document.getElementById('risk-beta-sub').textContent = `Bêta total : ${fmtNum(profil.beta_total, 2)} (liquidités à 0)`
    + (isNum(couv) && couv < 99.95 ? ` · calculé sur ${fmtPct(couv, 0)} des lignes investies` : '');

  const corr = isNum(profil.correlation) ? profil.correlation : null;
  ecrireChiffre('risk-corr-val', fmtNum(corr, 2));

  ecrireChiffre('risk-sharpe-val', fmtNum(profil.sharpe, 2));

  const t3 = appState.derived && appState.derived.concentration_top3;
  const t5 = appState.derived && appState.derived.concentration_top5;
  ecrireChiffre('risk-conc-val', (isNum(t3) && isNum(t5)) ? `${fmtPct(t3, 1)} / ${fmtPct(t5, 1)}` : '—');

  // 1. Nuage Volatilité vs Rendement (Scatter Chart)
  const validPoints = positions.filter(p => p.ticker !== 'CASH' && isNum(p.volatilite_pct) && p.volatilite_pct > 0 && isNum(p.performance_pct));
  const scatterData = validPoints.map(p => ({
    x: p.volatilite_pct,
    y: p.performance_pct,
    ticker: p.ticker,
    court: String(p.ticker).replace(/\.[A-Za-z]{1,4}$/, '').replace(/-(EUR|USD)$/, ''),
    nom: p.nom,
    valeur: p.valeur
  }));

  const scatCanvas = document.getElementById('riskScatterChart');
  if (scatCanvas) {
    if (scatterChart) scatterChart.destroy();
    decrireGraphique('riskScatterChart', `Volatilité et performance par ligne : ${scatterData.map(p => `${p.ticker} ${fmtPct(p.x)}, ${fmtPctSigne(p.y)}`).join(' ; ') || 'aucune donnée'}`);
    scatterChart = new Chart(scatCanvas.getContext('2d'), {
      type: 'scatter',
      data: {
        datasets: [{
          label: 'Positions',
          data: scatterData,
          backgroundColor: scatterData.map(p => p.y >= 0 ? cva('--c-pos', 0.75) : cva('--c-neg', 0.75)),
          borderColor: cv('--glass-card'),
          borderWidth: 1.5,
          pointRadius: scatterData.map(p => Math.max(5, Math.min(16, (p.valeur || 100) / 120))),
          pointHoverRadius: 9
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const raw = ctx.raw;
                return ` ${raw.ticker} (${raw.nom}) — volatilité : ${fmtPct(raw.x, 1)}, performance : ${fmtPctSigne(raw.y)}, valeur : ${formatEuro(raw.valeur)}`;
              }
            }
          }
        },
        layout: { padding: { right: 24, top: 10 } },
        scales: {
          x: {
            // Échelle logarithmique : une crypto à 80 % de volatilité n'écrase plus les autres lignes à gauche
            type: 'logarithmic',
            min: scatterData.length ? Math.max(1, Math.floor(Math.min(...scatterData.map(p => p.x)) * 0.8)) : 1,
            max: scatterData.length ? Math.ceil(Math.max(...scatterData.map(p => p.x)) * 1.15) : 50,
            afterBuildTicks: axe => { axe.ticks = [5, 10, 15, 20, 30, 40, 60, 80, 100, 150].filter(v => v >= axe.min && v <= axe.max).map(v => ({ value: v })); },
            title: { display: true, text: 'Volatilité annualisée (%, échelle logarithmique)', color: cv('--c-axe'), font: { size: 11, weight: 500 } },
            grid: { color: cv('--c-grid') },
            ticks: { color: cv('--c-axe'), callback: v => fmtPct(v, 0) }
          },
          y: {
            title: { display: true, text: 'Performance depuis l’achat (%)', color: cv('--c-axe'), font: { size: 11, weight: 500 } },
            grid: { color: ctx => ctx.tick.value === 0 ? cv('--c-axe') : (cv('--c-grid')) },
            ticks: { color: cv('--c-axe'), callback: v => fmtPct(v, 0) }
          }
        }
      },
      plugins: [{  // ticker écrit à côté de chaque bulle : plus besoin de survoler pour savoir qui est qui
        id: 'etiquettesBulles',
        afterDatasetsDraw(chart) {
          const { ctx } = chart; ctx.save();
          ctx.font = `500 10.5px ${Chart.defaults.font.family}`;
          ctx.fillStyle = cv('--text-main'); ctx.textBaseline = 'middle';
          // Les plus grosses lignes d'abord ; une étiquette qui en chevaucherait une autre est essayée de l'autre
          // côté, puis abandonnée (le survol donne toujours le détail)
          const poses = [];
          const chevauche = b => poses.some(p => b.x1 < p.x2 && b.x2 > p.x1 && b.y1 < p.y2 && b.y2 > p.y1);
          chart.getDatasetMeta(0).data.map((pt, i) => ({ pt, i })).sort((a, b) => (scatterData[b.i].valeur || 0) - (scatterData[a.i].valeur || 0))
            .forEach(({ pt, i }) => {
              const r = pt.options.radius || 6, txt = scatterData[i].court, w = ctx.measureText(txt).width;
              const cotes = pt.x + r + 4 + w < chart.chartArea.right ? ['d', 'g'] : ['g', 'd'];
              for (const c of cotes) {
                const x1 = c === 'd' ? pt.x + r + 4 : pt.x - r - 4 - w, b = { x1, x2: x1 + w, y1: pt.y - 6, y2: pt.y + 6 };
                if (chevauche(b)) continue;
                poses.push(b); ctx.textAlign = 'left'; ctx.fillText(txt, x1, pt.y); break;
              }
            });
          ctx.restore();
        }
      }]
    });
  }

  // 2. Liste Surchauffe MM50
  const surLignes = (appState.derived && appState.derived.surchauffe) || [];  // toutes les lignes, triées par Python
  const surListEl = document.getElementById('surchauffe-list');
  const seuilSur = seuil('surchauffe_pct');
  document.getElementById('surchauffe-seuil').textContent = `Écart du cours à sa moyenne mobile 50 jours · alerte au-delà de +${fmtPct(seuilSur, 0)}`;
  if (surListEl) {
    surListEl.innerHTML = surLignes.map(p => {
      const s = p.surchauffe;
      const sStr = fmtPctSigne(s);
      // Sous la MM50 : neutre (pas de surchauffe) ; 0 → seuil : vigilance ; au-delà du seuil : alerte
      const sClass = !isNum(s) ? 'pill-neutral' : (s > seuilSur ? 'pill-fort' : (s >= 0 ? 'pill-amber' : 'pill-neutral'));
      return `
        <div class="list-item-row">
          <div>
            <span style="font-weight:500;">${escapeHtml(p.ticker)}</span>
            <span style="color:var(--text-muted); font-size:0.75rem; margin-left:6px;">(${escapeHtml(p.nom)})</span>
          </div>
          <span class="pill-badge ${sClass}"${isNum(s) && s > seuilSur ? ' style="font-weight:600;"' : ''}>${sStr}</span>
        </div>
      `;
    }).join('') || '<p class="mc-note">Aucune ligne suivie : aucun écart à la moyenne mobile dans ce rapport.</p>';
  }
}

// --- Corrélations ---
appState.corrMode = 'fortes';

// Ordre d'affichage : regroupement hiérarchique (lien moyen, distance = 1 − corrélation).
// Les lignes qui bougent ensemble se retrouvent côte à côte et forment des blocs lisibles.
function ordreRegroupe(M) {
  const n = M.length;
  const d = (i, j) => (isNum(M[i][j]) ? 1 - M[i][j] : 1);
  let groupes = Array.from({ length: n }, (_, i) => [i]);
  while (groupes.length > 1) {
    let best = [0, 1], bestD = Infinity;
    for (let a = 0; a < groupes.length; a++) {
      for (let b = a + 1; b < groupes.length; b++) {
        let s = 0;
        groupes[a].forEach(i => groupes[b].forEach(j => { s += d(i, j); }));
        const moy = s / (groupes[a].length * groupes[b].length);
        if (moy < bestD) { bestD = moy; best = [a, b]; }
      }
    }
    const [a, b] = best;
    groupes[a] = groupes[a].concat(groupes[b]);
    groupes.splice(b, 1);
  }
  return groupes[0];
}

const couleurCorr = val => caseColoree('--glass-card', val >= 0 ? '--c-corr-pos' : '--c-corr-neg', 0.08 + Math.min(Math.abs(val), 1) * 0.82);

function renderCorrelations() {
  const corr = (appState.data && appState.data.matrice_correlation) || {};
  const tickersBruts = corr.tickers || [];
  const M = corr.valeurs || [];
  const tableEl = document.getElementById('heatmap-table');
  const noms = {};
  ((appState.data && appState.data.positions) || []).forEach(p => { noms[p.ticker] = p.nom; });

  if (tableEl && tickersBruts.length > 1 && M.length === tickersBruts.length) {
    const ordre = ordreRegroupe(M);
    const court = shortenTickers(tickersBruts).map(t => t.replace(/-(EUR|USD)$/, ''));
    const sh = ordre.map(k => court[k]), full = ordre.map(k => tickersBruts[k]);
    const val = (i, j) => M[ordre[i]][ordre[j]];
    const n = sh.length, visible = appState.corrMode === 'fortes' ? 0.5 : -Infinity;
    const sub = document.getElementById('heatmap-subtitle');
    if (sub) sub.textContent = `${n} lignes, regroupées par ressemblance : les blocs foncés sont des actifs qui bougent ensemble. Survolez une case pour le détail.`;

    // Demi-matrice (triangle inférieur), noms de colonnes inclinés pour gagner de la place
    let html = '<thead><tr><th></th>' + sh.slice(0, n - 1).map((t, j) => `<th class="heatmap-th" data-col="${j}"><span>${escapeHtml(t)}</span></th>`).join('') + '</tr></thead><tbody>';
    for (let i = 1; i < n; i++) {
      html += `<tr><th class="heatmap-th" data-row="${i}" style="text-align:right;">${escapeHtml(sh[i])}</th>`;
      for (let j = 0; j < i; j++) {
        const v = val(i, j);
        const titre = `${noms[full[i]] || sh[i]} / ${noms[full[j]] || sh[j]}`;
        if (!isNum(v)) { html += `<td class="heatmap-cell vide" data-i="${i}" data-j="${j}" title="${escapeHtml(titre)} : indisponible"></td>`; continue; }
        const c = couleurCorr(v), txt = fr(v, 2);
        html += `<td class="heatmap-cell" data-i="${i}" data-j="${j}" style="background:${c.fond}; color:${c.texte};" title="${escapeHtml(titre)} : ${txt}">${Math.abs(v) >= visible ? txt : ''}</td>`;
      }
      html += '</tr>';
    }
    tableEl.innerHTML = html + '</tbody>';
    if (!tableEl.dataset.hover) {
      tableEl.dataset.hover = '1';
      const clear = () => tableEl.querySelectorAll('.hl').forEach(e => e.classList.remove('hl'));
      tableEl.addEventListener('mouseover', (e) => {
        const td = e.target.closest('td[data-i]');
        clear();
        if (!td) return;
        const r = tableEl.querySelector(`th[data-row="${td.dataset.i}"]`), c = tableEl.querySelector(`th[data-col="${td.dataset.j}"]`);
        if (r) r.classList.add('hl');
        if (c) c.classList.add('hl');
      });
      tableEl.addEventListener('mouseleave', clear);
    }

    // Lecture rapide : 5 paires les plus corrélées, 5 lignes les moins corrélées au reste
    const paires = [];
    for (let i = 0; i < tickersBruts.length; i++) for (let j = 0; j < i; j++) if (isNum(M[i][j])) paires.push([court[i], court[j], M[i][j]]);
    paires.sort((a, b) => b[2] - a[2]);
    const redondance = seuil('correlation_forte');
    document.getElementById('corr-seuil').textContent = `Au-delà de ${fmtNum(redondance, 2)}, deux lignes font presque doublon.`;
    const ligne = (libelle, v, titre) => {
      return `<div class="corr-ligne" title="${escapeHtml(titre)}"><span>${libelle}</span>
        <div class="corr-barre"><span style="width:${Math.min(100, Math.abs(v) * 100)}%; background:${cva(v >= 0 ? '--c-corr-pos' : '--c-corr-neg', 0.35 + Math.abs(v) * 0.6)};"></span></div>
        <span class="corr-val" style="color:${v > redondance ? cv('--c-corr-pos') : 'inherit'}">${fr(v, 2)}</span></div>`;
    };
    const elP = document.getElementById('corr-paires');
    if (elP) elP.innerHTML = paires.slice(0, 5).map(([a, b, v]) => ligne(`<b>${escapeHtml(a)}</b> · <b>${escapeHtml(b)}</b>`, v, `${a} et ${b}`)).join('');
    const moyennes = tickersBruts.map((t, i) => {
      const vs = M[i].filter((v, j) => j !== i && isNum(v));
      return [court[i], vs.length ? vs.reduce((s, v) => s + v, 0) / vs.length : null, noms[t] || t];
    }).filter(x => x[1] !== null).sort((a, b) => a[1] - b[1]);
    const elD = document.getElementById('corr-diversifiants');
    if (elD) elD.innerHTML = moyennes.slice(0, 5).map(([t, v, nom]) => ligne(`<b>${escapeHtml(t)}</b> <span class="corr-aide">${escapeHtml(nom)}</span>`, v, nom)).join('');
  } else {  // ne pas laisser les corrélations du rapport précédent
    ['heatmap-table', 'corr-paires', 'corr-diversifiants'].forEach(id => { const el = document.getElementById(id); if (el) el.innerHTML = ''; });
    const sub = document.getElementById('heatmap-subtitle');
    if (sub) sub.textContent = 'Corrélations indisponibles : il faut au moins deux lignes cotées dans le rapport.';
  }
}

(function setupCorrMode() {
  const sel = document.getElementById('corr-mode');
  if (!sel) return;
  sel.addEventListener('click', (e) => {
    const b = e.target.closest('[data-cm]');
    if (!b) return;
    appState.corrMode = b.dataset.cm;
    choisirBouton('#corr-mode [data-cm]', 'cm', appState.corrMode);
    renderCorrelations();
  });
})();
