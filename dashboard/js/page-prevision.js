// --- PAGE PRÉVISION (macro : macro.js ; Monte Carlo : monte-carlo.js) : ordres du plan, avis par ligne, calendrier et bilan (calculs : previsions.py) ---
// Deux JSON entrent par la même fenêtre : le document des thèses (seuils, calendrier) et l'avis hebdomadaire d'une IA.
let previsions = null;
const prevEl = id => document.getElementById(`prev-${id}`);
const THESES_AVIS = {
  intacte: ['Intacte', 'pill-neutral'],
  fragilisee: ['Fragilisée', 'pill-amber'],
  invalidee: ['Invalidée', 'pill-fort']
};
// Texte écrit à la main ou par une IA : dates AAAA-MM-JJ lisibles, signe moins et espaces insécables
const texteLibre = s => escapeHtml(typographie(s).replace(/\b(\d{4})-(\d\d)-(\d\d)\b/g, '$3/$2/$1'));
const lienFiche = (ticker, nom) => lignesDuRapport().some(l => l.ticker === ticker)
  ? `<button type="button" class="lien-fiche" data-fiche="${escapeHtml(ticker)}" aria-label="Ouvrir la fiche de ${escapeHtml(nom)}">${escapeHtml(nom)}</button>`
  : escapeHtml(nom);
// Rien à montrer : la carte intérieure disparaît, l'en-tête du bloc dit quoi faire
const masquerCorps = (id, vide) => { prevEl(id).closest('.panel-corps').hidden = vide; };
const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? 's' : ''}`;
const dansJours = j => (j === 0 ? 'aujourd’hui' : j === 1 ? 'demain' : j <= 60 ? `dans ${j} jours` : `dans ${Math.round(j / 30.4)} mois`);

// `siNouveau` : ne redessine que si l'avis a changé (un bloc déplié se refermerait sinon)
async function chargerPrevisions(siNouveau = false) {
  if (!window.pywebview?.api?.get_previsions) return;
  try {
    const recu = await window.pywebview.api.get_previsions(), depot = recu.depot;
    const cle = p => p && JSON.stringify([p.prevision, p.erreurs, (p.depot || {}).erreur]);
    if (siNouveau && cle(recu) === cle(previsions)) return;
    previsions = recu;
    renderPrevisions();
    if (depot && depot.importes.length) badgePrevision(`✓ Avis du ${fmtJour(depot.importes[depot.importes.length - 1])} reçu`);
  } catch (err) {
    console.error('[Prévision]', err);
    messagePrevisions([ERREUR_INTERNE]);
  }
}

// Un avis peut être déposé pendant que l'application est ouverte : elle le cherche quand on y revient, une fois par minute au plus
let dernierDepot = Date.now();
window.addEventListener('focus', () => {
  if (!appState.data || Date.now() - dernierDepot < 60000) return;
  dernierDepot = Date.now();
  chargerPrevisions(true);
});

function messagePrevisions(erreurs) {
  prevEl('erreur').textContent = erreurs.join(' ');
  prevEl('erreur').classList.toggle('visible', erreurs.length > 0);
}

function renderPrevisions() {
  messagePrevisions([...previsions.erreurs, (previsions.depot || {}).erreur].filter(Boolean));
  renderOrdresPlan();
  renderAvis();
  renderCalendrier();
  renderBilan();
  renderChat();  // ordres atteints et thèses fragilisées
}

// Chance de toucher un seuil : jamais « 0 % » ni « 100 % », que des tirages ne peuvent pas établir
const fmtChance = v => !isNum(v) ? '—' : v < 1 ? `<\u00a01\u00a0%` : v > 99 ? `>\u00a099\u00a0%` : fmtPct(v, 0);
const MOIS_CHANCES = ['1', '3', '6'];
// Seuls les ordres actés ont une distance ; les propositions restent du texte
function renderOrdresPlan() {
  const t = previsions.theses, ordres = t ? t.ordres : [];
  prevEl('ordres-note').textContent = t
    ? `Seuils actés dans votre document de thèses${t.version ? ` du ${fmtJour(t.version)}` : ''}, comparés au cours du rapport. L’application ne passe aucun ordre.`
    : 'Importez votre document de thèses (JSON) pour suivre vos seuils ici.';
  prevEl('avertissements').innerHTML = (t ? t.avertissements : []).map(a => `<p>${texteLibre(a)}</p>`).join('');
  prevEl('avertissements').classList.toggle('visible', !!t && t.avertissements.length > 0);
  masquerCorps('ordres', !t);
  prevEl('ordres-zone').hidden = !ordres.length;
  prevEl('ordres-vide').hidden = !t || ordres.length > 0;
  redessinerAvecFocus(prevEl('ordres'), `<thead><tr><th>Ligne</th><th>Ordre</th><th>Seuil</th><th>Cours</th><th>Écart à parcourir</th>${MOIS_CHANCES.map(m => `<th title="Part des trajectoires simulées où une clôture touche le seuil, sans supposer de hausse ni de baisse">Touché en ${m} mois</th>`).join('')}<th>Conditions</th></tr></thead><tbody>` + ordres.map(o => {
    const quantite = isNum(o.quantite) ? fmtQuantite(o.quantite) : (o.quantite ? escapeHtml(o.quantite) : '—');
    const ecart = o.declenche ? '<span class="pill-badge pill-fort">Seuil atteint</span>' : fmtPctSigne(o.distance_pct);
    const details = [o.contraintes, o.destination && `Destination : ${o.destination}`].filter(Boolean).map(x => `<p>${texteLibre(x)}</p>`).join('')
      + (o.ecart_quantite ? `<p class="val-ecart">Le document compte ${fmtQuantite(o.ecart_quantite[0])} titres, le rapport ${fmtQuantite(o.ecart_quantite[1])}.</p>` : '')
      + (o.cours === null ? '<p class="val-ecart">Ligne absente du rapport, ou sans cours.</p>' : '');
    return `<tr><td>${lienFiche(o.ticker, o.nom)}<small class="cell-mono">${escapeHtml(o.ticker)}</small></td>
      <td>${o.sens === 'vente' ? 'Vendre' : 'Acheter'} ${quantite}</td><td class="cell-mono">${o.sens === 'vente' ? '≥' : '≤'} ${formatPrix(o.seuil)}</td>
      <td class="cell-mono">${formatPrix(o.cours)}</td><td class="cell-mono">${ecart}</td>${MOIS_CHANCES.map(m => `<td class="cell-mono">${escapeHtml(fmtChance((o.chances || {})[m]))}</td>`).join('')}
      <td class="prev-texte">${details || '—'}</td></tr>`;
  }).join('') + '</tbody>');
  prevEl('chances-note').hidden = !ordres.some(o => o.chances);
  const propositions = t ? t.propositions : [];
  prevEl('propositions').hidden = !propositions.length;
  prevEl('propositions-titre').textContent = `${pluriel(propositions.length, 'proposition')} à trancher : sans valeur tant que vous ne les avez pas validées`;
  prevEl('propositions-liste').innerHTML = propositions.map(p => `<li><strong>${escapeHtml(shortenTickers(p.tickers).join(', '))}</strong> ${texteLibre([p.vente, p.rachat && `Rachat : ${p.rachat}`].filter(Boolean).join(' · '))}
      ${p.question ? `<small>${texteLibre(p.question)}</small>` : ''}</li>`).join('');
}

function renderAvis() {
  const p = previsions.prevision;
  prevEl('avis-note').textContent = p
    ? `Avis du ${fmtJour(p.date)}${p.age_jours > 8 ? `, il y a ${p.age_jours} jours` : ''}. Une opinion de l’IA, pas un calcul : voir son bilan plus bas.`
    : 'Aucun avis enregistré. Copiez la consigne, donnez-la à l’IA de votre choix avec votre rapport, puis collez sa réponse.';
  prevEl('synthese').textContent = p && p.synthese ? typographie(p.synthese) : '';
  prevEl('synthese').hidden = !(p && p.synthese);
  const lignes = previsions.lignes;
  prevEl('avis-zone').hidden = !lignes.some(l => l.avis || l.fiche);
  masquerCorps('avis', prevEl('avis-zone').hidden);
  redessinerAvecFocus(prevEl('avis'), `<thead><tr><th>Ligne</th><th>Thèse</th><th title="Dividendes compris">Battre le MSCI World</th><th>Raison</th></tr></thead><tbody>` + lignes.map(l => {
    const a = l.avis, [nom, classe] = a ? THESES_AVIS[a.these] : ['—', ''], f = l.fiche;
    const champs = f ? [['Thèse', f.these], ['Horizon', f.horizon], ['Sortie', f.discipline_sortie], ['Invalidation', f.invalidation], ['Signal d’alerte', f.signal_alerte]].filter(c => c[1]) : [];
    if (a && a.invalidation) champs.push(['Selon l’avis, changerait si', a.invalidation]);
    return `<tr><td>${lienFiche(l.ticker, l.nom)}<small>${escapeHtml(l.ticker)}${l.detenue ? '' : ', hors du rapport'}</small></td>
      <td>${a ? `<span class="pill-badge ${classe}">${nom}</span>` : '—'}</td>
      <td class="cell-mono">${a ? `${fmtPct(a.proba_battre_indice_pct, 0)}<small>à ${a.horizon_jours} jours</small>` : '—'}</td>
      <td class="prev-texte">${a ? `<p>${texteLibre(a.raison)}</p>` : ''}${champs.length ? `<details><summary aria-label="Thèse et conditions de ${escapeHtml(l.nom)}">Thèse et conditions</summary>
        <dl>${champs.map(([k, v]) => `<dt>${k}</dt><dd>${texteLibre(v)}</dd>`).join('')}</dl></details>` : (a ? '' : '—')}</td></tr>`;
  }).join('') + '</tbody>');
}

const MAX_EVENEMENTS = 8;
function renderCalendrier(tout = false) {
  const evenements = previsions.calendrier, n = tout ? evenements.length : MAX_EVENEMENTS;
  const noms = new Map(lignesDuRapport().map(l => [l.ticker, l.nom]));
  redessinerAvecFocus(prevEl('calendrier'), !evenements.length ? '<p class="accueil-vide">Aucune date à venir dans vos thèses ni dans le dernier avis.</p>'
    : evenements.slice(0, n).map(e => `<div class="prev-date"><div><strong>${/^\d{4}-\d\d-\d\d$/.test(e.date || '') ? fmtJour(e.date) : texteLibre(e.date || 'Date inconnue')}</strong>
        <small>${isNum(e.jours) ? dansJours(e.jours) : 'date à préciser'}</small></div>
      <div>${texteLibre(e.nom)}<small>${[e.tickers.map(t => escapeHtml(noms.get(t) || t)).join(', '), e.detail && texteLibre(e.detail), e.fiabilite && texteLibre(e.fiabilite), e.source === 'avis' && 'selon l’avis de l’IA'].filter(Boolean).join(' · ')}</small></div></div>`).join('')
      + (evenements.length > n ? `<button type="button" class="btn-table-action" id="prev-calendrier-tout">Voir les ${evenements.length - n} autres dates</button>` : ''));
}

const VERDICTS_AVIS = {
  mieux: 'Pour l’instant, mieux que pile ou face. À confirmer dans la durée.',
  pas_mieux: 'Pas mieux que pile ou face : ces avis n’ont pas aidé à choisir.'
};
function renderBilan() {
  const b = previsions.bilan;
  const ligne = (nom, valeur, aide) => `<div class="ligne-chiffre" title="${escapeHtml(aide)}"><span>${nom}</span><span>${valeur}</span></div>`;
  prevEl('bilan-note').textContent = b.mesures
    ? (b.verdict ? VERDICTS_AVIS[b.verdict] : `Trop tôt pour conclure : ${pluriel(b.periodes, 'période')} sans chevauchement sur ${b.periodes_min} nécessaires.`)
    : (b.en_cours ? `Premier résultat après le ${fmtJour(b.prochaine_echeance)}, au premier rapport qui suit.` : 'Il commencera avec votre premier avis.');
  masquerCorps('bilan', !(b.mesures || b.en_cours || b.non_mesurables));
  prevEl('bilan').innerHTML = (b.mesures ? ligne('Avis mesurés', b.mesures, 'Avis arrivés à échéance, comparés au réel')
      + ligne('Bon côté choisi', `${b.justes} sur ${b.tranches}`, 'Plus de 50 % et la ligne a battu l’indice, ou moins de 50 % et elle ne l’a pas battu. Les avis à 50 % ne comptent pas.')
      + ligne('Erreur moyenne', `${fmtNum(b.brier, 3)}, contre ${fmtNum(b.reference, 2)} à pile ou face`, 'Score de Brier : 0 est parfait, 0,25 revient à toujours répondre 50 %. Plus bas est meilleur.') : '')
    + (b.en_cours ? ligne('En attente d’échéance', b.en_cours, 'Avis dont l’horizon n’est pas encore atteint') : '')
    + (b.non_mesurables ? ligne('Non mesurables', b.non_mesurables, 'Ligne vendue avant l’échéance, ou cours manquant') : '');
  prevEl('bilan-detail').hidden = !b.detail.length;
  prevEl('bilan-table').innerHTML = '<thead><tr><th>Avis du</th><th>Ligne</th><th>Probabilité</th><th>Ligne, réel</th><th>Indice, réel</th></tr></thead><tbody>' + b.detail.map(m => `
    <tr><td class="cell-mono">${fmtJour(m.date)}</td><td>${escapeHtml(m.nom)}</td><td class="cell-mono">${fmtPct(m.proba, 0)}</td>
      <td class="cell-mono">${fmtGain(m.ligne_pct, v => fmtPct(v))}</td><td class="cell-mono">${fmtGain(m.indice_pct, v => fmtPct(v))}</td></tr>`).join('') + '</tbody>';
}

document.getElementById('page-prevision').addEventListener('click', (e) => {
  const fiche = e.target.closest('[data-fiche]');
  if (fiche) ouvrirFiche(fiche.dataset.fiche);
  if (e.target.closest('#prev-calendrier-tout')) renderCalendrier(true);
});

// --- Fenêtre d'ajout : coller ou choisir un fichier, aperçu, puis confirmation ---
const ajoutEl = document.getElementById('ajout'), ajoutTexte = document.getElementById('ajout-texte'), ajoutBouton = document.getElementById('ajout-enregistrer');
let ajoutSeq = 0, ajoutMinuteur = null;

function messageAjout(id, textes) {
  const el = document.getElementById(id);
  el.innerHTML = textes.map(t => `<p>${texteLibre(t)}</p>`).join('');
  el.classList.toggle('visible', textes.length > 0);
}

function resumeAjout(res) {
  const r = res.resume;
  if (!res.success || !r) return '';
  if (res.type === 'theses') {
    return `Document de thèses${r.version ? ` du ${fmtJour(r.version)}` : ''} : ${pluriel(r.positions, 'ligne')}, ${pluriel(r.ordres, 'ordre')} à seuil, ${pluriel(r.propositions, 'proposition')} non validée${r.propositions > 1 ? 's' : ''}, ${pluriel(r.evenements, 'date')}. `
      + (r.remplace ? 'Il remplacera le précédent, copié dans sauvegardes/.' : 'Il sera gardé tel quel.');
  }
  return `Avis du ${fmtJour(r.date)} : ${pluriel(r.lignes.length, 'ligne')}, ${pluriel(r.evenements.length, 'événement')}. `
    + r.lignes.map(l => `${l.ticker} ${fmtPct(l.proba_battre_indice_pct, 0)}${l.these === 'intacte' ? '' : ` (${THESES_AVIS[l.these][0].toLowerCase()})`}`).join(', ')
    + '. Une fois enregistré, il ne pourra plus être modifié.';
}

// `ajoutSeq` : une réponse devenue inutile (texte modifié depuis) est ignorée
async function verifierAjout() {
  clearTimeout(ajoutMinuteur);
  const seq = ++ajoutSeq, texte = ajoutTexte.value;
  ajoutBouton.disabled = true;
  let res = { success: false, erreurs: [], avertissements: [] };
  if (texte.trim()) {
    try {
      res = await window.pywebview.api.check_prevision(texte);
    } catch (err) {
      console.error('[Prévision]', err);
      res = { success: false, erreurs: [ERREUR_INTERNE], avertissements: [] };
    }
  }
  if (seq !== ajoutSeq) return;
  messageAjout('ajout-erreur', res.erreurs.slice(0, 6).concat(res.erreurs.length > 6 ? [`Et ${res.erreurs.length - 6} autres erreurs.`] : []));
  messageAjout('ajout-avertissements', res.avertissements);
  document.getElementById('ajout-resume').textContent = resumeAjout(res);
  ajoutBouton.disabled = !res.success;
}

prevEl('ajouter').addEventListener('click', () => {
  ajoutTexte.value = '';
  verifierAjout();
  ajoutEl.showModal();
  ajoutTexte.focus();
});
ajoutTexte.addEventListener('input', () => {
  ajoutSeq++;
  ajoutBouton.disabled = true;
  clearTimeout(ajoutMinuteur);
  ajoutMinuteur = setTimeout(verifierAjout, 300);
});
document.getElementById('ajout-fichier').addEventListener('click', async (e) => {
  const bouton = e.currentTarget;
  bouton.disabled = true;  // une seule boîte de dialogue à la fois
  try {
    const res = await window.pywebview.api.open_prevision();
    if (res.success) {
      ajoutTexte.value = res.texte;
      await verifierAjout();
    } else if (!res.annule) messageAjout('ajout-erreur', [res.error]);
  } catch (err) {
    console.error('[Prévision]', err);
    messageAjout('ajout-erreur', [ERREUR_INTERNE]);
  } finally {
    bouton.disabled = false;
  }
});
ajoutBouton.addEventListener('click', async () => {
  ajoutBouton.disabled = ajoutTexte.disabled = true;
  let res;
  try {
    res = await window.pywebview.api.save_prevision(ajoutTexte.value);
  } catch (err) {
    console.error('[Prévision]', err);
    res = { success: false, error: ERREUR_INTERNE };
  }
  ajoutTexte.disabled = false;
  if (!res.success) {
    messageAjout('ajout-erreur', [`Rien n’a été enregistré. ${res.error}`]);
    return;
  }
  previsions = res.etat;
  ajoutEl.close();
  renderPrevisions();
  badgePrevision(res.type === 'theses' ? '✓ Thèses enregistrées' : '✓ Avis enregistré');
});
document.getElementById('ajout-annuler').addEventListener('click', () => ajoutEl.close());

function badgePrevision(texte) {
  const badge = prevEl('badge');
  badge.textContent = texte;
  badge.hidden = false;
  clearTimeout(badgePrevision.minuteur);
  badgePrevision.minuteur = setTimeout(() => { badge.hidden = true; }, 4000);
}

prevEl('consigne').addEventListener('click', async () => {
  try {
    const res = await window.pywebview.api.copy_forecast_prompt();
    if (res.success) badgePrevision('✓ Consigne copiée'); else messagePrevisions([res.error]);
  } catch (err) {
    console.error('[Prévision]', err);
    messagePrevisions([ERREUR_INTERNE]);
  }
});
