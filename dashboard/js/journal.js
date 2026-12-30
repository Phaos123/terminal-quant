// --- JOURNAL DES TRANSACTIONS (page Positions) : saisie de transactions.csv et rapprochement avec positions.csv ---
// Validation, calculs et rapprochement viennent de Python (transactions.py) ; rien ici n'écrit dans positions.csv.
sortState.journal = { key: null, dir: 1 };
// État renvoyé par Python ; `enAttente` : corrections affichées mais pas encore enregistrables, `occupe` : enregistrement en cours
let journal = { lignes: [], erreurs: [], bilan: null, flux: null, rapprochement: null, types: {}, charge: false, enAttente: false, occupe: false };

const TYPES_JOURNAL = {
  achat: ['Achat', 'pill-blue'],
  vente: ['Vente', 'pill-amber'],
  dividende: ['Dividende', 'pill-neutral'],
  frais: ['Frais', 'pill-neutral'],
  versement: ['Versement', 'pill-neutral'],
  retrait: ['Retrait', 'pill-neutral'],
  division: ['Division', 'pill-neutral'],
  position_initiale: ['Position initiale', 'pill-neutral']
};
const AIDES_JOURNAL = {
  achat: 'Frais : courtage et taxe sur les transactions. Montant : total débité ; vide, il est calculé.',
  vente: 'Montant : total crédité, frais déduits ; vide, il est calculé.',
  dividende: 'Montant net reçu. Pour des intérêts sur les liquidités, ticker CASH.',
  frais: 'Frais isolés, comme des droits de garde. Ils ne changent pas le prix de revient.',
  versement: 'Argent ajouté sur le compte.',
  retrait: 'Argent retiré du compte.',
  division: 'Nouvelles actions pour une ancienne : 5, ou 1/10 pour un regroupement. Une action gratuite pour 10 : 11/10.',
  position_initiale: 'État au début de cette journée, quand les achats plus anciens manquent. Liquidités : ticker CASH, solde en quantité.'
};
const JOURNAL_COLS = ['date', 'type', 'ticker', 'quantite', 'prix', 'frais', 'montant', 'gain', 'note', null];
// Position initiale et division passent toujours en premier dans leur journée (transactions.RANGS)
const ordonnable = l => l.type !== 'position_initiale' && l.type !== 'division';
const elJournal = nom => document.getElementById(`journal-${nom}`);
const aujourdhuiISO = () => new Date().toLocaleDateString('sv-SE');
const prixAffiche = v => v ? (toNum(v) !== null ? formatPrix(toNum(v)) : escapeHtml(v)) : '—';

async function chargerJournal() {
  const api = window.pywebview && window.pywebview.api;
  if (!api || !api.get_journal || journal.enAttente || journal.occupe) return;
  try {
    journal = { ...journal, ...await api.get_journal(), charge: true };
  } catch (err) {
    console.error('[Journal]', err);
    journal = { ...journal, lignes: [], erreurs: [], bilan: null, flux: null, rapprochement: null, illisible: true, erreur: ERREUR_INTERNE, charge: true };
  }
  renderJournal();
}

// --- Affichage ---
function renderJournal() {
  const { bilan, lignes } = journal, vide = !lignes.length && !journal.illisible;
  elJournal('ajouter').disabled = !journal.charge || journal.illisible;
  elJournal('importer').disabled = !journal.charge || !!journal.erreur;  // un journal en erreur ne peut pas être comparé
  elJournal('vide').hidden = !vide;
  elJournal('contenu').hidden = !lignes.length;
  const erreur = elJournal('erreur');
  erreur.textContent = journal.erreur ? `${journal.enAttente ? 'Corrections pas encore enregistrées. Il reste à corriger : ' : ''}${journal.erreur}${journal.illisible ? '' : ' Aucun chiffre n’est calculé en attendant.'}` : '';
  erreur.classList.toggle('visible', !!journal.erreur);
  elJournal('avertissements').innerHTML = lignes.length && bilan ? bilan.avertissements.map(a => `<p>${escapeHtml(a)}</p>`).join('') : '';

  const euro = v => formatEuro(v), stats = !bilan ? [] : [
    ['Gains réalisés', fmtGain(bilan.gain_realise, euro), bilan.ventes_sans_gain ? `hors ${bilan.ventes_sans_gain} vente${bilan.ventes_sans_gain > 1 ? 's' : ''} sans prix de revient connu` : 'ventes, frais déduits, avant impôt'],
    ['Dividendes et intérêts', euro(bilan.dividendes), 'nets reçus'],
    ['Frais isolés', euro(bilan.frais), 'hors frais d’achat et de vente'],
    ['Liquidités', euro(bilan.solde), 'solde selon le journal']];
  elJournal('bilan').innerHTML = stats.map(([nom, valeur, aide]) =>
    `<div class="mc-stat-card"><div class="mc-stat-title">${nom}</div><div class="mc-stat-val">${valeur}</div><div class="mc-stat-sub">${aide}</div></div>`).join('');
  renderTableauJournal();
  renderRapprochement();
  renderPerformanceReelle();  // elle signale un journal modifié depuis le rapport
}

function renderTableauJournal() {
  const { lignes, flux } = journal;
  const gains = new Map(((journal.bilan || {}).ventes || []).map(v => [v.ligne, v]));
  const fautives = new Set(journal.erreurs.map(e => e.ligne));
  const items = lignes.map((l, idx) => ({ l, idx, flux: flux ? flux[idx] : null, vente: gains.get(idx) }));
  const lignesTriees = sortRows(items, sortState.journal, {
    date: x => x.l.date, type: x => (TYPES_JOURNAL[x.l.type] || [x.l.type])[0], ticker: x => x.l.ticker, quantite: x => toNum(x.l.quantite),
    prix: x => toNum(x.l.prix_unitaire), frais: x => toNum(x.l.frais), montant: x => x.flux, gain: x => x.vente && x.vente.gain, note: x => x.l.note
  }, (a, b) => b.idx - a.idx);  // par défaut, la plus récente d'abord
  // Changer l'ordre d'un même jour n'a de sens que dans l'ordre par défaut d'un journal valide
  const echangeable = (i, j) => !sortState.journal.key && journal.bilan && lignes[j] && lignes[i].date === lignes[j].date && ordonnable(lignes[i]) && ordonnable(lignes[j]);
  const fleche = (i, sens, signe) => echangeable(i, i + sens)
    ? `<button class="btn-table-action" onclick="deplacerOperation(${i}, ${sens})" title="Même jour : compter ${sens > 0 ? 'après la suivante' : 'avant la précédente'}" aria-label="Compter cette opération ${sens > 0 ? 'plus tard' : 'plus tôt'} dans la journée">${signe}</button>` : '';
  redessinerAvecFocus(elJournal('tbody'), lignesTriees.map(({ l, idx, flux: f, vente }) => {
    const [nom, classe] = TYPES_JOURNAL[l.type] || [l.type || '—', 'pill-neutral'];
    const quantite = toNum(l.quantite), description = escapeHtml(`${nom} ${l.ticker || ''} du ${fmtJour(l.date)}`);
    return `
    <tr${fautives.has(idx) ? ' class="ligne-fautive"' : ''}>
      <td class="cell-mono">${escapeHtml(fmtJour(l.date))}</td>
      <td><span class="pill-badge ${classe}">${escapeHtml(nom)}</span></td>
      <td class="cell-mono">${escapeHtml(l.ticker || '—')}</td>
      <td class="cell-mono">${l.type === 'division' ? `× ${escapeHtml(String(l.quantite).replace(/\./g, ','))}` : (quantite !== null ? fmtQuantite(quantite) : escapeHtml(l.quantite || '—'))}</td>
      <td class="cell-mono">${prixAffiche(l.prix_unitaire)}</td>
      <td class="cell-mono">${toNum(l.frais) !== null ? formatEuro(toNum(l.frais)) : escapeHtml(l.frais || '—')}</td>
      <td class="cell-mono">${f ? `${f > 0 ? '+' : '−'}${formatEuro(Math.abs(f))}` : (f === null && l.montant ? escapeHtml(l.montant) : '—')}</td>
      <td class="cell-mono">${vente ? fmtGain(vente.gain, v => formatEuro(v)) : '—'}</td>
      <td class="cell-note" title="${escapeHtml(l.note)}">${escapeHtml(l.note || '—')}</td>
      <td>${fleche(idx, 1, '↑')}${fleche(idx, -1, '↓')}
        <button class="btn-table-action" onclick="ouvrirOperation(${idx})" aria-label="Modifier : ${description}">Modifier</button>
        <button class="btn-table-action btn-table-danger" onclick="supprimerOperation(${idx})" title="Supprimer l'opération" aria-label="Supprimer : ${description}">✕</button>
      </td>
    </tr>`;
  }).join(''));
}

function renderRapprochement() {
  const lignes = journal.rapprochement, etat = document.getElementById('rapprochement-etat');
  document.getElementById('rapprochement-table').hidden = !lignes;
  if (!lignes) {
    etat.textContent = journal.erreur_positions ? `Comparaison impossible. ${journal.erreur_positions}`
      : (journal.erreur ? 'Comparaison impossible tant que le journal contient une erreur.' : 'La comparaison apparaîtra dès la première opération du journal.');
    return;
  }
  const nb = lignes.filter(r => r.ecarts.length).length, inconnues = lignes.some(r => r.quantite_journal === null || (!r.liquidites && r.quantite_journal && r.prix_journal === null));
  etat.textContent = (nb ? `${nb} ligne${nb > 1 ? 's' : ''} avec un écart.` : 'Aucun écart.') + (inconnues ? ' « — » : valeur inconnue, non comparée.' : '');
  const cellules = (a, b, ecart, differe, f) => `<td class="cell-mono">${f(a)}</td><td class="cell-mono">${f(b)}</td>
      <td class="cell-mono">${differe ? `<strong class="val-ecart">${ecart > 0 ? '+' : '−'}${f(Math.abs(ecart))}</strong>` : (ecart === null ? '—' : '✓')}</td>`;
  document.getElementById('rapprochement-tbody').innerHTML = lignes.map(r => {
    const constats = [];
    if (r.absent_du_journal) constats.push('Absent du journal');
    else if (r.absent_de_positions && r.quantite_journal !== null) constats.push('Absent de positions.csv');
    else if (r.ecarts.includes('quantite')) constats.push(r.liquidites ? 'Solde différent' : 'Quantité différente');
    if (r.ecarts.includes('prix')) constats.push(r.frais_expliquent ? 'Prix saisi sans les frais d’achat' : 'Prix de revient différent');
    if (r.quantite_journal === null) constats.push('Solde inconnu');
    else if (!r.liquidites && r.quantite_journal && r.prix_journal === null) constats.push('Prix de revient inconnu');
    const texte = constats.join(' · ') || 'Conforme';
    return `
    <tr>
      <td class="cell-mono">${r.liquidites ? 'Liquidités' : escapeHtml(r.ticker)}</td>
      ${cellules(r.quantite_journal, r.quantite_positions, r.ecart_quantite, r.ecarts.includes('quantite'), r.liquidites ? v => formatEuro(v) : fmtQuantite)}
      ${cellules(r.prix_journal, r.prix_positions, r.ecart_prix, r.ecarts.includes('prix'), formatPrix)}
      <td><span class="pill-badge ${r.ecarts.length ? (r.ecarts.length === 1 && r.frais_expliquent ? 'pill-amber' : 'pill-fort') : 'pill-neutral'}">${texte}</span></td>
    </tr>`;
  }).join('');
}

// --- Enregistrement ---
let badgeJournalTimer = null;
function badgeJournal(texte, ok) {
  const badge = elJournal('badge');
  badge.className = `pill-badge ${ok ? 'pill-blue' : 'pill-fort'}`;
  badge.textContent = texte;
  badge.hidden = false;
  clearTimeout(badgeJournalTimer);
  badgeJournalTimer = setTimeout(() => { badge.hidden = true; }, ok ? 2500 : 8000);
}

// Envoie tout le journal à Python, qui le refuse s'il est incohérent. Exception : si le fichier contenait déjà des erreurs et
// qu'il en reste moins, la correction est gardée à l'écran ; sinon plusieurs erreurs s'empêcheraient d'être corrigées.
// `refuser` : reçoit le message d'un refus. Renvoie true si c'est enregistré ou gardé à l'écran.
async function enregistrerJournal(nouvelles, refuser) {
  if (journal.occupe) return false;
  journal.occupe = true;
  let res;
  try {
    res = await window.pywebview.api.save_journal(nouvelles);
  } catch (err) {
    console.error('[Journal]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  journal.occupe = false;
  if (res.success) {
    journal = { ...journal, ...res.journal, enAttente: false };
    renderJournal();
    badgeJournal('✓ Enregistré dans transactions.csv', true);
    return true;
  }
  if (res.conflit) {
    journal.enAttente = false;
    await chargerJournal();
    refuser(`Non enregistré : ${res.error} Le tableau affiche maintenant son contenu actuel : vérifiez-le, puis recommencez.`);
    return false;
  }
  const erreurs = res.erreurs || [];
  if (erreurs.length && erreurs.length < journal.erreurs.length) {
    journal = { ...journal, lignes: nouvelles, erreurs, erreur: res.error, enAttente: true };
    elJournal('badge').hidden = true;  // un « Enregistré » précédent serait trompeur
    renderJournal();
    return true;
  }
  refuser(`Non enregistré : ${res.error || 'erreur inconnue.'}`);
  return false;
}

async function deplacerOperation(idx, sens) {
  const lignes = [...journal.lignes];
  [lignes[idx], lignes[idx + sens]] = [lignes[idx + sens], lignes[idx]];
  await enregistrerJournal(lignes, m => alert(m));
}

async function supprimerOperation(idx) {
  const l = journal.lignes[idx];
  if (!l || !confirm(`Supprimer cette opération du journal ?\n\n${(TYPES_JOURNAL[l.type] || [l.type])[0]} ${l.ticker || ''} du ${fmtJour(l.date)}`)) return;
  await enregistrerJournal(journal.lignes.filter((_, i) => i !== idx), m => alert(m));
}

// --- Formulaire d'une opération ---
const operationEl = document.getElementById('operation'), operationForm = document.getElementById('operation-form');
const champOperation = nom => document.getElementById(`operation-${nom}`);
const CHAMPS_OPERATION = ['date', 'type', 'ticker', 'quantite', 'prix_unitaire', 'frais', 'montant', 'note'];
let operationEditee = null;  // copie de la ligne à l'ouverture ; null pour un ajout

function erreurOperation(message) {
  const el = champOperation('erreur');
  el.textContent = message || '';
  el.classList.toggle('visible', !!message);
}

// Seuls les champs admis par le type choisi sont montrés et envoyés
function adapterOperation() {
  const type = champOperation('type').value, { requis = [], facultatifs = [] } = journal.types[type] || {};
  ['ticker', 'quantite', 'prix_unitaire', 'frais', 'montant'].forEach(c => {
    champOperation(c).closest('.form-group').hidden = !requis.includes(c) && !facultatifs.includes(c);
    champOperation(c).required = requis.includes(c);
  });
  document.querySelector('label[for="operation-quantite"]').textContent = type === 'division' ? 'Rapport (nouvelles / anciennes)' : 'Quantité';
  document.querySelector('label[for="operation-prix_unitaire"]').textContent = type === 'position_initiale' ? 'Prix de revient (€), facultatif' : 'Prix unitaire (€)';
  document.querySelector('label[for="operation-montant"]').textContent = facultatifs.includes('montant') ? 'Montant (€), facultatif' : 'Montant (€)';
  champOperation('aide').textContent = AIDES_JOURNAL[type] || '';
}

function ouvrirOperation(idx = null) {
  const l = idx === null ? null : journal.lignes[idx];
  operationEditee = l ? { ...l } : null;
  document.getElementById('operation-titre').textContent = l ? 'Modifier l’opération' : 'Nouvelle opération';
  const valeurs = l || { date: aujourdhuiISO(), type: 'achat' };
  const types = Object.keys(TYPES_JOURNAL);
  champOperation('type').innerHTML = (types.includes(valeurs.type) ? types : [valeurs.type, ...types])
    .map(t => `<option value="${escapeHtml(t)}">${escapeHtml((TYPES_JOURNAL[t] || [t || '(vide)'])[0])}</option>`).join('');
  const decimaux = ['quantite', 'prix_unitaire', 'frais', 'montant'];  // « 3.6 » du fichier affiché « 3,6 »
  CHAMPS_OPERATION.forEach(c => { champOperation(c).value = decimaux.includes(c) ? String(valeurs[c] || '').replace(/\./g, ',') : (valeurs[c] || ''); });
  document.getElementById('operation-tickers').innerHTML = [...new Set([...journal.lignes.map(x => x.ticker), ...appState.positionsRows.filter(r => r.type !== 'crypto').map(r => r.ticker)])]
    .filter(Boolean).sort().map(t => `<option value="${escapeHtml(t)}"></option>`).join('');
  champOperation('date').max = aujourdhuiISO();
  erreurOperation(null);
  adapterOperation();
  operationEl.showModal();
}

operationForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (journal.occupe) return;
  erreurOperation(null);
  const type = champOperation('type').value, { requis = [], facultatifs = [] } = journal.types[type] || {};
  const admis = new Set(['date', 'type', 'note', ...requis, ...facultatifs]);
  const saisie = Object.fromEntries(CHAMPS_OPERATION.map(c => [c, admis.has(c) ? champOperation(c).value.trim() : '']));
  const lignes = [...journal.lignes];
  if (operationEditee) {  // retrouvée par son contenu : le tableau a pu être rechargé depuis l'ouverture
    const idx = lignes.findIndex(l => memeLigne(l, operationEditee));
    if (idx < 0) {
      erreurOperation('Non enregistré : cette opération a été modifiée ou supprimée dans transactions.csv pendant l’édition. Notez votre saisie, puis annulez et rouvrez-la.');
      return;
    }
    lignes[idx] = { ...lignes[idx], ...saisie };
  } else {
    const nouvelle = JSON.stringify(CHAMPS_OPERATION.slice(0, 5).map(c => c === 'ticker' ? saisie[c].toUpperCase() : (toNum(saisie[c]) ?? saisie[c])));
    const pareille = l => JSON.stringify(CHAMPS_OPERATION.slice(0, 5).map(c => toNum(l[c]) ?? l[c])) === nouvelle;
    if (lignes.some(l => pareille(l) && toNum(l.montant) === toNum(saisie.montant)) && !confirm('Une opération identique existe déjà dans le journal. L’ajouter quand même ?')) return;
    lignes.push(saisie);
  }
  const bouton = document.getElementById('operation-enregistrer');
  bouton.disabled = true;
  try {
    if (await enregistrerJournal(lignes, erreurOperation)) operationEl.close();
  } finally {
    bouton.disabled = false;
  }
});

// --- Reprise de positions.csv : aperçu, puis enregistrement sur confirmation ---
const repriseEl = document.getElementById('reprise'), repriseDate = document.getElementById('reprise-date');
let lignesReprise = [];

function erreurReprise(message) {
  const el = document.getElementById('reprise-erreur');
  el.textContent = message || '';
  el.classList.toggle('visible', !!message);
}

async function apercuReprise() {
  const bouton = document.getElementById('reprise-enregistrer');
  bouton.disabled = true;
  let res;
  try {
    res = await window.pywebview.api.get_positions_initiales(repriseDate.value);
  } catch (err) {
    console.error('[Journal]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  lignesReprise = res.success ? res.lignes : [];
  erreurReprise(res.success ? null : res.error);
  document.getElementById('reprise-tbody').innerHTML = lignesReprise.map(l => `
    <tr><td class="cell-mono">${escapeHtml(l.ticker)}</td><td class="cell-mono">${fmtQuantite(toNum(l.quantite))}</td><td class="cell-mono">${prixAffiche(l.prix_unitaire)}</td></tr>`).join('');
  bouton.textContent = `Enregistrer ${lignesReprise.length} ligne${lignesReprise.length > 1 ? 's' : ''}`;
  bouton.disabled = !lignesReprise.length || !repriseDate.value;
}

elJournal('reprendre').addEventListener('click', () => {
  repriseDate.value = repriseDate.max = aujourdhuiISO();
  repriseEl.showModal();
  apercuReprise();
});
repriseDate.addEventListener('change', apercuReprise);
document.getElementById('reprise-enregistrer').addEventListener('click', async () => {
  if (await enregistrerJournal(lignesReprise, erreurReprise)) repriseEl.close();
});

document.getElementById('reprise-annuler').addEventListener('click', () => repriseEl.close());
document.getElementById('operation-annuler').addEventListener('click', () => operationEl.close());
champOperation('type').addEventListener('change', adapterOperation);
elJournal('ajouter').addEventListener('click', () => ouvrirOperation());
setupSortableTable('journal-table', 'journal', JOURNAL_COLS, renderTableauJournal);
