// --- ALERTES EN MESSAGES (cloche du dock) : seuils du rapport (alertes.py), ordres du plan et avis hebdomadaire de l'IA (previsions.py) ---
// Rien n'est calculé ni écrit ici : chaque message reprend une donnée déjà affichée dans une page, et y mène.
const chatEl = document.getElementById('chat'), chatBouton = document.getElementById('dock-alertes');
const GROUPES_ALERTE = [
  ['Répartition', ['core', 'cible', 'liquidites'], 'la répartition'],
  ['Moyenne mobile (MM50)', ['surchauffe'], 'les MM50'],
  ['Autres seuils', ['perte', 'volatilite', 'redondance'], 'les autres seuils']
];
let chatActions = [];  // ce qu'ouvre chaque ligne cliquable, d'après son numéro data-chat

function chatLigne(classe, etiquette, texte, detail, action) {
  chatActions.push(action);
  return `<button type="button" class="chat-ligne" data-chat="${chatActions.length - 1}"><span class="pill-badge ${classe}">${escapeHtml(etiquette)}</span>
    <span>${texte}${detail ? `<small>${detail}</small>` : ''}</span></button>`;
}
const chatBulle = (titre, contenu) => `<div class="chat-bulle">${titre ? `<h3>${escapeHtml(titre)}</h3>` : ''}${contenu}</div>`;
const chatMessage = (auteur, quand, bulles) => `<div><p class="chat-auteur"><strong>${escapeHtml(auteur)}</strong>${quand ? ` · ${escapeHtml(quand)}` : ''}</p>${bulles.join('')}</div>`;
const versBloc = fragment => () => { const b = blockByTitle(fragment); if (b) goToResult({ tab: b.tab, block: b.target }); };

function chatPlan(theses) {
  if (!theses) return [chatBulle('Votre plan', 'Aucun document de thèses importé : je ne peux pas vous dire quoi vendre ou acheter. Il s’ajoute dans la page Prévision.')];
  const atteints = theses.ordres.filter(o => o.declenche), attente = theses.ordres.find(o => o.declenche === false);
  if (atteints.length) return [chatBulle('Seuil atteint dans votre plan', atteints.map(o => {
    const quantite = isNum(o.quantite) ? fmtQuantite(o.quantite) : (o.quantite || '');
    return chatLigne('pill-fort', o.sens === 'vente' ? 'Vendre' : 'Acheter', escapeHtml(typographie(`${quantite} ${o.nom}`.trim())),
      `Cours ${formatPrix(o.cours)}, seuil ${formatPrix(o.seuil)}${o.contraintes ? `. ${texteLibre(o.contraintes)}` : ''}`, versBloc('ordres du plan'));
  }).join(''))];
  return [chatBulle('Votre plan', `Aucun ordre à passer.${attente ? ` Le plus proche : ${attente.sens === 'vente' ? 'vendre' : 'acheter'} ${escapeHtml(attente.nom)} à ${formatPrix(attente.seuil)}, soit ${fmtPctSigne(attente.distance_pct)} à parcourir.` : ''}`)];
}

function chatAvis(p) {
  const refus = (p.depot || {}).erreur;
  if (refus) return [chatBulle('Avis refusé', texteLibre(refus)), ...chatAvis({ ...p, depot: null })];
  if (!p.prevision) return [chatBulle('', 'Aucun avis pour l’instant. Ajoutez-en un depuis la page Prévision (facultatif).')];
  const touchees = thesesTouchees(p);
  return [p.prevision.synthese && chatBulle('', texteLibre(p.prevision.synthese)),
    touchees.length ? chatBulle('Thèses à revoir', touchees.map(l => chatLigne(THESES_AVIS[l.avis.these][1], THESES_AVIS[l.avis.these][0], escapeHtml(l.nom), texteLibre(l.avis.raison),
      () => (l.detenue ? ouvrirFiche(l.ticker) : versBloc('avis par ligne')()))).join('')) : chatBulle('', 'Aucune thèse fragilisée ni invalidée.')].filter(Boolean);
}
const thesesTouchees = p => p.lignes.filter(l => l.detenue && l.avis && l.avis.these !== 'intacte').sort((a, b) => (b.avis.these === 'invalidee') - (a.avis.these === 'invalidee'));

function renderChat() {
  const alertes = (appState.derived || {}).alertes, p = previsions, connues = Array.isArray(alertes);
  const nombre = connues ? alertes.length + (p ? thesesTouchees(p).length + (p.theses ? p.theses.ordres.filter(o => o.declenche).length : 0) : 0) : null;
  document.getElementById('dock-alertes-nombre').textContent = nombre ?? '—';
  chatBouton.classList.toggle('en-alerte', nombre > 0);
  chatBouton.setAttribute('aria-label', nombre === null ? 'Alertes indisponibles' : `Alertes : ${nombre || 'aucune'}`);

  chatActions = [];
  const d = appState.data, moment = d && (d.genere_le || d.date), groupes = [], calmes = [];
  document.getElementById('chat-date').textContent = moment ? `D’après le rapport du ${fmtMoment(moment)}` : 'Aucun rapport';
  if (connues) GROUPES_ALERTE.forEach(([titre, types, calme]) => {
    const liste = alertes.filter(a => types.includes(a.type));
    if (!liste.length) { calmes.push(calme); return; }
    groupes.push(chatBulle(titre, liste.map(a => chatLigne(a.gravite === 'haute' ? 'pill-fort' : 'pill-amber', a.gravite === 'haute' ? 'Haute' : 'Moyenne',
      escapeHtml(typographie(a.message)), '', () => ouvrirAlerte(a))).join('')));
  });
  if (calmes.length) groupes.push(chatBulle('', `Rien à signaler sur ${calmes.join(', ').replace(/, ([^,]*)$/, ' et $1')}.`));
  const zone = document.getElementById('chat-messages');
  const age = p && p.prevision && p.prevision.age_jours;
  const auteur = ['Terminal Quant', 'calculé sur vos chiffres'];
  redessinerAvecFocus(zone, [
    p ? chatMessage(...auteur, chatPlan(p.theses)) : '',
    p ? chatMessage('Avis de l’IA', p.prevision ? `avis du ${fmtJour(p.prevision.date)}${age > 8 ? `, il y a ${age} jours` : ''}` : '', chatAvis(p)) : '',
    chatMessage(...auteur, connues ? groupes : [chatBulle('', 'Alertes indisponibles : aucune position dans le rapport.')])
  ].join(''));
}

function ouvrirChat(ouvrir, rendreFocus = true) {
  chatEl.hidden = !ouvrir;
  chatBouton.setAttribute('aria-expanded', String(ouvrir));
  if (ouvrir) document.getElementById('chat-titre').focus();
  else if (rendreFocus) chatBouton.focus();
}
chatBouton.addEventListener('click', () => ouvrirChat(chatEl.hidden));
document.getElementById('chat-fermer').addEventListener('click', () => ouvrirChat(false));
chatEl.addEventListener('keydown', (e) => { if (e.key === 'Escape') ouvrirChat(false); });
document.getElementById('chat-messages').addEventListener('click', (e) => {
  const ligne = e.target.closest('[data-chat]');
  if (!ligne) return;
  ouvrirChat(false);  // le focus revient à la cloche ; la fiche l'y rendra en se fermant
  chatActions[Number(ligne.dataset.chat)]();
});
document.addEventListener('pointerdown', (e) => {
  if (!chatEl.hidden && !chatEl.contains(e.target) && !chatBouton.contains(e.target)) ouvrirChat(false, false);
});
