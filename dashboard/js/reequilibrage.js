// --- RÉÉQUILIBRAGE (page Simulateur) : saisie de cibles.json et ordres calculés par Python (cibles.py, reequilibrage.py) ---
// Rien ici ne passe d'ordre ni n'écrit dans positions.csv. L'effet sur le risque vient du simulateur (simCompute).
let reequilibrage = { etat: null, plan: null, mode: 'complet', apport: null };
let demandeReequilibrage = 0;  // seule la dernière réponse est affichée

const elReeq = nom => document.getElementById(`reeq-${nom}`);
const RAISONS_SANS_ORDRE = {
  dans_tolerance: 'Dans la tolérance',
  trop_petit: 'Ordre trop petit',
  moins_d_un_titre: 'Moins d’un demi-titre',
  sans_liquidites: 'Argent insuffisant',
  sans_vente: 'Au-dessus de la cible, pas de vente dans ce mode',
  cours_perime: 'Cours périmé',
  sans_cours: 'Cours absent du rapport',
  sans_cible: 'Sans cible'
};
const CHAMPS_ORDRES = {
  frais_fixe_eur: 'Frais fixes par ordre (€)',
  frais_pct: 'Frais (% du montant)',
  frais_minimum_eur: 'Frais minimum par ordre (€)',
  montant_minimum_eur: 'Montant minimal d’un ordre (€)'
};

function bandeauReeq(nom, texte) {
  elReeq(nom).textContent = texte || '';
  elReeq(nom).classList.toggle('visible', !!texte);
}

async function chargerCibles() {
  const api = window.pywebview && window.pywebview.api;
  if (!api || !api.get_cibles) return;
  try {
    reequilibrage.etat = await api.get_cibles();
  } catch (err) {
    console.error('[Cibles]', err);
    reequilibrage.etat = { cibles: null, erreur: ERREUR_INTERNE, erreurs: [], avertissements: [] };
  }
  await calculerReequilibrage();
}

async function calculerReequilibrage() {
  const { etat, mode, apport } = reequilibrage, demande = ++demandeReequilibrage;
  const valides = etat && etat.cibles && !etat.erreur && !etat.erreurs.length;
  let plan = null, erreur = null;
  if (valides && (mode === 'complet' || isNum(apport))) {
    try {
      const res = await window.pywebview.api.calculer_reequilibrage(mode, mode === 'apport' ? apport : null);
      if (res.success) plan = res;
      else erreur = res.error;
    } catch (err) {
      console.error('[Rééquilibrage]', err);
      erreur = ERREUR_INTERNE;
    }
  }
  if (demande !== demandeReequilibrage) return;
  reequilibrage.plan = plan;
  renderReequilibrage(erreur);
}

function renderReequilibrage(erreurCalcul = null) {
  const { etat, plan, mode } = reequilibrage;
  if (!etat) return;
  const invalides = etat.erreurs.length ? `cibles.json est à corriger. ${etat.erreurs.join(' ')}` : null;
  elReeq('modifier').disabled = !!etat.erreur || !appState.data;
  elReeq('modifier').textContent = etat.cibles ? 'Modifier mes cibles…' : 'Saisir mes cibles…';
  bandeauReeq('erreur', etat.erreur || invalides || erreurCalcul || (plan ? plan.erreurs.join(' ') : null));
  bandeauReeq('core', etat.avertissements.join(' '));
  elReeq('vide').hidden = !!(etat.cibles || etat.erreur);
  elReeq('contenu').hidden = !etat.cibles || !!etat.erreur || !!invalides;
  choisirBouton('#reeq-panel [data-mode]', 'mode', mode);
  elReeq('apport-form').hidden = mode !== 'apport';
  elReeq('messages').innerHTML = plan ? plan.messages.map(m => `<p>${escapeHtml(m)}</p>`).join('')
    : (mode === 'apport' && !erreurCalcul ? '<p>Indiquez le montant versé, puis « Répartir ».</p>' : '');
  renderTableauReeq();
  renderEffetReeq();
}

function renderTableauReeq() {
  const { plan } = reequilibrage;
  elReeq('note').textContent = '';
  if (!plan) { elReeq('table').innerHTML = ''; return; }
  const pct = v => fmtPct(v, 2), risques = effetSurLeRisque();
  const risque = t => {
    const [a, b] = risques ? [risques.avant.parts.get(t), risques.apres.parts.get(t)] : [];
    return isNum(a) || isNum(b) ? `${fmtNum(a, 1)} → ${fmtPct(b, 1)}` : '—';
  };
  const ordre = l => {
    if (!plan.calcule) return '<span class="cell-raison">—</span>';
    if (!l.titres) return `<span class="cell-raison">${escapeHtml(RAISONS_SANS_ORDRE[l.statut] || l.statut)}</span>`;
    const n = Math.abs(l.titres);
    return `<span class="pill-badge ${l.titres > 0 ? 'pill-blue' : 'pill-amber'}">${l.titres > 0 ? 'Acheter' : 'Vendre'}</span> <span class="cell-mono">${fmtQuantite(n)} titre${n > 1 ? 's' : ''}</span>${l.partiel ? ' <small>réduit</small>' : ''}`;
  };
  const lignes = [...plan.lignes].sort((a, b) => (b.titres !== 0) - (a.titres !== 0) || Math.abs(b.ecart_points || 0) - Math.abs(a.ecart_points || 0));
  const corps = lignes.map(l => `
    <tr>
      <td class="cell-mono" title="${escapeHtml(l.nom)}">${escapeHtml(l.ticker)}</td>
      <td class="cell-mono">${pct(l.poids_pct)}</td>
      <td class="cell-mono">${isNum(l.cible_pct) ? `${fmtQuantite(l.cible_pct)}\u00a0% <small>± ${fmtQuantite(l.tolerance_points)}</small>` : '—'}</td>
      <td class="cell-mono${l.hors_tolerance ? ' val-ecart' : ''}">${fmtPoints(l.ecart_points, 2)}</td>
      <td>${ordre(l)}</td>
      <td class="cell-mono">${formatPrix(l.prix)}</td>
      <td class="cell-mono">${l.titres ? formatEuro(l.montant) : '—'}</td>
      <td class="cell-mono">${l.titres ? formatEuro(l.frais) : '—'}</td>
      <td class="cell-mono">${pct(l.poids_apres_pct)}</td>
      <td class="cell-mono">${risque(l.ticker)}</td>
    </tr>`).join('');
  const q = plan.liquidites, t = plan.totaux;
  const liquidites = q ? `
    <tr class="sim-cash-row">
      <td class="cell-mono">CASH</td><td class="cell-mono">${pct(q.poids_pct)}</td>
      <td class="cell-mono">${fmtQuantite(q.cible_pct)}\u00a0% <small>min. ${fmtQuantite(q.minimum_pct)}\u00a0%</small></td>
      <td class="cell-mono">${fmtPoints(q.ecart_points, 2)}</td>
      <td class="cell-raison" colspan="2">Reste ${formatEuro(q.valeur_apres)}, minimum ${formatEuro(q.minimum)}</td>
      <td class="cell-mono">${q.valeur_apres === q.valeur ? '—' : `${q.valeur_apres > q.valeur ? '+' : '−'}${formatEuro(Math.abs(q.valeur_apres - q.valeur))}`}</td><td>—</td>
      <td class="cell-mono">${pct(q.poids_apres_pct)}</td><td>—</td>
    </tr>` : '';
  const total = t ? `<tfoot><tr><td colspan="4">${t.ordres} ordre${t.ordres > 1 ? 's' : ''}</td>
      <td colspan="3" class="cell-mono">Achats ${formatEuro(t.achats)}${plan.mode === 'complet' ? ` · ventes ${formatEuro(t.ventes)}` : ''}</td>
      <td class="cell-mono">${formatEuro(t.frais)}</td><td colspan="2"></td></tr></tfoot>` : '';
  elReeq('table').innerHTML = `<thead><tr><th>Ligne</th><th>${plan.mode === 'apport' ? 'Poids, apport compris' : 'Poids actuel'}</th><th>Cible</th><th>Écart</th><th>Ordre</th>
    <th>Cours</th><th>Montant</th><th>Frais</th><th>Poids après</th><th>Part du risque</th></tr></thead><tbody>${corps}${liquidites}</tbody>${total}`;
  const jours = [...new Set(plan.lignes.map(l => l.date_cours).filter(Boolean))].sort();
  elReeq('note').textContent = `${jours.length ? `Cours ${jours.length > 1 ? `du ${fmtJour(jours[0])} au ${fmtJour(jours[jours.length - 1])}` : `du ${fmtJour(jours[0])}`} : le prix réel d’un ordre sera différent. ` : ''}`
    + `Une ligne hors tolérance est ramenée à sa cible, au titre le plus proche. ${plan.mode === 'complet' ? 'Les ventes sont à passer avant les achats. ' : ''}Impôts et taxe sur les transactions non comptés, sauf si vous les incluez dans vos frais.`;
}

// Indicateurs du simulateur avec les poids du rapport, puis avec ceux que donneraient les ordres ; null sans calcul
function effetSurLeRisque() {
  const { plan } = reequilibrage;
  if (!plan || !plan.calcule) return null;
  const m = buildSimModel(true), apres = new Map(plan.lignes.map(l => [l.ticker, l.poids_apres_pct]));
  if (!m.vt || !m.lines.length) return null;
  const mesurer = w => {
    const r = simCompute(m, w);
    return { ...r, parts: new Map(m.lines.map((l, i) => [l.ticker, r.rc[i]])) };
  };
  return { avant: mesurer(m.lines.map(l => l.w0)), apres: mesurer(m.lines.map(l => apres.get(l.ticker) ?? 0)), vt: m.vt };
}

function renderEffetReeq() {
  const e = effetSurLeRisque(), { plan } = reequilibrage;
  if (!e) { elReeq('effet').innerHTML = ''; return; }
  const { avant: a, apres: b } = e, couverture = Math.min(a.couvertureModele ?? 100, b.couvertureModele ?? 100);
  elReeq('effet').innerHTML = `<h3>Avant et après</h3>
    <div class="glass-table-wrap"><table class="glass-table"><thead><tr><th>Indicateur</th><th>Avant</th><th>Après</th><th>Écart</th></tr></thead><tbody>
      ${rangeePct('Volatilité annualisée (modèle)', a.vol, b.vol, 2)}
      ${rangeePct('VaR paramétrique 95 % à 1 jour (%)', a.var95, b.var95, 2)}
      ${rangeeIndicateur('VaR paramétrique 95 % à 1 jour (€)', a.var95 / 100 * e.vt, b.var95 / 100 * plan.totaux.valeur_apres, v => formatEuro(v, 0))}
      ${rangeePct('Part Core', a.core, b.core, 1)}
      ${rangeePct('Liquidités', a.cash, b.cash, 1)}
    </tbody></table></div>
    <p class="mc-note">Même calcul que le simulateur de poids.${plan.mode === 'apport' ? ' « Avant » : sans l’apport.' : ''}${couverture < 99.5 ? ` Le modèle couvre ${fmtPct(couverture, 0)} des lignes investies.` : ''}</p>`;
}

document.querySelectorAll('#reeq-panel [data-mode]').forEach(b => b.addEventListener('click', () => {
  reequilibrage.mode = b.dataset.mode;
  calculerReequilibrage();
}));
elReeq('apport-form').addEventListener('submit', (e) => {
  e.preventDefault();
  reequilibrage.apport = toNum(elReeq('apport').value) ?? 0;  // illisible : Python demande un montant supérieur à 0
  calculerReequilibrage();
});

// --- Saisie des cibles ---
const ciblesEl = document.getElementById('cibles'), ciblesForm = document.getElementById('cibles-form');
let ciblesConnues = null;  // contenu du fichier à l'ouverture : un changement fait ailleurs n'est pas écrasé

function erreurCibles(message) {
  const el = document.getElementById('cibles-erreur');
  el.textContent = message || '';
  el.classList.toggle('visible', !!message);
}

function ouvrirCibles() {
  const c = ciblesConnues = reequilibrage.etat.cibles, connues = (c && c.lignes) || {};
  const texte = v => (isNum(v) ? String(v).replace('.', ',') : '');
  const champ = (cle, sous, valeur, nom) => `<input type="text" inputmode="decimal" class="form-input" autocomplete="off" data-cle="${escapeHtml(cle)}" data-champ="${sous}" value="${texte(valeur)}" aria-label="${escapeHtml(nom)}">`;
  const lignes = lignesDuRapport().filter(l => !l.liquidites).map(l => ({ ticker: l.ticker, nom: l.nom, poids: l.poids_pct }));
  Object.keys(connues).filter(t => !lignes.some(l => l.ticker === t)).forEach(t => lignes.push({ ticker: t, nom: 'Absente du rapport', poids: null }));
  const liq = (c && c.liquidites) || {}, actuel = ((appState.derived || {}).liquidites || {}).pct;
  document.getElementById('cibles-tbody').innerHTML = lignes.map(l => {
    const v = connues[l.ticker] || {};
    return `<tr data-ticker="${escapeHtml(l.ticker)}"><td><span class="cell-mono">${escapeHtml(l.ticker)}</span><small>${escapeHtml(l.nom)}</small></td><td class="cell-mono">${fmtPct(l.poids, 2)}</td>
      <td>${champ(l.ticker, 'poids_pct', v.poids_pct, `Cible de ${l.ticker}`)}</td><td>${champ(l.ticker, 'tolerance_points', v.tolerance_points, `Tolérance de ${l.ticker}`)}</td></tr>`;
  }).join('') + `<tr class="sim-cash-row"><td><span class="cell-mono">CASH</span><small>Liquidités : cible</small></td><td class="cell-mono">${fmtPct(actuel, 1)}</td><td>${champ('', 'cible_pct', liq.cible_pct, 'Cible de liquidités')}</td><td></td></tr>
    <tr><td><span class="cell-mono">CASH</span><small>Liquidités : minimum à ne jamais franchir</small></td><td></td><td>${champ('', 'minimum_pct', liq.minimum_pct, 'Minimum de liquidités')}</td><td></td></tr>`;
  document.getElementById('cibles-ordres').innerHTML = Object.entries(CHAMPS_ORDRES).map(([cle, nom]) =>
    `<div class="form-group"><label for="cibles-${cle}">${nom}</label><input type="text" inputmode="decimal" id="cibles-${cle}" class="form-input" autocomplete="off" value="${texte(((c && c.ordres) || {})[cle])}"></div>`).join('');
  erreurCibles(null);
  totalCibles();
  ciblesEl.showModal();
}

// Total et part Core pendant la saisie ; Python refait ces contrôles à l'enregistrement
function totalCibles() {
  const poids = [...ciblesForm.querySelectorAll('[data-champ="poids_pct"], [data-champ="cible_pct"]')];
  const somme = l => Math.round(l.reduce((s, i) => s + (toNum(i.value) ?? 0), 0) * 100) / 100;
  const total = somme(poids), info = (appState.derived || {}).core_info || {}, tickers = (appState.derived || {}).core_tickers || [];
  const core = somme(poids.filter(i => tickers.includes(i.dataset.cle)));
  const el = document.getElementById('cibles-total');
  el.textContent = `Total : ${fmtQuantite(total)}\u00a0% sur 100 %${total === 100 ? ' ✓' : ''}${tickers.length ? ` · Core visé : ${fmtQuantite(core)}\u00a0%, fourchette ${fmtQuantite(info.cible_min)} à ${fmtQuantite(info.cible_max)}\u00a0%${core >= info.cible_min && core <= info.cible_max ? ' ✓' : ''}` : ''}`;
  el.classList.toggle('val-ecart', total !== 100);
}

function lireSaisieCibles() {
  const nombre = i => (i.value.trim() === '' ? null : toNum(i.value) ?? i.value.trim());  // texte illisible : refusé par Python
  const champ = nom => nombre(ciblesForm.querySelector(`[data-champ="${nom}"]`));
  const lignes = {}, oubliees = [];
  document.querySelectorAll('#cibles-tbody tr[data-ticker]').forEach(tr => {
    const [poids, tolerance] = [...tr.querySelectorAll('input')].map(nombre);
    if (poids === null && tolerance === null) {
      if (lignesDuRapport().some(l => l.ticker === tr.dataset.ticker && l.valeur > 0)) oubliees.push(tr.dataset.ticker);
      return;
    }
    lignes[tr.dataset.ticker] = { poids_pct: poids, tolerance_points: tolerance };
  });
  return { oubliees, cibles: { lignes, liquidites: { cible_pct: champ('cible_pct'), minimum_pct: champ('minimum_pct') },
    ordres: Object.fromEntries(Object.keys(CHAMPS_ORDRES).map(c => [c, nombre(document.getElementById(`cibles-${c}`))])) } };
}

ciblesForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const { oubliees, cibles } = lireSaisieCibles(), bouton = document.getElementById('cibles-enregistrer');
  if (oubliees.length) {
    erreurCibles(`Non enregistré : cible à renseigner pour ${oubliees.join(', ')}. Mettez 0 % pour une ligne à vendre.`);
    return;
  }
  erreurCibles(null);
  bouton.disabled = true;
  let res;
  try {
    res = await window.pywebview.api.save_cibles(cibles, ciblesConnues);
  } catch (err) {
    console.error('[Cibles]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  bouton.disabled = false;
  if (!res.success) {
    erreurCibles(`Non enregistré : ${res.error}${res.conflit ? ' Notez votre saisie, puis annulez et rouvrez cette fenêtre.' : ''}`);
    if (res.etat) { reequilibrage.etat = res.etat; calculerReequilibrage(); }
    return;
  }
  ciblesEl.close();
  reequilibrage.etat = res.etat;
  appState.derived = res.derived;  // les alertes de l'accueil dépendent des cibles
  hydrateAccueil();
  elReeq('badge').textContent = '✓ Enregistré dans cibles.json';
  elReeq('badge').hidden = false;
  setTimeout(() => { elReeq('badge').hidden = true; }, 2500);
  await calculerReequilibrage();
});
ciblesForm.addEventListener('input', totalCibles);
document.getElementById('cibles-annuler').addEventListener('click', () => ciblesEl.close());
elReeq('modifier').addEventListener('click', ouvrirCibles);
