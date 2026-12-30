// --- PAGE RISQUE : scénarios de choc (stress_tests.py, ou saisi à l'écran) et rejeu de 2022 (rejeu_2022.py) ---
const scenariosChoc = { mode: 'marche', options: new Set(), chocs: [] };  // chocs : [{ type, cible, pct }], gardés jusqu'à la fermeture

// Scénario libre. Le choc le plus précis l'emporte (ligne, puis secteur, puis zone), sans addition ; une ligne sans choc ne bouge
// pas. Même structure que stress_tests.appliquer (tests/test_stress_tests.py exécute cette fonction)
function effetsDesChocs(lignes, chocs, total) {
  const priorite = [['ligne', 'ticker'], ['secteur', 'secteur'], ['zone', 'zone']];
  const connu = v => typeof v === 'number' && isFinite(v);
  const detail = lignes.map(l => {
    const choc = priorite.map(([type, champ]) => chocs.find(c => c.type === type && c.cible === l[champ])).find(Boolean);
    const pct = choc ? Math.max(choc.pct, -100) : 0;
    return { ...l, choc_pct: pct, effet_eur: connu(l.valeur) ? l.valeur * pct / 100 : null };
  }).sort((a, b) => (a.effet_eur === null) - (b.effet_eur === null) || a.effet_eur - b.effet_eur);
  const connus = detail.filter(l => l.effet_eur !== null), investi = connus.reduce((s, l) => s + l.valeur, 0);
  const effet = connus.length || !detail.length ? connus.reduce((s, l) => s + l.effet_eur, 0) : null;
  return { effet_eur: effet, effet_pct: effet === null ? null : effet / total * 100, part_couverte_pct: investi > 0 ? 100 : null,
    non_couvertes: detail.filter(l => l.effet_eur === null).map(l => l.ticker), lignes: detail };
}

const effetPct = (v, d = 1) => fmtGain(v, x => fmtPct(x, d));
const effetEuro = v => fmtGain(v, x => formatEuro(x, 0));
const carteScenario = (titre, valeur, sous = '') => `<div class="mc-stat-card"><span class="mc-stat-title">${titre}</span><span class="mc-stat-val">${valeur}</span><span class="mc-stat-sub">${sous}</span></div>`;

function resultatDuScenario() {
  const s = appState.derived.stress, S = scenariosChoc;
  if (S.mode === 'marche') return s.marche;
  if (S.mode === 'banque') return s.banque.find(r => r.secteurs.length === S.options.size + 1 && [...S.options].every(o => r.secteurs.includes(o)));
  return S.chocs.length ? effetsDesChocs(s.marche.lignes, S.chocs, appState.data.metriques_globales.valeur_totale) : null;
}

function noteDuScenario(r) {
  const S = scenariosChoc, notes = [];
  if (S.mode === 'marche') {
    notes.push('<strong>Limite :</strong> un bêta calculé sur un an peut sous-estimer une crise, où les lignes baissent davantage ensemble.');
    const negatifs = r.lignes.filter(l => isNum(l.effet_eur) && l.effet_eur > 0);
    if (negatifs.length) notes.push(`Bêta négatif : ${negatifs.map(l => escapeHtml(l.ticker)).join(', ')} gagnerait dans ce calcul. C’est peu sûr en crise ; sans ce gain, l’effet total serait de ${effetPct(r.effet_sans_gains_pct)}.`);
  } else if (S.mode === 'banque') {
    notes.push('Seules les lignes de ces secteurs baissent : aucune contagion au reste, et les banques contenues dans les ETF ne sont pas comptées. Une vraie crise bancaire toucherait davantage de lignes.');
  } else {
    notes.push('Le choc le plus précis l’emporte (ligne, puis secteur, puis zone) : ils ne s’additionnent pas. Les autres lignes ne bougent pas. Ce scénario n’est ni enregistré ni repris dans le rapport pour l’IA.');
  }
  if (r && r.non_couvertes.length) notes.push(`<strong>Effet inconnu</strong>, hors du total : ${r.non_couvertes.map(escapeHtml).join(', ')}. Le calcul couvre ${fmtPct(r.part_couverte_pct, 1)} des placements.`);
  return notes.join('<br>');
}

function renderScenarios() {
  const s = (appState.derived || {}).stress, S = scenariosChoc, el = id => document.getElementById(id);
  el('choc-corps').hidden = !s;
  el('choc-vide').hidden = !!s;
  if (!s) return;
  choisirBouton('#choc-modes [data-choc]', 'choc', S.mode);
  document.querySelectorAll('#choc-modes [data-choc]').forEach(b => {
    if (b.dataset.choc === 'marche') b.textContent = `Marché ${fmtChoc(s.marche.choc_pct)}`;
    if (b.dataset.choc === 'banque') b.textContent = `Banque ${fmtChoc(s.banque[0].choc_pct)}`;
  });
  el('choc-options').hidden = S.mode !== 'banque';
  el('choc-libre').hidden = S.mode !== 'libre';
  if (S.mode === 'libre') renderChocsLibres();
  const r = resultatDuScenario();
  el('choc-note').innerHTML = noteDuScenario(r);
  el('choc-resultat').hidden = !r;
  if (!r) return;
  const touchees = r.lignes.filter(l => l.choc_pct !== 0);
  el('choc-chiffres').innerHTML = carteScenario('Effet sur le portefeuille', effetEuro(r.effet_eur), 'par rapport à la valeur du rapport')
    + carteScenario('En % de la valeur totale', effetPct(r.effet_pct), 'liquidités comprises, qui ne bougent pas')
    + carteScenario('Lignes touchées', `${touchees.filter(l => l.effet_eur !== null).length} sur ${r.lignes.length}`, 'hors liquidités');
  const total = appState.data.metriques_globales.valeur_totale, beta = S.mode === 'marche';
  el('choc-table').innerHTML = `<thead><tr><th>Ligne</th><th>Nom</th><th>Valeur</th>${beta ? '<th>Bêta</th>' : ''}<th>Choc appliqué</th><th>Effet (€)</th><th>Effet sur le total</th></tr></thead>
    <tbody>${touchees.map(l => `<tr><td class="cell-mono" style="font-weight:500;">${escapeHtml(l.ticker)}</td><td>${escapeHtml(l.nom)}</td>
      <td class="cell-mono">${formatEuro(l.valeur, 0)}</td>${beta ? `<td class="cell-mono">${fmtNum(l.beta, 2)}</td>` : ''}
      <td class="cell-mono">${effetPct(l.choc_pct)}</td><td class="cell-mono">${effetEuro(l.effet_eur)}</td>
      <td class="cell-mono">${isNum(l.effet_eur) ? fmtPoints(l.effet_eur / total * 100, 2) : '—'}</td></tr>`).join('')
      || `<tr><td colspan="${beta ? 7 : 6}">Aucune ligne n’est touchée par ce scénario.</td></tr>`}</tbody>`;
}

const fmtChoc = v => `${v < 0 ? '−' : '+'}${fr(Math.abs(v), Number.isInteger(v) ? 0 : 1)}\u00a0%`;

function ciblesDeChoc(type) {
  const lignes = appState.derived.stress.marche.lignes;
  if (type === 'ligne') return lignes.map(l => [l.ticker, `${l.nom} (${l.ticker})`]).sort((a, b) => a[1].localeCompare(b[1], 'fr'));
  return [...new Set(lignes.map(l => l[type]))].sort((a, b) => a.localeCompare(b, 'fr')).map(v => [v, libelleClasse(v)]);
}

function renderChocsLibres() {
  const S = scenariosChoc, type = document.getElementById('choc-type').value, cible = document.getElementById('choc-cible');
  const cibles = ciblesDeChoc(type), choisie = cible.value;
  cible.innerHTML = cibles.map(([v, nom]) => `<option value="${escapeHtml(v)}">${escapeHtml(nom)}</option>`).join('');
  if (cibles.some(([v]) => v === choisie)) cible.value = choisie;
  const types = { ligne: 'Ligne', secteur: 'Secteur', zone: 'Zone' };
  redessinerAvecFocus(document.getElementById('choc-liste'), S.chocs.map((c, i) => `<button type="button" class="mc-scn-btn" data-retirer="${i}" title="Retirer ce choc" aria-label="Retirer : ${types[c.type]} ${escapeHtml(libelleClasse(c.cible))}">${types[c.type]} ${escapeHtml(libelleClasse(c.cible))} : ${fmtChoc(c.pct)} ✕</button>`).join(''));
}

(function setupScenarios() {
  const el = id => document.getElementById(id);
  el('choc-modes').addEventListener('click', e => {
    const b = e.target.closest('[data-choc]');
    if (!b) return;
    scenariosChoc.mode = b.dataset.choc;
    renderScenarios();
  });
  el('choc-options').addEventListener('change', e => {
    scenariosChoc.options[e.target.checked ? 'add' : 'delete'](e.target.value);
    renderScenarios();
  });
  el('choc-type').addEventListener('change', renderChocsLibres);
  el('choc-libre').addEventListener('submit', e => {
    e.preventDefault();
    const pct = toNum(el('choc-pct').value.replace('−', '-')), type = el('choc-type').value, cible = el('choc-cible').value;
    const valide = isNum(pct) && pct >= -100 && pct <= 100 && cible !== '';
    el('choc-erreur').textContent = valide ? '' : 'Indiquez une variation entre −100 et 100 %, avec le signe « - » pour une baisse.';
    if (!valide) return;
    scenariosChoc.chocs = [...scenariosChoc.chocs.filter(c => c.type !== type || c.cible !== cible), { type, cible, pct }];
    renderScenarios();
  });
  el('choc-liste').addEventListener('click', e => {
    const b = e.target.closest('[data-retirer]');
    if (!b) return;
    scenariosChoc.chocs.splice(Number(b.dataset.retirer), 1);
    renderScenarios();
  });
})();

// --- Rejeu de 2022 : calculé par le générateur, donc absent des anciens rapports ---
function renderRejeu() {
  const r = (appState.data || {}).rejeu_2022, el = id => document.getElementById(id);
  const pret = !!r && Array.isArray(r.lignes);
  el('rejeu-corps').hidden = !pret;
  el('rejeu-vide').hidden = pret;
  if (!pret) {
    el('rejeu-vide').textContent = r && r.erreur ? `Rejeu impossible : ${r.erreur}` : 'Absent de ce rapport. Utilisez « Actualiser le rapport » pour le calculer.';
    return;
  }
  const b = r.baisse_max;
  const exclues = r.lignes.filter(l => l.statut === 'absent'), substituts = r.lignes.filter(l => l.statut === 'substitut');
  el('rejeu-chiffres').innerHTML = carteScenario('Sur l’année', effetPct(r.effet_pct), `${effetEuro(r.effet_eur)}${exclues.length ? ', sur la partie rejouée' : ''}`)
    + carteScenario('Baisse maximale', b ? effetPct(b.pct) : '—', b && b.pct < 0 ? `${effetEuro(b.eur)}, du ${fmtJour(b.pic)} au ${fmtJour(b.creux)}` : '')
    + carteScenario('Simulé par un substitut', fmtPct(r.part_substituts_pct, 1), `de la valeur totale${isNum(r.part_substituts_placements_pct) ? `, ${fmtPct(r.part_substituts_placements_pct, 1)} des placements` : ''}`);
  const source = l => l.statut === 'reel' ? 'ses propres cours' : (l.statut === 'substitut' ? `${escapeHtml(l.substitut.nom)} (${escapeHtml(l.substitut.ticker)})` : 'aucun : ligne exclue');
  el('rejeu-table').innerHTML = `<thead><tr><th>Ligne</th><th>Nom</th><th>Cours utilisés</th><th>Valeur actuelle</th><th>Variation en 2022</th><th>Baisse maximale</th><th>Effet (€)</th></tr></thead>
    <tbody>${r.lignes.map(l => `<tr><td class="cell-mono" style="font-weight:500;">${escapeHtml(l.ticker)}</td><td>${escapeHtml(l.nom)}</td><td>${source(l)}</td>
      <td class="cell-mono">${formatEuro(l.valeur, 0)}</td><td class="cell-mono">${effetPct(l.variation_pct)}</td>
      <td class="cell-mono">${effetPct(l.baisse_max_pct)}</td><td class="cell-mono">${effetEuro(l.effet_eur)}</td></tr>`).join('') || '<tr><td colspan="7">Aucun placement : les liquidités ne bougent pas.</td></tr>'}</tbody>`;
  const notes = [];
  if (exclues.length) notes.push(`<strong>Exclu du calcul :</strong> ${exclues.map(l => escapeHtml(l.ticker)).join(', ')} (${fmtPct(r.part_exclue_pct, 1)} de la valeur totale), sans cours complets en 2022 ni substitut validé. Les pourcentages portent sur le reste, liquidités comprises.`);
  if (substituts.length) notes.push('Un substitut suit un indice proche de celui de l’ETF, qui n’existait pas encore : le résultat de ces lignes est une approximation.');
  notes.push('Dividendes réinvestis, liquidités constantes, aucun rééquilibrage. 2022 n’est qu’une crise parmi d’autres, marquée par la hausse des taux et de l’énergie.');
  el('rejeu-note').innerHTML = notes.join('<br>');
}
