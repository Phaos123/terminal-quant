// --- IMPORT D'UN EXPORT DU COURTIER dans le journal (page Positions) : aperçu, tickers, puis ajout sur confirmation ---
// Lecture, doublons et contrôles : import_courtier.py. Seules les opérations nouvelles sont cochées d'office.
const importEl = document.getElementById('import'), importBouton = document.getElementById('import-enregistrer');
const STATUTS_IMPORT = {
  nouvelle: ['Nouvelle', 'pill-blue'],
  doublon: ['Doublon', 'pill-neutral'],
  a_verifier: ['À vérifier', 'pill-amber'],
  incluse: ['Déjà comptée', 'pill-neutral'],
  sans_ticker: ['Ticker manquant', 'pill-amber'],
  erreur: ['Non importable', 'pill-fort']
};
const cochable = r => ['nouvelle', 'a_verifier', 'doublon'].includes(r.statut);
let importEnCours = { fichier: '', operations: [], tickers: {}, lignes: [], choix: new Set(), seq: 0 };

function erreurImport(message) {
  const el = document.getElementById('import-erreur');
  el.textContent = message || '';
  el.classList.toggle('visible', !!message);
}

async function ouvrirImport() {
  const bouton = elJournal('importer');
  bouton.disabled = true;  // une seule boîte de dialogue à la fois
  let res;
  try {
    res = await window.pywebview.api.open_import();
  } catch (err) {
    console.error('[Import]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  bouton.disabled = false;
  if (!res.success) {
    if (!res.annule) alert(res.error);
    return;
  }
  importEnCours = { fichier: res.fichier, operations: res.operations, tickers: {}, lignes: [], choix: new Set(), seq: 0 };
  const noms = new Map(res.operations.filter(o => o.isin && !o.probleme).map(o => [o.isin, o.nom]));
  noms.forEach((_, isin) => { importEnCours.tickers[isin] = res.tickers[isin] || ''; });
  document.getElementById('import-isin').innerHTML = [...noms].map(([isin, nom]) => `
    <label><span>${escapeHtml(nom || isin)}${isin === nom.toUpperCase() ? '' : `<small class="cell-mono">${escapeHtml(isin)}</small>`}</span>
      <input type="text" class="form-input" data-isin="${escapeHtml(isin)}" value="${escapeHtml(importEnCours.tickers[isin])}" list="import-suggestions" autocomplete="off" spellcheck="false" placeholder="GTT.PA"></label>`).join('');
  document.getElementById('import-suggestions').innerHTML = appState.positionsRows.filter(r => r.type !== 'crypto' && r.ticker !== 'CASH')
    .map(r => `<option value="${escapeHtml(r.ticker)}">${escapeHtml(r.nom)}</option>`).join('');
  document.getElementById('import-tickers').open = Object.values(importEnCours.tickers).some(t => !t);
  document.getElementById('import-tbody').innerHTML = '';
  erreurImport(null);
  importEl.showModal();
  await preparerImport();
}

async function preparerImport() {
  const seq = ++importEnCours.seq;
  importBouton.disabled = true;
  let res;
  try {
    res = await window.pywebview.api.prepare_import(importEnCours.operations, importEnCours.tickers);
  } catch (err) {
    console.error('[Import]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  if (seq !== importEnCours.seq) return;  // un ticker a été modifié entre-temps
  importEnCours.lignes = res.lignes || [];
  importEnCours.choix = new Set(importEnCours.lignes.map((r, i) => r.statut === 'nouvelle' ? i : -1).filter(i => i >= 0));
  erreurImport(res.success ? (res.blocage ? `Ces opérations ne peuvent pas encore être ajoutées telles quelles. ${res.blocage}` : null) : res.error);
  renderImport();
}

function renderImport() {
  const { lignes, operations, choix, tickers } = importEnCours;
  const nb = statut => lignes.filter(r => r.statut === statut).length;
  document.getElementById('import-resume').textContent = `${importEnCours.fichier} : ${operations.length} opération${operations.length > 1 ? 's' : ''}. `
    + Object.entries(STATUTS_IMPORT).filter(([s]) => nb(s)).map(([s, [nom]]) => `${nom} : ${nb(s)}`).join(' · ')
    + '. Les frais sont déduits du montant net. Rien n’est enregistré avant votre confirmation.';
  const manquants = Object.values(tickers).filter(t => !t).length, total = Object.keys(tickers).length;
  document.getElementById('import-tickers-resume').textContent = manquants
    ? `Tickers : ${manquants} à renseigner sur ${total}` : `Tickers : ${total} renseigné${total > 1 ? 's' : ''}, à vérifier au besoin`;
  // La plus récente d'abord, comme dans le journal
  document.getElementById('import-tbody').innerHTML = lignes.map((r, i) => {
    const l = r.ligne, [nom, classe] = STATUTS_IMPORT[r.statut], type = (TYPES_JOURNAL[l.type] || [operations[i].libelle || '—'])[0];
    const euro = v => toNum(v) !== null && v !== '' ? formatEuro(toNum(v)) : '—';
    return `
    <tr>
      <td><input type="checkbox" data-op="${i}" ${choix.has(i) ? 'checked' : ''} ${cochable(r) ? '' : 'disabled'} aria-label="Ajouter : ${escapeHtml(`${type} ${operations[i].nom} du ${fmtJour(l.date)}`)}"></td>
      <td class="cell-constat"><span class="pill-badge ${classe}">${nom}</span>${r.message ? `<small>${escapeHtml(r.message)}</small>` : ''}</td>
      <td class="cell-mono">${escapeHtml(fmtJour(l.date))}</td>
      <td>${escapeHtml(type)}</td>
      <td class="cell-valeur">${escapeHtml(operations[i].nom || '—')}<small class="cell-mono">${escapeHtml(l.ticker || (operations[i].isin === operations[i].nom.toUpperCase() ? '' : operations[i].isin))}</small></td>
      <td class="cell-mono">${fmtQuantite(toNum(l.quantite))}</td>
      <td class="cell-mono">${prixAffiche(l.prix_unitaire)}</td>
      <td class="cell-mono">${euro(l.frais)}</td>
      <td class="cell-mono">${l.montant ? euro(l.montant) : escapeHtml(operations[i].montant_brut || '—')}</td>
    </tr>`;
  }).reverse().join('');
  majBoutonImport();
}

function majBoutonImport() {
  const n = importEnCours.choix.size;
  importBouton.textContent = n ? `Ajouter ${n} opération${n > 1 ? 's' : ''}` : 'Rien à ajouter';
  importBouton.disabled = !n;
}

document.getElementById('import-tbody').addEventListener('change', (e) => {
  const i = Number(e.target.dataset.op);
  if (e.target.checked) importEnCours.choix.add(i); else importEnCours.choix.delete(i);
  majBoutonImport();
});
document.getElementById('import-isin').addEventListener('change', (e) => {
  e.target.value = e.target.value.trim().toUpperCase();
  importEnCours.tickers[e.target.dataset.isin] = e.target.value;
  preparerImport();
});

importBouton.addEventListener('click', async () => {
  if (journal.occupe) return;
  const { lignes, choix, tickers } = importEnCours;
  journal.occupe = importBouton.disabled = true;
  let res;
  try {
    res = await window.pywebview.api.save_import(lignes.filter((_, i) => choix.has(i)).map(r => r.ligne), tickers);
  } catch (err) {
    console.error('[Import]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  journal.occupe = false;
  if (res.success) {
    journal = { ...journal, ...res.journal, enAttente: false };
    importEl.close();
    renderJournal();
    badgeJournal(`✓ ${choix.size} opération${choix.size > 1 ? 's ajoutées' : ' ajoutée'}`, true);
    return;
  }
  if (res.conflit) {
    await chargerJournal();
    await preparerImport();
    erreurImport(`Rien n’a été ajouté : ${res.error} L’aperçu a été mis à jour, vérifiez-le puis recommencez.`);
    return;
  }
  erreurImport(`Rien n’a été ajouté. ${res.error || ''}`);
  majBoutonImport();
});
document.getElementById('import-annuler').addEventListener('click', () => importEl.close());
elJournal('importer').addEventListener('click', ouvrirImport);
