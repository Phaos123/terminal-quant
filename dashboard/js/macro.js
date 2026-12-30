// --- INDICATEURS MACRO (page Prévision) : valeur actuelle dans chaque carte ; au clic, prévision et effet sur chaque ligne (macro.py) ---
// `force` est toujours l'effet d'une HAUSSE de l'indicateur ; pour une baisse, on l'inverse
const macroVue = { donnees: null, ouvert: null, sens: 1, relu: false, enCours: false, erreur: false };
const NIVEAUX_EFFET = { 2: 'Aide nettement', 1: 'Aide un peu', 0: 'Peu sensible', '-1': 'Freine un peu', '-2': 'Freine nettement' };
const classeEffet = f => (f > 0 ? 'pill-blue' : f === 0 ? 'pill-neutral' : f === -2 ? 'pill-fort' : 'pill-amber');
const valeurMacro = (i, v, d = i.decimales) => fmtNum(v, d, i.unite.replace(' ', '\u00a0'));
const ecartMacro = (i, v) => (i.relatif ? fmtPctSigne(v) : fmtPoints(v));
const _moisLong = new Intl.DateTimeFormat('fr-FR', { month: 'long', year: 'numeric' });
// « 2026-Q3 », « 2026-11 » ou « 2026-12-24 » : chaque indicateur a son rythme de publication
function periodeMacro(p) {
  const t = /^(\d{4})-Q([1-4])$/.exec(p);
  if (t) return `${t[2]}${t[2] === '1' ? 'er' : 'e'} trimestre ${t[1]}`;
  return /^\d{4}-\d\d$/.test(p) ? _moisLong.format(new Date(`${p}-15T12:00:00`)) : fmtJour(p);
}

function carteMacro(i) {
  const a = i.actuel, avant = a && a.precedent;
  return `<button type="button" class="macro-carte" data-macro="${i.id}" aria-expanded="${macroVue.ouvert === i.id}" aria-controls="macro-detail">
    <span class="mc-stat-title">${escapeHtml(i.nom)}</span>
    <span class="mc-stat-val">${a ? valeurMacro(i, a.valeur) : '—'}</span>
    <span class="macro-sous">${!a ? (macroVue.enCours ? 'lecture en cours…' : 'source sans réponse') : (a.depuis ? 'depuis le ' : '') + periodeMacro(a.periode)}</span>
    <span class="macro-sous">${avant ? `avant : ${valeurMacro(i, avant.valeur)}${a.depuis ? '' : ` (${periodeMacro(avant.periode)})`}` : ''}</span></button>`;
}

// Ni vert ni rouge : une hausse de l'inflation n'est pas un gain
function barreChance(titre, sous, part, tete) {
  return `<div class="macro-chance${tete ? ' tete' : ''}"><span class="mc-stat-title">${titre}</span><span class="mc-stat-val">${fmtPct(part, 0)}</span>
    <span class="macro-jauge" aria-hidden="true"><span style="width:${part}%"></span></span><span class="macro-sous">${sous}</span></div>`;
}

function previsionMacro(i) {
  const p = i.prevision, s = p.sondage, o = p.ocde, a = i.actuel, phrases = [];
  const marge = i.relatif ? fmtPct(p.marge, 0) : `${fr(p.marge, 2)}\u00a0point`;
  let html = `<h4>Prévision pour ${p.annee}${a ? `, par rapport aux ${valeurMacro(i, a.valeur)} actuels` : ''}</h4>`;
  if (s) {
    const tete = Math.max(s.baisse, s.stable, s.hausse), delta = i.relatif ? a.valeur * p.marge / 100 : p.marge, d = i.relatif ? Math.max(1, i.decimales) : 2;
    html += `<div class="macro-chances">${barreChance('Baisse', `sous ${valeurMacro(i, a.valeur - delta, d)}`, s.baisse, s.baisse === tete)}
      ${barreChance('Stable', `à ${marge} près`, s.stable, s.stable === tete)}${barreChance('Hausse', `au-dessus de ${valeurMacro(i, a.valeur + delta, d)}`, s.hausse, s.hausse === tete)}</div>`;
    const qui = `${s.n ? `${s.n} ` : ''}prévisionnistes interrogés par la ${s.source}`;
    phrases.push(s.type === 'experts' ? `<strong>Part des ${qui}</strong> (${periodeMacro(s.periode)}) qui prévoient chaque cas.`
      : `<strong>Probabilité moyenne donnée par les ${qui}</strong> (${periodeMacro(s.periode)}).`);
    if (isNum(s.moyenne)) phrases.push(`Leur prévision moyenne : ${valeurMacro(i, s.moyenne)}.`);
    phrases.push('Leurs réponses datent de ce trimestre-là : l’indicateur a pu bouger depuis.');
  } else if (a) phrases.push('Aucune enquête publique trouvée ne donne de probabilités pour cet indicateur, ou elle n’a pas répondu.');
  if (o) {
    const sens = { 1: ', donc en hausse', 0: ', donc à peu près stable', '-1': ', donc en baisse' }[o.sens] || '';
    phrases.push(`<strong>OCDE : ${valeurMacro(i, o.valeur)}</strong>${o.nom ? ` (${escapeHtml(o.nom)})` : ''}${sens}.`);
    if (isNum(o.revision)) phrases.push(Math.abs(o.revision) < 0.05 ? 'Inchangé depuis son édition précédente.' : `Révision de ${ecartMacro(i, o.revision)} depuis son édition précédente.`);
    if (o.note) phrases.push(escapeHtml(o.note));
  }
  return `${html}<p class="mc-note">${phrases.join(' ')}</p>`;
}

const chocMacro = (i, sens) => `${sens > 0 ? 'une hausse' : 'une baisse'} de ${i.relatif ? fmtPct(i.choc, 0) : `${fr(i.choc, 1)}\u00a0point`}`;
// Effet mesuré sur une valeur : jamais de chiffre quand le lien passé ne se distingue pas du hasard
const mesureMacro = (m, sens, valeur) => !m ? '—' : !m.net ? '<span class="macro-pas-net">pas de lien net</span>'
  : `${fmtGain(m.effet_pct * sens, v => fmtPct(v))}<small>${fmtGain(m.effet_pct * sens * valeur / 100, v => formatEuro(v, 0))}</small>`;

// Sens annoncé : « stable » seulement si plus de la moitié de l'enquête le dit, ou à défaut l'OCDE ; des avis partagés n'annoncent rien
function casPrevu(i) {
  const { sens, sondage } = i.prevision;
  return sens === 0 && sondage && sondage.stable <= 50 ? null : sens;
}
const NOMS_PAR_CAS = 4;
const nomsMacro = lignes => lignes.slice(0, NOMS_PAR_CAS).map(l => escapeHtml(l.nom)).join(', ')
  + (lignes.length > NOMS_PAR_CAS ? ` et ${lignes.length - NOMS_PAR_CAS} autre${lignes.length > NOMS_PAR_CAS + 1 ? 's' : ''}` : '');

// Une carte par cas, qui sert aussi à choisir le tableau du dessous
function carteCas(i, sens, titre) {
  const total = macroVue.donnees.total, p = i.portefeuille;
  const groupe = (test, classe, mot) => {
    const lignes = i.lignes.filter(test), part = lignes.reduce((s, l) => s + l.valeur, 0) / total * 100;
    return `<span class="macro-cas-groupe"><span class="pill-badge ${classe}">${mot}${lignes.length ? ` ${fmtPct(part, 0)} du portefeuille` : ''}</span><span>${lignes.length ? nomsMacro(lignes) : 'aucune ligne'}</span></span>`;
  };
  const contenu = sens === 0 ? '<span class="macro-cas-groupe"><span class="pill-badge pill-neutral">Rien de nouveau</span><span>Aucune ligne n’est aidée ni freinée de ce côté.</span></span>'
    : groupe(l => l.force * sens > 0, 'pill-blue', 'Aide') + groupe(l => l.force * sens < 0, 'pill-amber', 'Freine')
      + (isNum(i.choc) && p ? `<span class="macro-sous">Mesuré sur l’ensemble, pour ${chocMacro(i, sens)} : ${p.net ? fmtGain(p.effet_pct * sens, v => fmtPct(v)) : 'pas de lien net'}</span>` : '');
  return `<button type="button" class="macro-cas" data-sens="${sens}" aria-pressed="${sens === macroVue.sens}"><span class="macro-cas-titre">${titre}${sens === casPrevu(i) ? ' (prévu)' : ''}</span>${contenu}</button>`;
}

function stableMacro(i) {
  const prevu = casPrevu(i), aidees = i.lignes.filter(l => l.force * prevu > 0), freinees = i.lignes.filter(l => l.force * prevu < 0);
  const mouvement = prevu > 0 ? 'hausse' : 'baisse';
  const surprise = !prevu ? '' : ` Mais une ${mouvement} est prévue, et les cours en tiennent sans doute déjà compte. Si elle ne vient pas, ${[
    aidees.length ? `le soutien attendu manquerait à : ${nomsMacro(aidees)}` : '', freinees.length ? `le frein attendu serait levé pour : ${nomsMacro(freinees)}` : ''
  ].filter(Boolean).join(' ; ') || 'vos lignes n’y sont pas sensibles'}.`;
  return `<p class="macro-stable">${escapeHtml(i.stable)}${surprise}</p>
    <p class="mc-note">« Stable » : à ${i.relatif ? fmtPct(i.prevision.marge, 0) : `${fr(i.prevision.marge, 2)}\u00a0point`} près. Lecture habituelle, pas un calcul.</p>`;
}

function tableauMacro(i) {
  const sens = macroVue.sens, mesure = isNum(i.choc);
  return `<div class="glass-table-wrap zone-defilante" tabindex="0" role="region" aria-label="Effet sur chaque ligne : ${escapeHtml(i.nom)}">
      <table class="glass-table prev-table"><thead><tr><th>Ligne</th><th>Poids</th><th>Effet attendu</th><th>Pourquoi, en cas de ${sens > 0 ? 'hausse' : 'baisse'}</th>${mesure ? `<th title="Variation moyenne passée de la ligne pour ${chocMacro(i, sens)}">Mesuré</th>` : ''}</tr></thead><tbody>
      ${i.lignes.map(l => `<tr><td>${lienFiche(l.ticker, l.nom)}<small>${escapeHtml(l.ticker)}</small></td><td class="cell-mono">${fmtPct(l.poids_pct)}</td>
        <td><span class="pill-badge ${classeEffet(l.force * sens)}">${l.evalue === false ? 'Non évalué' : NIVEAUX_EFFET[l.force * sens]}</span></td>
        <td class="prev-texte"><p>${escapeHtml(sens > 0 ? l.raison : l.raison_baisse)}</p>${l.contredit ? '<p class="val-ecart">L’historique dit l’inverse.</p>' : ''}</td>
        ${mesure ? `<td class="cell-mono">${mesureMacro(l.mesure, sens, l.valeur)}</td>` : ''}</tr>`).join('')}</tbody></table></div>
    <p class="mc-note prev-sous-table"><strong>Effet attendu :</strong> lecture habituelle du secteur, pas un calcul ; elle ignore ce qui est propre à l’entreprise. Une baisse est lue comme l’inverse d’une hausse.
      ${mesure ? `<strong>Mesuré :</strong> variation moyenne passée pour ${chocMacro(i, sens)}${i.id.startsWith('taux') ? ` (${escapeHtml(i.marche_nom.toLowerCase())})` : ''}, semaine par semaine${i.portefeuille ? `, sur ${i.portefeuille.semaines} semaines pour l’ensemble` : ''}. Un lien passé, pas une cause.`
        : i.mesurable ? 'L’effet mesuré sur le passé apparaîtra avec le prochain rapport.' : 'Rien n’est mesuré ici : cet indicateur est publié trop rarement.'}</p>`;
}

const effetsMacro = i => `<h4>Effet sur vos lignes</h4>
  <div class="macro-chances" role="group" aria-label="Sens de l’indicateur">${carteCas(i, -1, 'Si ça baisse')}${carteCas(i, 0, 'Si ça reste stable')}${carteCas(i, 1, 'Si ça monte')}</div>
  ${macroVue.sens === 0 ? stableMacro(i) : tableauMacro(i)}`;

function renderMacro() {
  const m = macroVue.donnees, note = document.getElementById('macro-note');
  document.getElementById('macro-corps').hidden = !m;
  if (!m) {
    note.textContent = macroVue.erreur ? ERREUR_INTERNE : 'Lecture des indicateurs…';
    return;
  }
  const i = m.indicateurs.find(x => x.id === macroVue.ouvert);
  note.textContent = [
    macroVue.enCours ? 'Lecture des sources en cours, jusqu’à 45 secondes…' : 'Dernières valeurs publiées. Cliquez sur un indicateur pour voir ce qu’une baisse, une stabilité ou une hausse ferait à vos lignes.',
    m.recupere_le && !macroVue.enCours ? `Lues le ${fmtMoment(m.recupere_le)}.` : '',
    macroVue.erreur ? 'Actualisation impossible.' : m.muettes.length ? `Sans réponse, valeurs précédentes gardées : ${m.muettes.join(', ')}.` : ''
  ].filter(Boolean).join(' ');
  redessinerAvecFocus(document.getElementById('macro-grille'), m.indicateurs.map(carteMacro).join(''));
  const detail = document.getElementById('macro-detail');
  detail.hidden = !i;
  redessinerAvecFocus(detail, i ? `<h3>${escapeHtml(i.nom)}</h3><p class="mc-note">${escapeHtml(i.aide)}</p>${previsionMacro(i)}${effetsMacro(i)}` : '');
}

// Valeurs gardées d'abord (immédiat) ; les sources ne sont relues que la première fois que le bloc est affiché
async function chargerMacro(actualiser) {
  if (!window.pywebview?.api?.get_macro) return;
  if (actualiser) {
    macroVue.enCours = true;
    renderMacro();
  }
  try {
    const recu = await window.pywebview.api.get_macro(actualiser);
    if (actualiser || !macroVue.enCours || !macroVue.donnees) macroVue.donnees = recu;  // une relecture en cours aura le dernier mot
    macroVue.erreur = false;
  } catch (err) {
    console.error('[Macro]', err);
    macroVue.erreur = true;
  }
  if (actualiser) macroVue.enCours = false;
  renderMacro();
}
const relireMacroSiVisible = visible => {
  if (!visible || macroVue.relu || !window.pywebview?.api?.get_macro) return;
  macroVue.relu = true;
  chargerMacro(true);
};

document.getElementById('macro-corps').addEventListener('click', (e) => {
  const carte = e.target.closest('[data-macro]'), sens = e.target.closest('[data-sens]');
  if (carte) {
    macroVue.ouvert = macroVue.ouvert === carte.dataset.macro ? null : carte.dataset.macro;
    macroVue.sens = casPrevu(macroVue.donnees.indicateurs.find(i => i.id === carte.dataset.macro)) ?? 1;
  }
  if (sens) macroVue.sens = Number(sens.dataset.sens);
  if (carte || sens) renderMacro();
});
new IntersectionObserver(entrees => relireMacroSiVisible(entrees[entrees.length - 1].isIntersecting)).observe(document.getElementById('macro-panel'));
