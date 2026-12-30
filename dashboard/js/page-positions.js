// --- PAGE POSITIONS : tableau, répartition, treemap, édition de positions.csv, actualités ---
function hydratePositions() {
  renderPositionsTable();
  renderRepartition();
  renderTreemap();
}

// --- Tableau des positions du rapport (triable) : une ligne par ticker, lots réunis par Python (lignes.py) ---
sortState.alloc = { key: null, dir: 1 };
let partsRisque = new Map();  // ticker → part du risque en %, calculée par simCompute (page-simulateur.js)
const ALLOC_SORT = {
  ticker: p => p.ticker, nom: p => p.nom, valeur: p => p.valeur, poids: p => p.poids_pct, plus_value: p => p.plus_value,
  performance: p => p.performance_pct, risque: p => partsRisque.get(p.ticker), prix_achat: p => p.prix_achat, prix: p => p.prix_actuel,
  quantite: p => p.quantite, type: p => p.type, secteur: p => p.secteur, zone: p => p.zone_geo
};
const ALLOC_COLS = ['ticker', 'nom', 'valeur', 'poids', 'plus_value', 'performance', 'risque', 'prix_achat', 'prix', 'quantite', 'type', 'secteur', 'zone'];
const lignesDuRapport = () => (appState.derived || {}).lignes || [];

function renderPositionsTable() {
  const lignes = lignesDuRapport(), nb = lignes.filter(p => !p.liquidites).length;
  const risque = partsDuRisque(), couv = risque.couverture;
  partsRisque = risque.parts;
  document.getElementById('alloc-nb-positions').textContent = `${nb} ligne${nb > 1 ? 's' : ''}${lignes.length > nb ? ' et liquidités' : ''}`;
  document.getElementById('alloc-aide-risque').textContent = 'Part du risque : ce que chaque ligne apporte à la volatilité du portefeuille, comme dans le simulateur.'
    + (isNum(couv) && couv < 99.5 ? ` Calculée sur ${fmtPct(couv, 0)} de l’investi : « — » si l’historique d’une ligne est trop court.` : '');
  const rows = sortRows(lignes, sortState.alloc, ALLOC_SORT, (a, b) => (b.valeur || 0) - (a.valeur || 0));
  document.getElementById('allocation-positions-tbody').innerHTML = rows.map(p => {
    const sansPrix = p.lots_sans_prix && p.lots > 1 ? ` title="Hors ${p.lots_sans_prix} lot${p.lots_sans_prix > 1 ? 's' : ''} sans prix d’achat"` : '';
    return `
      <tr data-fiche="${escapeHtml(p.ticker)}">
        <td class="cell-mono"><button type="button" class="lien-fiche" aria-label="Ouvrir la fiche de ${escapeHtml(p.nom)} (${escapeHtml(p.ticker)})">${escapeHtml(p.ticker)}</button></td>
        <td class="cell-nom">${escapeHtml(p.nom)}${p.lots > 1 ? ` <span class="pill-badge pill-neutral">${p.lots} ${p.liquidites ? 'comptes' : 'lots'}</span>` : ''}</td>
        <td class="cell-mono">${formatEuro(p.valeur, 0)}</td>
        <td class="cell-mono">
          <div class="cell-poids">
            <div class="progress-track"><div class="progress-fill" style="width:${isNum(p.poids_pct) ? Math.min(100, p.poids_pct) : 0}%; background:var(--c-main);"></div></div>
            <span>${fmtPct(p.poids_pct, 1)}</span>
          </div>
        </td>
        <td class="cell-mono"${sansPrix}>${fmtGain(p.plus_value, v => formatEuro(v, 0))}</td>
        <td class="cell-mono"${sansPrix}>${fmtGain(p.performance_pct, v => fmtPct(v, 1))}</td>
        <td class="cell-mono">${fmtPct(partsRisque.get(p.ticker), 1)}</td>
        <td class="cell-mono">${formatPrix(p.prix_achat)}</td>
        <td class="cell-mono">${p.liquidites ? '—' : formatPrix(p.prix_actuel)}</td>
        <td class="cell-mono">${fmtQuantite(p.quantite)}</td>
        <td><span class="pill-badge pill-neutral">${escapeHtml(libelleClasse(p.type))}</span></td>
        <td>${escapeHtml(libelleClasse(p.secteur))}</td>
        <td>${escapeHtml(libelleClasse(p.zone_geo))}</td>
      </tr>`;
  }).join('') || '<tr><td colspan="13">Aucune position dans ce rapport.</td></tr>';
}

setupSortableTable('allocation-positions-table', 'alloc', ALLOC_COLS, renderPositionsTable);

// Clic n'importe où sur la ligne ; au clavier, par le bouton du ticker
document.getElementById('allocation-positions-tbody').addEventListener('click', (e) => {
  const tr = e.target.closest('[data-fiche]');
  if (tr) ouvrirFiche(tr.dataset.fiche);
});

// --- Répartition : part Core, classes d'actifs, zones, secteurs ---
function renderRepartition() {
  renderClassesActifs();
  const expSecteur = (appState.data && appState.data.exposition_secteur) || {};
  const expZone = (appState.data && appState.data.exposition_zone) || {};
  const coreInfo = (appState.derived && appState.derived.core_info) || {};

  // Jauge Core, facultative : sans ligne Core définie, ni part ni cible à montrer
  const coreListe = (appState.derived && appState.derived.core_tickers) || [];
  ['corps', 'cible', 'badge'].forEach(nom => { document.getElementById(`alloc-core-${nom}`).hidden = !coreListe.length; });
  document.getElementById('alloc-core-liste').textContent = coreListe.length ? 'Core = ' + coreListe.map(t => t.replace(/\.[A-Za-z]{1,4}$/, '')).join(', ')
    : 'Facultatif : aucune ligne Core définie (core_tickers dans config_dashboard.json).';
  const pctCore = isNum(coreInfo.pct_core) ? coreInfo.pct_core : null;
  ecrireChiffre('alloc-core-pct', fmtPct(pctCore));
  document.getElementById('core-actual-fill-bar').style.width = `${pctCore === null ? 0 : Math.min(100, Math.max(0, pctCore))}%`;

  const badge = document.getElementById('alloc-core-badge');
  if (pctCore === null) {
    badge.textContent = 'Donnée indisponible';
    badge.className = 'pill-badge pill-amber';
  } else if (!coreInfo.ecart_points) {
    badge.textContent = 'Dans la cible';
    badge.className = 'pill-badge pill-blue';
  } else if (coreInfo.ecart_points < 0) {
    badge.textContent = `Sous-alloué (${fmtPoints(coreInfo.ecart_points)})`;
    badge.className = 'pill-badge pill-amber';
  } else {
    badge.textContent = `Sur-alloué (${fmtPoints(coreInfo.ecart_points)})`;
    badge.className = 'pill-badge pill-amber';
  }

  // Zone cible et liste Core issues de la configuration (elles étaient écrites en dur : 45–55 %)
  const cMin = coreInfo.cible_min, cMax = coreInfo.cible_max;
  const corridor = document.getElementById('core-target-corridor');
  if (corridor && isNum(cMin) && isNum(cMax)) {
    corridor.style.left = `${cMin}%`;
    corridor.style.width = `${cMax - cMin}%`;
    corridor.title = `Zone cible : ${fr(cMin, 0)} à ${fmtPct(cMax, 0)} de la valeur totale`;
    document.getElementById('alloc-core-cible').textContent = `Cible : ${fr(cMin, 0)} – ${fmtPct(cMax, 0)}`;
  }

  const absents = coreInfo.non_detenus || [], alerteCore = document.getElementById('alloc-core-absents');
  alerteCore.style.display = absents.length ? '' : 'none';
  alerteCore.textContent = `⚠️ Core non détenu : ${absents.join(', ')}. ${absents.length > 1 ? 'Ces lignes comptent' : 'Cette ligne compte'} pour 0 dans la part Core.`;

  // Secteurs
  const secEntries = Object.entries(expSecteur).sort((a, b) => b[1] - a[1]);
  const secLabels = secEntries.map(e => libelleClasse(e[0]));
  const secVals = secEntries.map(e => e[1]);
  const secTotal = secVals.reduce((a, b) => a + b, 0) || 1;
  const parts = (noms, valeurs, total) => noms.map((n, i) => `${n} ${fmtPct(valeurs[i] / total * 100)}`).join(', ') || 'aucune donnée';
  decrireGraphique('sectorDonutChart', `Exposition par secteur : ${parts(secLabels, secVals, secTotal)}`);

  // Barres horizontales triées : 13 secteurs se comparent mal dans un anneau
  const secCanvas = document.getElementById('sectorDonutChart');
  if (secCanvas) {
    if (sectorChart) sectorChart.destroy();
    secCanvas.parentElement.style.height = `${Math.max(220, secLabels.length * 26 + 24)}px`;
    const txt = cv('--text-main');
    sectorChart = new Chart(secCanvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels: secLabels,
        datasets: [{
          data: secVals.map(v => v / secTotal * 100),
          backgroundColor: secLabels.map((l, i) => i === 0 ? cv('--c-main') : cva('--c-main', 0.45)),
          borderRadius: 6, borderSkipped: false, barPercentage: 0.72, categoryPercentage: 0.9
        }]
      },
      options: {
        indexAxis: 'y', responsive: true, maintainAspectRatio: false,
        layout: { padding: { right: 44 } },
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: c => ` ${fmtPct(c.parsed.x, 1)} · ${formatEuro(secVals[c.dataIndex], 0)}` } }
        },
        scales: {
          x: { display: false, beginAtZero: true },
          y: { grid: { display: false }, border: { display: false }, ticks: { color: txt, font: { size: 11.5 } } }
        }
      },
      plugins: [{  // valeur en % au bout de chaque barre
        id: 'valeursBarres',
        afterDatasetsDraw(chart) {
          const { ctx } = chart; ctx.save();
          ctx.font = `500 11px ${Chart.defaults.font.family}`; ctx.fillStyle = txt; ctx.textBaseline = 'middle';
          chart.getDatasetMeta(0).data.forEach((bar, i) => ctx.fillText(fmtPct(chart.data.datasets[0].data[i], 1), bar.x + 6, bar.y));
          ctx.restore();
        }
      }]
    });
  }

  // Zones géographiques
  const geoEntries = Object.entries(expZone).sort((a, b) => b[1] - a[1]);
  const geoLabels = geoEntries.map(e => libelleClasse(e[0]));
  const geoVals = geoEntries.map(e => e[1]);
  const geoTotal = geoVals.reduce((a, b) => a + b, 0) || 1;
  decrireGraphique('geoDonutChart', `Exposition géographique : ${parts(geoLabels, geoVals, geoTotal)}`);

  const geoCanvas = document.getElementById('geoDonutChart');
  if (geoCanvas) {
    if (geoChart) geoChart.destroy();
    geoChart = new Chart(geoCanvas.getContext('2d'), {
      type: 'doughnut',
      data: {
        labels: geoLabels,
        datasets: [{
          data: geoVals,
          backgroundColor: PALETTE.slice(0, geoLabels.length),
          borderWidth: 0,
          hoverOffset: 5
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: '74%',
        plugins: {
          legend: {
            position: 'right',
            labels: {
              boxWidth: 7,
              boxHeight: 7,
              usePointStyle: true,
              padding: 14,
              font: { size: 12 },
              color: () => cv('--text-main'),
              generateLabels: (chart) => {
                const data = chart.data;
                return data.labels.map((l, i) => {
                  const v = data.datasets[0].data[i];
                  return {
                    text: `${l} (${fmtPct(v / geoTotal * 100)})`,
                    fillStyle: data.datasets[0].backgroundColor[i],
                    strokeStyle: data.datasets[0].backgroundColor[i],
                    fontColor: cv('--text-main'),
                    pointStyle: 'circle',
                    lineWidth: 0,
                    index: i
                  };
                });
              }
            }
          }
        }
      }
    });
  }
}

function renderClassesActifs() {
  const positions = (appState.data && appState.data.positions) || [];
  const totalVal = positions.reduce((acc, p) => acc + (p.valeur || 0), 0) || 1;
  const estLiquidites = p => p.ticker === 'CASH' || /cash|liquid/i.test(p.type || '');
  const cashVal = positions.filter(estLiquidites).reduce((acc, p) => acc + (p.valeur || 0), 0);
  const investedPct = positions.some(p => p.valeur > 0) ? ((totalVal - cashVal) / totalVal) * 100 : null;

  document.getElementById('donut-invested-pct').textContent = fmtPct(investedPct);

  // Regroupement par CLASSE D'ACTIFS (4-5 parts lisibles) ; le détail par secteur a son propre graphique
  const CLASSES = { action: 'Actions', etf: 'ETF', crypto: 'Crypto', obligation: 'Obligations' };
  const classeDe = p => estLiquidites(p) ? 'Liquidités'
    : (CLASSES[String(p.type || '').toLowerCase()] || 'Autres');
  const classMap = {};
  positions.forEach(p => { const c = classeDe(p); classMap[c] = (classMap[c] || 0) + (p.valeur || 0); });
  const classes = Object.entries(classMap).filter(e => e[1] > 0).sort((a, b) => b[1] - a[1]);

  const labels = classes.map(x => x[0]);
  const vals = classes.map(x => x[1]);
  const pcts = vals.map(v => (v / totalVal) * 100);
  decrireGraphique('allocationDonut', `Répartition par classe d’actifs : ${labels.map((l, i) => `${l} ${fmtPct(pcts[i])}`).join(', ') || 'aucune donnée'}`);

  // Donut Chart
  const canvas = document.getElementById('allocationDonut');
  if (canvas) {
    const ctx = canvas.getContext('2d');
    if (allocChart) allocChart.destroy();

    allocChart = new Chart(ctx, {
      type: 'doughnut',
      data: {
        labels: labels,
        datasets: [{
          data: vals,
          backgroundColor: PALETTE.slice(0, labels.length),
          borderWidth: 0,
          hoverOffset: 4
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: '74%',
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => ` ${ctx.label} : ${formatEuro(ctx.parsed)} (${fmtPct(ctx.parsed / totalVal * 100)})`
            }
          }
        }
      }
    });
  }

  // Breakdown bars
  const listEl = document.getElementById('overview-breakdown-list');
  if (listEl) {
    listEl.innerHTML = classes.map((item, idx) => {
      const color = PALETTE[idx % PALETTE.length];
      return `
        <div class="breakdown-row">
          <span class="breakdown-label"><span class="dot" style="background:${color};"></span> ${escapeHtml(item[0])}</span>
          <div class="progress-track"><div class="progress-fill" style="width: ${pcts[idx]}%; background:${color};"></div></div>
          <span class="breakdown-val">${fmtPct(pcts[idx], 1)}</span>
        </div>
      `;
    }).join('');
  }
}

// --- Treemap : rectangles calculés par Python selon la taille réelle du conteneur ; surface = poids, couleur = performance ---
let treemapSeq = 0;
let treemapTimer = null;
const PERF_PLEINE_COULEUR = 30;  // en % : échelle fixe, pour qu'une même couleur garde le même sens d'un rapport à l'autre

function drawTreemap(items) {
  const container = document.getElementById('treemap-container');
  const L = container.clientWidth, H = container.clientHeight;
  container.setAttribute('aria-label', `Poids et performance depuis l’achat : ${items.map(i => `${i.ticker} ${fmtPct(i.pct)}, ${fmtPctSigne(i.performance_pct)}`).join(' ; ') || 'aucune ligne'}`);
  container.innerHTML = items.map(item => {
    const r = item.rect, perf = item.performance_pct, l = r.dx / 100 * L, h = r.dy / 100 * H;
    const c = isNum(perf)
      ? caseColoree('--c-perf-nulle', perf < 0 ? '--c-neg' : '--c-pos', Math.min(1, Math.abs(perf) / PERF_PLEINE_COULEUR))
      : { fond: 'var(--glass-pill)', texte: 'var(--text-main)' };
    const poids = fmtPct(item.pct, 1);
    const perfTexte = fmtPctSigne(perf);
    // Une petite case ne garde que le ticker ; la performance et le poids restent dans l'infobulle et dans le tableau
    return `
      <div class="treemap-tile${isNum(perf) ? '' : ' inconnue'}" style="left:${r.x}%; top:${r.y}%; width:${r.dx}%; height:${r.dy}%; background:${c.fond}; color:${c.texte};" title="${escapeHtml(item.full_ticker)} (${escapeHtml(item.nom)}) : ${perfTexte} depuis l’achat · ${poids} du portefeuille · ${formatEuro(item.valeur)}">
        <span class="treemap-tile-ticker">${escapeHtml(item.ticker)}</span>
        ${l >= 62 && h >= 40 ? `<span class="treemap-tile-perf">${perfTexte}</span>` : ''}
        ${l >= 62 && h >= 62 ? `<span class="treemap-tile-poids">${poids}</span>` : ''}
      </div>`;
  }).join('');
}

async function renderTreemap() {
  const container = document.getElementById('treemap-container');
  if (!container) return;
  const seq = ++treemapSeq;
  let items = (appState.derived && appState.derived.treemap) || [];
  const w = container.clientWidth, h = container.clientHeight;
  if (w > 50 && h > 50 && window.pywebview && window.pywebview.api && window.pywebview.api.get_treemap) {
    try {
      const res = await window.pywebview.api.get_treemap(w, h);
      if (Array.isArray(res)) items = res;
    } catch (err) {
      console.error('[Treemap]', err);
    }
  }
  if (seq === treemapSeq) drawTreemap(items); // ignore les réponses périmées
}

(function observeTreemap() {
  const el = document.getElementById('treemap-container');
  if (el && 'ResizeObserver' in window) {
    new ResizeObserver(() => {
      clearTimeout(treemapTimer);
      treemapTimer = setTimeout(renderTreemap, 150);
    }).observe(el);
  }
})();

// --- Édition de positions.csv ---
sortState.editor = { key: null, dir: 1 };
const EDITOR_SORT = {
  ticker: r => r.ticker, nom: r => r.nom, type: r => r.type, quantite: r => toNum(r.quantite),
  prix_achat: r => toNum(r.prix_achat), secteur: r => r.secteur, zone: r => r.zone_geo, a_verifier: r => r.a_verifier
};
const EDITOR_COLS = ['ticker', 'nom', 'type', 'quantite', 'prix_achat', 'secteur', 'zone', 'a_verifier', null];

// Lignes du CSV dans l'ordre d'affichage, en conservant l'index d'origine (modifier / supprimer)
function editorSortedRows() {
  const items = (appState.positionsRows || []).map((row, idx) => ({ row, idx }));
  const acc = {};
  Object.keys(EDITOR_SORT).forEach(k => { acc[k] = it => EDITOR_SORT[k](it.row); });
  return sortRows(items, sortState.editor, acc, null);
}

// La valeur actuelle est toujours proposée, même vide ou inconnue : modifier un autre champ ne doit pas la changer
function remplirSelect(id, valeurs, valeurActuelle) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const liste = valeurs.includes(valeurActuelle) ? valeurs : [...valeurs, valeurActuelle];
  sel.innerHTML = liste.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v ? libelleClasse(v) : '(vide)')}</option>`).join('');
  sel.value = valeurActuelle;
}

function renderEditorTable() {
  const tbody = document.getElementById('editor-tbody');
  if (!tbody) return;
  if (appState.positionsErreur) {
    tbody.innerHTML = `<tr><td colspan="9">⚠️ ${escapeHtml(appState.positionsErreur)}</td></tr>`;
    return;
  }

  redessinerAvecFocus(tbody, editorSortedRows().map(({ row, idx }) => {
    const px = toNum(row.prix_achat);
    return `
    <tr>
      <td class="cell-mono" style="font-weight:500;">${escapeHtml(row.ticker)}</td>
      <td style="font-weight:400;">${escapeHtml(row.nom)}</td>
      <td><span class="pill-badge pill-neutral">${escapeHtml(libelleClasse(row.type))}</span></td>
      <td class="cell-mono">${toNum(row.quantite) !== null ? fmtQuantite(toNum(row.quantite)) : escapeHtml(row.quantite || '—')}</td>
      <td class="cell-mono">${px !== null ? formatPrix(px) : '—'}</td>
      <td>${escapeHtml(libelleClasse(row.secteur))}</td>
      <td>${escapeHtml(libelleClasse(row.zone_geo))}</td>
      <td><span class="pill-badge ${row.a_verifier === 'oui' ? 'pill-amber' : 'pill-neutral'}">${escapeHtml(row.a_verifier || 'non')}</span></td>
      <td style="text-align: right;">
        <button class="btn-table-action" onclick="openEditModal(${idx})" title="Modifier la ligne" aria-label="Modifier ${escapeHtml(row.ticker)}">Modifier</button>
        <button class="btn-table-action btn-table-danger" onclick="deletePositionRow(${idx})" title="Supprimer la ligne" aria-label="Supprimer ${escapeHtml(row.ticker)}">✕</button>
      </td>
    </tr>`;
  }).join('') || '<tr><td colspan="9">Aucune ligne dans positions.csv. Ajoutez-en une avec « Nouvelle position ».</td></tr>');
}

// Formulaire d'une ligne (<dialog>)
const positionEl = document.getElementById('position');
const formEl = document.getElementById('position-form');
const [TYPES, A_VERIFIER] = ['form-type', 'form-a-verifier'].map(id => [...document.getElementById(id).options].map(o => o.value));
let ligneEditee = null;  // copie de la ligne à l'ouverture du formulaire ; null pour un ajout
const boutonsFormulaire = ['form-enregistrer', 'form-annuler'].map(id => document.getElementById(id));

// `message` vide : efface l'erreur affichée dans le formulaire
function erreurFormulaire(message) {
  const el = document.getElementById('form-erreur');
  el.textContent = message || '';
  el.classList.toggle('visible', !!message);
}
// Quantité et prix d'achat : distingue deux lots d'un même titre
function descriptionLot(ligne) {
  const px = toNum(ligne.prix_achat);
  return `Quantité : ${String(ligne.quantite || '—').replace('.', ',')} · prix d'achat : ${px !== null ? formatPrix(px) : '—'}`;
}
const memeLigne = (a, b) => Object.keys({ ...a, ...b }).every(k => a[k] === b[k]);

function openAddModal() {
  const { secteurs_autorises: secteurs = [], zones_autorises: zones = [] } = appState.derived || {};
  document.getElementById('position-titre').textContent = 'Nouvelle position';
  ligneEditee = null;
  formEl.reset();
  remplirSelect('form-type', TYPES, TYPES[0]);
  remplirSelect('form-a-verifier', A_VERIFIER, A_VERIFIER[0]);
  remplirSelect('form-secteur', secteurs, secteurs[0]);
  remplirSelect('form-zone', zones, zones[0]);
  erreurFormulaire(null);
  positionEl.showModal();
}

function openEditModal(idx) {
  const r = appState.positionsRows[idx];
  if (!r) return;
  const { secteurs_autorises: secteurs = [], zones_autorises: zones = [] } = appState.derived || {};
  document.getElementById('position-titre').textContent = 'Modifier la position';
  ligneEditee = { ...r };
  document.getElementById('form-ticker').value = r.ticker || '';
  document.getElementById('form-nom').value = r.nom || '';
  remplirSelect('form-type', TYPES, r.type || '');
  document.getElementById('form-quantite').value = texteNombre(r.quantite);
  document.getElementById('form-prix-achat').value = texteNombre(r.prix_achat);
  remplirSelect('form-secteur', secteurs, r.secteur || '');
  remplirSelect('form-zone', zones, r.zone_geo || '');
  remplirSelect('form-a-verifier', A_VERIFIER, r.a_verifier || 'non');
  erreurFormulaire(null);
  positionEl.showModal();
}

document.getElementById('btn-open-add-dialog').addEventListener('click', openAddModal);
document.getElementById('form-annuler').addEventListener('click', () => positionEl.close());
positionEl.addEventListener('cancel', (e) => { if (boutonsFormulaire[0].disabled) e.preventDefault(); });  // Échap pendant l'enregistrement

document.getElementById('form-ticker').addEventListener('change', (e) => { e.target.value = e.target.value.trim().toUpperCase(); });

// La fenêtre ne se ferme qu'une fois la modification acceptée : un refus laisse la saisie en place, avec son explication
formEl.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (boutonsFormulaire[0].disabled) return;  // enregistrement déjà en cours
  erreurFormulaire(null);
  const champs = {
    ticker: document.getElementById('form-ticker').value.trim().toUpperCase(),  // « gtt.pa » serait une autre ligne que « GTT.PA »
    nom: document.getElementById('form-nom').value.trim(),
    type: document.getElementById('form-type').value,
    quantite: document.getElementById('form-quantite').value.trim(),
    prix_achat: document.getElementById('form-prix-achat').value.trim(),
    secteur: document.getElementById('form-secteur').value.trim(),
    zone_geo: document.getElementById('form-zone').value.trim(),
    a_verifier: document.getElementById('form-a-verifier').value
  };

  if (!champs.ticker || !champs.nom) {
    erreurFormulaire('Renseignez au moins le ticker et le nom.');
    return;
  }

  // Le tableau a pu être rechargé depuis l'ouverture : la ligne est retrouvée par son contenu, pas par son numéro
  const idx = ligneEditee ? appState.positionsRows.findIndex(r => memeLigne(r, ligneEditee)) : -1;
  if (ligneEditee && idx < 0) {
    erreurFormulaire(`Non enregistré : la ligne ${ligneEditee.ticker} a été modifiée ou supprimée dans positions.csv pendant l'édition. Notez votre saisie, puis annulez et rouvrez la ligne à jour.`);
    return;
  }

  // Ticker déjà présent (ajout, ou ticker changé) : second lot voulu, ou doublon par erreur ?
  const memeTicker = t => String(t || '').trim().toUpperCase() === champs.ticker;
  const lots = ligneEditee && memeTicker(ligneEditee.ticker) ? [] : appState.positionsRows.filter((r, i) => i !== idx && memeTicker(r.ticker));
  if (lots.length && !confirm(`${champs.ticker} est déjà dans le portefeuille :\n${lots.map(descriptionLot).join('\n')}\n\nEnregistrer cette ligne comme un lot supplémentaire ?`)) return;

  const backup = appState.positionsRows.map(r => Object.assign({}, r));
  const indice = ligneEditee ? idx : appState.positionsRows.length;
  if (ligneEditee) {
    appState.positionsRows[idx] = Object.assign({}, appState.positionsRows[idx], champs);
  } else {
    appState.positionsRows.push(champs);
  }

  boutonsFormulaire.forEach(b => { b.disabled = true; });
  try {
    if (await savePositionsToBackend(backup, indice, erreurFormulaire)) {
      positionEl.close();
      renderEditorTable();
    }
  } finally {
    boutonsFormulaire.forEach(b => { b.disabled = false; });
  }
});

async function deletePositionRow(idx) {
  const ligne = appState.positionsRows[idx];
  if (!ligne) return;
  if (confirm(`Supprimer cette ligne du portefeuille ?\n\n${ligne.ticker} · ${ligne.nom || 'sans nom'}\n${descriptionLot(ligne)}`)) {
    const backup = appState.positionsRows.map(r => Object.assign({}, r));
    appState.positionsRows.splice(idx, 1);
    renderEditorTable();
    await savePositionsToBackend(backup);
  }
}

let editorBadgeTimer = null;
// En cas d'échec, l'affichage revient à `backup` ; si le fichier a changé hors de l'app, il est relu à la place.
// Exception : si seules d'AUTRES lignes que `indice` sont invalides, la modification reste à l'écran (non enregistrée),
// sinon deux lignes invalides s'empêcheraient l'une l'autre d'être corrigées.
// `afficherErreur` : reçoit le message d'un refus à la place du badge temporaire (formulaire resté ouvert).
// Renvoie true si la modification est enregistrée ou gardée à l'écran, false si elle est refusée.
async function savePositionsToBackend(backup = null, indice = -1, afficherErreur = null) {
  const badge = document.getElementById('editor-status-badge');
  if (!(window.pywebview && window.pywebview.api && window.pywebview.api.save_positions_rows)) {
    return true;
  }
  let res = null;
  // Une seule modification à la fois : les boutons attendent la réponse
  const boutons = [...document.querySelectorAll('#editor-panel button')], rendreFocus = memoriserFocus(document.getElementById('editor-panel'));
  boutons.forEach(b => { b.disabled = true; });
  try {
    res = await window.pywebview.api.save_positions_rows(appState.positionsRows);
  } catch (err) {
    console.error(err);
    res = { success: false, error: String(err) };
  }
  boutons.forEach(b => { b.disabled = false; });
  const ok = !!(res && res.success), conflit = !!(res && res.conflit);
  const erreur = (res && res.error) || 'erreur inconnue';
  const invalides = (res && res.lignes_invalides) || [];
  const gardee = !ok && !conflit && !!backup && invalides.length > 0 && !invalides.includes(indice);
  if (ok || conflit) appState.positionsEnAttente = false;
  else if (gardee) appState.positionsEnAttente = true;
  document.getElementById('btn-save-positions-file').hidden = !appState.positionsEnAttente;
  rendreFocus();

  if (ok || gardee || !afficherErreur) {
    badge.className = `pill-badge ${ok ? 'pill-blue' : 'pill-fort'}`;
    badge.textContent = ok ? '✓ Enregistré dans positions.csv'
      : (gardee ? `⚠️ Modification gardée à l'écran, pas encore enregistrée. À corriger aussi : ${erreur}` : `⚠️ Non enregistré : ${erreur}`);
    badge.hidden = false;
    clearTimeout(editorBadgeTimer);
    if (!appState.positionsEnAttente) editorBadgeTimer = setTimeout(() => { badge.hidden = true; }, ok ? 2500 : 8000);
  } else if (conflit) {
    badge.hidden = true;  // une modification en attente a pu être remplacée par le contenu du fichier
  }

  if (conflit) {
    await chargerLignesPositions();
    if (afficherErreur) afficherErreur(`Non enregistré : ${erreur} Le tableau affiche maintenant son contenu actuel. Votre saisie est conservée ici : vérifiez-la, puis enregistrez à nouveau.`);
    else alert(`${erreur}\n\nVotre modification n'a pas été enregistrée. Le tableau affiche maintenant le contenu actuel du fichier : refaites-la si besoin.`);
  } else if (!ok && !gardee) {
    if (backup) {
      appState.positionsRows = backup;
      renderEditorTable();
    }
    if (afficherErreur) afficherErreur(`Non enregistré : ${erreur}`);
  }
  if (ok) {
    await verifierRapportDepasse();
    await chargerJournal();  // le rapprochement dépend de positions.csv
  }
  return ok || gardee;
}

document.getElementById('btn-save-positions-file').addEventListener('click', () => savePositionsToBackend());

setupSortableTable('editor-table', 'editor', EDITOR_COLS, renderEditorTable);

// --- Actualités ---
function tempsRelatif(iso) {
  const t = Date.parse(iso);
  if (!isFinite(t)) return '';
  const min = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (min < 60) return `il y a ${Math.max(1, min)} min`;
  if (min < 1440) return `il y a ${Math.round(min / 60)} h`;
  return `il y a ${Math.round(min / 1440)} j`;
}

async function loadNews(force) {
  if (newsState.enCours) return;
  newsState.enCours = true;
  const refresh = document.getElementById('news-refresh'), anciens = newsState.items;
  refresh.disabled = true;
  document.getElementById('news-status').textContent = 'Chargement des titres…';
  renderFicheActualites();
  try {
    if (!(window.pywebview && window.pywebview.api && window.pywebview.api.get_news)) throw new Error('API indisponible');
    const r = await window.pywebview.api.get_news(!!force);
    newsState.items = Array.isArray(r.items) ? r.items : [];
    newsState.erreurs = Array.isArray(r.erreurs) ? r.erreurs : [];
    newsState.recupere = r.recupere_le || null;
    newsState.source = r.source || '';
  } catch (err) {
    console.error('[Actualités]', err);
    newsState.items = [];
    newsState.erreurs = [String(err && err.message ? err.message : err)];
  }
  // Actualisation en échec : les titres déjà affichés restent, l'état le dit
  newsState.conserves = !newsState.items.length && newsState.erreurs.length > 0 && anciens.length > 0;
  if (newsState.conserves) newsState.items = anciens;
  newsState.charge = true;
  newsState.enCours = false;
  refresh.disabled = false;
  renderNews();
  renderFicheActualites();
}

function renderNews() {
  const list = document.getElementById('news-list'), filters = document.getElementById('news-filters'), status = document.getElementById('news-status');
  if (!list) return;
  const items = newsState.items;
  const compte = new Map();
  items.forEach(i => (i.tickers || []).forEach(t => compte.set(t, (compte.get(t) || 0) + 1)));
  if (newsState.filtre !== 'all' && !compte.has(newsState.filtre)) newsState.filtre = 'all';
  redessinerAvecFocus(filters, items.length ? [['all', `Toutes (${items.length})`], ...[...compte.entries()].sort((a, b) => b[1] - a[1]).map(([t, n]) => [t, `${t.replace(/\.[A-Za-z]{1,4}$/, '')} (${n})`])]
    .map(([k, lib]) => `<button type="button" class="mc-scn-btn ${k === newsState.filtre ? 'active' : ''}" data-nf="${escapeHtml(k)}" aria-pressed="${k === newsState.filtre}">${escapeHtml(lib)}</button>`).join('') : '');
  const visibles = newsState.filtre === 'all' ? items : items.filter(i => (i.tickers || []).includes(newsState.filtre));
  const heure = newsState.recupere ? String(newsState.recupere).slice(11, 16) : '';
  const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? 's' : ''}`;
  status.textContent = newsState.conserves ? `Actualisation impossible (connexion ou source indisponible) : ${pluriel(visibles.length, 'dépêche')} de la lecture précédente.`
    : items.length ? `${pluriel(visibles.length, 'dépêche')} · source ${newsState.source || '?'}${heure ? ` · actualisé à ${heure}` : ''}${newsState.erreurs.length ? ` · ${pluriel(newsState.erreurs.length, 'ligne')} en échec` : ''}`
    : 'Aucune dépêche disponible.';
  if (!visibles.length) {
    list.innerHTML = `<p class="mc-note">${newsState.erreurs.length ? 'Impossible de récupérer les titres (connexion ou source indisponible). ' + escapeHtml(newsState.erreurs.slice(0, 2).join(' · ')) : 'La source n’a renvoyé aucune dépêche pour vos lignes.'}</p>`;
    return;
  }
  list.innerHTML = visibles.map(htmlDepeche).join('');
}

// Une dépêche, ici et dans la fiche d'une ligne
function htmlDepeche(i) {
  const tickersBadges = (i.tickers || []).map(t => `<span class="pill-badge pill-blue">${escapeHtml(t.replace(/\.[A-Za-z]{1,4}$/, ''))}</span>`).join(' ');
  const sourceDate = `${escapeHtml(i.source || 'source inconnue')}${i.date ? ' — ' + escapeHtml(tempsRelatif(i.date)) : ''}`;
  return `
    <a class="news-item" href="#" data-url="${escapeHtml(i.url)}" title="Ouvrir la dépêche originale">
      <div class="news-header">
        <div class="news-title">${escapeHtml(i.titre)}</div>
        <div class="news-meta-tickers">${tickersBadges}</div>
      </div>
      <div class="news-meta">
        <span>Source : ${sourceDate}</span>
      </div>
    </a>`;
}

function ouvrirDepeche(e) {
  const a = e.target.closest('[data-url]');
  if (!a) return;
  e.preventDefault();
  const url = a.dataset.url;
  if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) window.pywebview.api.open_url(url);
  else window.open(url, '_blank', 'noopener');
}

// Chargement différé : les titres sont demandés quand leur bloc devient visible, pas à l'ouverture de la page
function chargerActualitesSiVisibles() {
  if (newsState.visible && !newsState.charge) loadNews(false);
}

(function observerActualites() {
  new IntersectionObserver(entrees => {
    newsState.visible = entrees[entrees.length - 1].isIntersecting;
    chargerActualitesSiVisibles();
  }).observe(document.getElementById('news-panel'));
})();

(function setupNews() {
  const list = document.getElementById('news-list'), filters = document.getElementById('news-filters'), refresh = document.getElementById('news-refresh');
  if (list) list.addEventListener('click', ouvrirDepeche);
  if (filters) filters.addEventListener('click', (e) => {
    const b = e.target.closest('[data-nf]');
    if (b) { newsState.filtre = b.dataset.nf; renderNews(); }
  });
  if (refresh) refresh.addEventListener('click', () => loadNews(true));
})();
