// --- FICHE D'UNE LIGNE : cours, position, risque, dépêches et notes, dans un <dialog> ouvert depuis le tableau, ⌘K ou une alerte ---
// Le <dialog> gère Échap, garde le focus à l'intérieur et le rend à l'élément qui l'a ouvert.
const ficheEl = document.getElementById('fiche'), ficheForm = document.getElementById('fiche-notes');
const NOTES_CHAMPS = { these: 'fiche-these', condition_sortie: 'fiche-sortie', date_revision: 'fiche-revision' };
// ticker affiché ; `connue` : note du fichier au moment où le formulaire a été rempli, `pret` : formulaire modifiable
const ficheState = { ticker: null, connue: null, pret: false };
let ficheChart = null;
appState.notes = {};  // ticker → note, y compris celles des lignes vendues

const ligneFiche = () => lignesDuRapport().find(l => l.ticker === ficheState.ticker) || null;
// Lignes absentes du rapport qui ont une note (vendues, le plus souvent)
const notesSansLigne = () => {
  const presentes = new Set(lignesDuRapport().map(l => l.ticker));
  return Object.entries(appState.notes).filter(([t]) => !presentes.has(t)).map(([ticker, n]) => ({ ticker, nom: n.nom || ticker }));
};

function ouvrirFiche(ticker) {
  if (ficheEl.open && !fermerFiche()) return;
  Object.assign(ficheState, { ticker, connue: null, pret: false });
  ficheEl.showModal();
  const corps = ficheEl.querySelector('.fiche-corps');
  corps.focus();  // les flèches font défiler la fiche ; Tab passe au bouton « Fermer »
  corps.scrollTop = 0;
  rafraichirFiche();
  if (ligneFiche() && !ligneFiche().liquidites && !newsState.charge) loadNews(false);
  chargerNotesFiche();
}

// Faux si l'utilisateur préfère garder la fiche ouverte pour enregistrer sa saisie
function fermerFiche() {
  if (notesModifiees() && !confirm('Fermer sans enregistrer les notes modifiées ?')) return false;
  ficheEl.close();
  nettoyerFiche();
  return true;
}
function nettoyerFiche() {
  ficheState.ticker = null;
  ficheState.pret = false;
  if (ficheChart) { ficheChart.destroy(); ficheChart = null; }
}
ficheEl.addEventListener('cancel', (e) => { e.preventDefault(); fermerFiche(); });  // touche Échap
ficheEl.addEventListener('mousedown', (e) => { if (e.target === ficheEl) fermerFiche(); });  // clic à côté de la fiche
// Fermeture décidée par le navigateur (Échap répété). L'événement arrive en différé : une autre fiche a pu être ouverte depuis
ficheEl.addEventListener('close', () => { if (!ficheEl.open) nettoyerFiche(); });
document.getElementById('fiche-fermer').addEventListener('click', fermerFiche);

// Tout sauf les notes, dont la saisie en cours ne doit pas être perdue ; rappelée si le rapport est actualisé entre-temps
function rafraichirFiche() {
  if (!ficheEl.open) return;
  const l = ligneFiche(), note = appState.notes[ficheState.ticker] || {};
  const montrer = (id, visible) => { document.getElementById(id).hidden = !visible; };
  document.getElementById('fiche-titre').textContent = l ? l.nom : (note.nom || ficheState.ticker);
  document.getElementById('fiche-identite').innerHTML = `<span class="cell-mono">${escapeHtml(ficheState.ticker)}</span>`
    + (l ? `<span class="pill-badge pill-neutral">${escapeHtml(libelleClasse(l.type))}</span><span>${escapeHtml([l.secteur, l.zone_geo].filter(Boolean).map(libelleClasse).join(' · '))}</span>` : '');
  montrer('fiche-absente', !l);
  montrer('fiche-position', !!l);
  montrer('fiche-lots', !!l && l.lots > 1);
  ['fiche-cours', 'fiche-risque', 'fiche-depeches'].forEach(id => montrer(id, !!l && !l.liquidites));
  if (!l) return;
  renderFichePosition(l);
  renderFicheLots(l);
  if (l.liquidites) return;
  renderFicheCours(l);
  renderFicheRisque(l);
  renderFicheActualites();
}

// Lignes « libellé : valeur » ; la valeur est du HTML déjà échappé, l'aide un complément discret
const rangeesFiche = rangees => rangees.map(([nom, valeur, aide]) => `<div><dt>${escapeHtml(nom)}</dt><dd><span class="cell-mono">${valeur}</span>${aide ? `<small>${escapeHtml(aide)}</small>` : ''}</dd></div>`).join('');

function renderFichePosition(l) {
  const d = (((appState.data || {}).dividendes || {}).lignes || []).find(x => x.ticker === l.ticker) || {};
  const manquants = l.lots_sans_prix, partiel = manquants && l.lots > manquants ? `hors ${manquants} lot${manquants > 1 ? 's' : ''} sans prix d’achat` : '';
  const dividendes = d.statut === 'verse'
    ? [`${formatEuro(d.revenu_annuel_eur, 0)} par an`, `rendement ${fmtPct(d.rendement_courant_pct, 2)}, sur coût ${fmtPct(d.yoc_pct, 2)}`]
    : (d.statut === 'aucun' ? ['aucun', 'pas de versement sur 12 mois'] : ['—', 'montant indisponible']);
  document.getElementById('fiche-position-liste').innerHTML = rangeesFiche(l.liquidites ? [
    ['Solde', formatEuro(l.valeur)],
    ['Poids', fmtPct(l.poids_pct, 1), 'de la valeur totale']
  ] : [
    ['Quantité', fmtQuantite(l.quantite)],
    [l.lots > 1 ? 'Prix d’achat moyen' : 'Prix d’achat', formatPrix(l.prix_achat), manquants ? (l.lots > 1 ? `absent pour ${manquants} lot${manquants > 1 ? 's' : ''} sur ${l.lots}` : 'absent de positions.csv') : ''],
    ['Prix actuel', formatPrix(l.prix_actuel), l.date_cours ? `cours du ${l.date_cours.split('-').reverse().join('/')}` : ''],
    ['Valeur', formatEuro(l.valeur)],
    ['Poids', fmtPct(l.poids_pct, 1), 'de la valeur totale'],
    ['Plus-value', fmtGain(l.plus_value, v => formatEuro(v)), partiel],
    ['Performance', fmtGain(l.performance_pct, v => fmtPct(v, 2)), partiel],
    ['Dividendes', ...dividendes]
  ]);
}

function renderFicheLots(l) {
  document.getElementById('fiche-lots-titre').textContent = l.liquidites ? 'Détail des comptes' : 'Détail des lots';
  document.getElementById('fiche-lots-table').innerHTML = l.liquidites
    ? `<thead><tr><th>Compte</th><th>Solde</th></tr></thead><tbody>${l.detail_lots.map(x => `<tr><td>${escapeHtml(x.nom)}</td><td class="cell-mono">${formatEuro(x.valeur)}</td></tr>`).join('')}</tbody>`
    : `<thead><tr><th>Lot</th><th>Quantité</th><th>Prix d’achat</th><th>Valeur</th><th>Plus-value</th><th>Performance</th></tr></thead><tbody>${l.detail_lots.map((x, i) => `<tr><td>${i + 1}</td>
      <td class="cell-mono">${fmtQuantite(x.quantite)}</td><td class="cell-mono">${formatPrix(x.prix_achat)}</td><td class="cell-mono">${formatEuro(x.valeur)}</td>
      <td class="cell-mono">${fmtGain(x.plus_value, v => formatEuro(v))}</td><td class="cell-mono">${fmtGain(x.performance_pct, v => fmtPct(v, 2))}</td></tr>`).join('')}</tbody>`;
}

function renderFicheRisque(l) {
  const { parts } = partsDuRisque(), bench = ((appState.data || {}).methodologie || {}).benchmark;
  const part = parts.get(l.ticker);
  // Le complément n'accompagne qu'une valeur connue
  const mesure = (nom, v, decimales, unite, aide) => [nom, fmtNum(v, decimales, unite), isNum(v) ? aide : ''];
  document.getElementById('fiche-risque-liste').innerHTML = rangeesFiche([
    mesure('Part du risque', part, 1, ' %', `de la volatilité du portefeuille, pour ${fmtPct(l.poids_pct, 1)} du poids`),
    mesure('Volatilité', l.volatilite_pct, 1, ' %', 'par an'),
    mesure('Bêta', l.beta, 2, '', bench ? `par rapport à ${bench}` : ''),
    mesure('Corrélation au marché', l.correlation, 2, '', bench ? `avec ${bench}` : ''),
    mesure('VaR historique 95 %', l.var95_pct, 2, ' %', `à 1 jour, soit ${formatEuro(isNum(l.valeur) ? l.valeur * l.var95_pct / 100 : null, 0)} sur cette ligne`),
    mesure('Baisse maximale', l.max_drawdown, 1, ' %', 'depuis un plus haut')
  ]);
  document.getElementById('fiche-correlees').innerHTML = l.correlees.length
    ? l.correlees.map(c => `<div class="corr-ligne"><span><b>${escapeHtml(c.ticker)}</b> <span class="corr-aide">${escapeHtml(c.nom)}</span></span>
        <div class="corr-barre"><span style="width:${Math.min(100, Math.abs(c.valeur) * 100)}%; background:var(${c.valeur >= 0 ? '--c-corr-pos' : '--c-corr-neg'});"></span></div>
        <span class="corr-val">${fr(c.valeur, 2)}</span></div>`).join('')
    : '<p class="mc-note">Corrélations indisponibles : historique trop court, ou seule ligne cotée.</p>';
}

function renderFicheCours(l) {
  const c = l.courbe, note = document.getElementById('fiche-cours-note');
  if (ficheChart) { ficheChart.destroy(); ficheChart = null; }
  document.getElementById('fiche-cours-zone').hidden = !c;
  if (!c) {
    note.textContent = (appState.data || {}).cours ? 'Aucun historique de cours pour cette ligne.' : 'Ce rapport ne contient pas les cours. Utilisez « Actualiser le rapport ».';
    return;
  }
  const mm50 = c.mm50.some(isNum), achat = l.prix_achat, nomAchat = l.lots > 1 ? 'Prix d’achat moyen' : 'Prix d’achat';
  note.textContent = [
    'Cours de clôture en euros, ajustés des dividendes : les cours passés sont donc un peu plus bas que ceux affichés à l’époque.',
    mm50 ? '' : `MM50 indisponible : moins de 50 jours de cours (${c.cours.length}).`,
    isNum(achat) ? '' : 'Prix d’achat absent ou incomplet : non tracé.'
  ].filter(Boolean).join(' ');
  const couleur = couleurCourbe(l.performance_pct);  // verte ou rouge selon la performance depuis l'achat
  const series = [
    { nom: 'Cours', valeurs: c.cours, style: { borderColor: cv(couleur), backgroundColor: degrade(couleur), fill: 'start', borderWidth: 2, pointFinal: couleur } },
    ...(mm50 ? [{ nom: 'MM50', valeurs: c.mm50, style: { borderColor: cv('--c-bench-expo'), borderWidth: 1.6 } }] : []),
    ...(isNum(achat) ? [{ nom: nomAchat, valeurs: c.dates.map(() => achat), style: { borderColor: cv('--c-neutral'), borderWidth: 1.4, borderDash: [6, 5] } }] : [])
  ];
  document.getElementById('fiche-legende').innerHTML = series.map(s => `<div class="legend-item"><span class="dot" style="background:${s.style.borderColor};"></span>${escapeHtml(s.nom)}</div>`).join('');
  const axe = cv('--c-axe'), etendue = etendueJours(c.dates);
  const connus = c.cours.filter(isNum);
  decrireGraphique('ficheChart', `Cours de ${l.nom} : de ${formatPrix(connus[0])} le ${fmtJour(c.dates[0])} à ${formatPrix(connus[connus.length - 1])} le ${fmtJour(c.dates[c.dates.length - 1])}, entre ${formatPrix(Math.min(...connus))} et ${formatPrix(Math.max(...connus))}`);
  ficheChart = new Chart(document.getElementById('ficheChart').getContext('2d'), {
    type: 'line',
    data: { labels: c.dates, datasets: series.map(s => ({ label: s.nom, data: s.valeurs, pointRadius: 0, tension: 0, fill: false, ...s.style })) },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false, layout: { padding: { right: 10 } },
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { title: i => i.length ? fmtJour(c.dates[i[0].dataIndex]) : '',
          label: x => ` ${x.dataset.label} : ${formatPrix(x.parsed.y)}` } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: axe, maxTicksLimit: 7, maxRotation: 0, callback: (_v, i) => fmtDateAxe(c.dates[i], etendue) } },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: axe, callback: v => formatPrix(v) } }
      }
    }
  });
}

function renderFicheActualites() {
  if (!ficheEl.open || !ficheState.ticker) return;
  const items = newsState.items.filter(i => (i.tickers || []).includes(ficheState.ticker));
  const vide = newsState.enCours ? 'Chargement des titres…'
    : (newsState.erreurs.length && !newsState.items.length ? 'Impossible de récupérer les titres (connexion ou source indisponible).' : 'Aucune dépêche récente pour cette ligne.');
  document.getElementById('fiche-news').innerHTML = items.length ? items.map(htmlDepeche).join('') : `<p class="mc-note">${vide}</p>`;
}
document.getElementById('fiche-news').addEventListener('click', ouvrirDepeche);

// --- Notes (notes_positions.json) ---
async function chargerNotes() {
  if (!(window.pywebview && window.pywebview.api && window.pywebview.api.get_notes)) return 'Notes indisponibles.';
  try {
    const res = await window.pywebview.api.get_notes();
    appState.notes = res.notes || {};
    return res.error || null;
  } catch (err) {
    console.error('[Notes]', err);
    return 'Les notes n’ont pas pu être lues.';
  } finally {
    renderNotesSansLigne();
  }
}

// Sous le tableau des positions : seul endroit, avec ⌘K, où retrouver la note d'une ligne vendue
function renderNotesSansLigne() {
  const el = document.getElementById('alloc-notes-absentes'), absentes = notesSansLigne();
  el.hidden = !absentes.length;
  el.innerHTML = 'Notes de lignes absentes de ce rapport : ' + absentes.map(n => `<button type="button" class="lien-fiche" data-fiche="${escapeHtml(n.ticker)}">${escapeHtml(n.nom)} (${escapeHtml(n.ticker)})</button>`).join(', ');
}
document.getElementById('alloc-notes-absentes').addEventListener('click', (e) => {
  const b = e.target.closest('[data-fiche]');
  if (b) ouvrirFiche(b.dataset.fiche);
});

const saisieNotes = () => Object.fromEntries(Object.entries(NOTES_CHAMPS).map(([c, id]) => [c, document.getElementById(id).value.trim()]));
const notesModifiees = () => ficheState.pret && Object.entries(saisieNotes()).some(([c, v]) => v !== ((ficheState.connue || {})[c] || ''));

function etatNotes(message, classe = '') {
  const el = document.getElementById('fiche-notes-etat');
  el.textContent = message || '';
  el.className = `mc-note ${classe}`;
}
const modifieeLe = note => (note && note.modifie_le ? `Modifiée le ${fmtMoment(note.modifie_le)}.` : '');

// Relues à chaque ouverture : le fichier a pu être modifié ou réparé hors de l'application
async function chargerNotesFiche() {
  const ticker = ficheState.ticker, champs = document.getElementById('fiche-notes-champs');
  champs.disabled = true;
  ficheForm.reset();
  etatNotes('Chargement des notes…');
  const erreur = await chargerNotes();
  if (ficheState.ticker !== ticker) return;  // fiche fermée ou changée entre-temps
  if (erreur) { etatNotes(erreur, 'val-neg'); return; }  // champs bloqués : la saisie ne pourrait pas être enregistrée
  ficheState.connue = appState.notes[ticker] || null;
  Object.entries(NOTES_CHAMPS).forEach(([c, id]) => { document.getElementById(id).value = (ficheState.connue || {})[c] || ''; });
  champs.disabled = false;
  ficheState.pret = true;
  etatNotes(modifieeLe(ficheState.connue));
  if (!ligneFiche()) rafraichirFiche();  // le nom d'une ligne vendue vient de sa note
}

ficheForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const ticker = ficheState.ticker, champs = document.getElementById('fiche-notes-champs'), l = ligneFiche();
  if (champs.disabled) return;
  const saisie = saisieNotes();
  champs.disabled = true;  // la saisie ne doit pas changer pendant l'enregistrement
  etatNotes('Enregistrement…');
  let res;
  try {
    res = await window.pywebview.api.save_note(ticker, { nom: l ? l.nom : '', ...saisie }, ficheState.connue);
  } catch (err) {
    console.error('[Notes]', err);
    res = { success: false, error: 'Non enregistré : erreur interne. Réessayez.' };
  }
  if (res.notes) { appState.notes = res.notes; renderNotesSansLigne(); }
  if (ficheState.ticker !== ticker) return;
  champs.disabled = false;
  if (res.success || res.conflit) ficheState.connue = appState.notes[ticker] || null;
  if (res.success) {
    etatNotes(ficheState.connue ? `Enregistré. ${modifieeLe(ficheState.connue)}` : 'Enregistré : aucune note pour cette ligne.', 'val-pos');
  } else if (res.conflit) {
    const n = ficheState.connue || {};
    etatNotes(`${res.error} Version du fichier : thèse « ${n.these || '—'} », condition de sortie « ${n.condition_sortie || '—'} », révision ${n.date_revision || '—'}. Votre saisie est toujours là : « Enregistrer » remplacera cette version.`, 'val-neg');
  } else {
    etatNotes(res.error || 'Non enregistré.', 'val-neg');
  }
});
