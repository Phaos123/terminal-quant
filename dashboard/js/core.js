// Initialisation immédiate des icônes locales
lucide.createIcons();

// État global de l'application
const appState = {
  data: null,
  derived: null,
  isDark: false,
  currentNavPeriod: 'MAX',
  positionsRows: [],
  rapportDepasse: false,  // positions.csv ne correspond plus au rapport affiché
  positionsEnAttente: false,  // tableau d'édition modifié mais pas encore enregistrable
  erreurs: {}  // dernière erreur par source (chargement, rapport, crypto), effacée quand cette source réussit
};

// Instances globales des graphiques Chart.js
let indiceChart = null;
let perfChart = null;
let allocChart = null;
let sectorChart = null;
let geoChart = null;
let scatterChart = null;
let monteCarloChart = null;
let historyChart = null;
let prevuChart = null;
let cryptoChart = null;
const cryptoState = { data: null, charge: false };
const newsState = { items: [], filtre: 'all', charge: false, enCours: false, visible: false, erreurs: [], recupere: null, source: '' };

// Palette des séries, lisible sur les deux thèmes : ni vert ni rouge (réservés aux gains et pertes), couleurs voisines
// distinctes aussi pour les daltoniens ; le gris sert à une 7e part
const PALETTE = ['#6366f1', '#ea7a1e', '#0e93cf', '#d946a6', '#b88700', '#8a5cf0', '#7b8794'];

// Couleurs du thème lues dans css/styles.css (variables --c-*) : les graphiques suivent le thème actif
const cv = nom => getComputedStyle(document.documentElement).getPropertyValue(nom).trim();
const composantes = nom => [1, 3, 5].map(i => parseInt(cv(nom).slice(i, i + 2), 16));  // les variables --c-* sont en #rrggbb
const cva = (nom, alpha) => `rgba(${composantes(nom).join(', ')}, ${alpha})`;

// Case colorée selon une valeur (treemap, corrélations) : fond mélangé entre deux couleurs du thème (`part` de 0 à 1) et texte
// noir ou blanc, celui qui se lit le mieux sur ce fond (contraste toujours supérieur à 4,5)
function caseColoree(depart, arrivee, part) {
  const a = composantes(depart), b = composantes(arrivee), rgb = a.map((v, i) => Math.round(v + (b[i] - v) * part));
  const [r, g, bl] = rgb.map(v => v / 255).map(v => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return { fond: `rgb(${rgb.join(', ')})`, texte: 0.2126 * r + 0.7152 * g + 0.0722 * bl > 0.179 ? '#000000' : '#ffffff' };
}

// Nombres : virgule décimale, espace pour les milliers, vrai signe moins (« 12,4 », « −26 819 »). Les unités sont précédées
// d'une espace insécable (\u00a0) : « 10,6 % » ne se coupe jamais en fin de ligne
const _formats = {};
const _format = (min, max) => (_formats[`${min}-${max}`] ||= new Intl.NumberFormat('fr-FR', { minimumFractionDigits: min, maximumFractionDigits: max }));
const fr = (v, d = 2) => _format(d, d).format(v).replace('-', '−');
Chart.defaults.locale = 'fr-FR';
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.font.size = 11;
Chart.defaults.scale.border.display = false;
Chart.defaults.scale.ticks.padding = 8;
Object.assign(Chart.defaults.plugins.tooltip, { padding: 12, cornerRadius: 10, borderWidth: 1, boxPadding: 5, usePointStyle: true, titleFont: { weight: '500' } });
// Infobulles aux couleurs du thème, pour tous les graphiques (appelée par appliquerTheme)
const themerInfobulles = () => Object.assign(Chart.defaults.plugins.tooltip, {
  backgroundColor: cv('--c-tooltip-bg'), titleColor: cv('--text-main'), bodyColor: cv('--text-main'), borderColor: cv('--glass-border')
});
// Remplissage sous une courbe : dégradé de la couleur `nom` vers le transparent
const degrade = (nom, alpha = 0.32) => ({ chart }) => {
  const zone = chart.chartArea;
  if (!zone) return cva(nom, alpha / 3);  // premier passage de Chart.js : dimensions encore inconnues
  const d = chart.ctx.createLinearGradient(0, zone.top, 0, zone.bottom);
  d.addColorStop(0, cva(nom, alpha));
  d.addColorStop(1, cva(nom, 0));
  return d;
};
// Dernière valeur connue d'une série marquée `pointFinal` : un point lumineux au bout de la courbe
Chart.register({
  id: 'pointFinal',
  afterDatasetsDraw(chart) {
    chart.data.datasets.forEach((serie, i) => {
      const point = serie.pointFinal && chart.getDatasetMeta(i).data.filter(p => !p.skip).pop();
      if (!point) return;
      const { ctx } = chart, disque = (rayon, couleur) => { ctx.beginPath(); ctx.arc(point.x, point.y, rayon, 0, 2 * Math.PI); ctx.fillStyle = couleur; ctx.fill(); };
      ctx.save();
      disque(8, cva(serie.pointFinal, 0.22));
      disque(4.5, cv(serie.pointFinal));
      disque(2.5, cv('--glass-card'));
      ctx.restore();
    });
  }
});

// Dates : JJ/MM/AAAA partout ; un texte qui n'est pas une date reste tel quel
const fmtJour = iso => /^\d{4}-\d\d-\d\d([T ]|$)/.test(iso || '') ? iso.slice(0, 10).split('-').reverse().join('/') : (iso || '—');
// « 23/12/2026 à 18:30 », ou la date seule si l'heure est inconnue
const fmtMoment = iso => fmtJour(iso) + (/^.{10}[T ]\d\d:\d\d/.test(iso || '') ? ` à ${iso.slice(11, 16)}` : '');
// Mêmes formats depuis un objet Date, pour les graphiques ; mois seul (« 12/2026 ») sur un axe de plus de 4 mois
const _dateJour = new Intl.DateTimeFormat('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric' });
const _dateMois = new Intl.DateTimeFormat('fr-FR', { month: '2-digit', year: 'numeric' });
const _dateHeure = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit' });
function fmtDateAxe(iso, etendueJours = 365) {
  const d = new Date(String(iso).slice(0, 10) + 'T12:00:00');
  if (isNaN(d)) return iso;
  return (etendueJours <= 120 ? _dateJour : _dateMois).format(d);
}
// Durée d'historique des rapports (« 5y ») en français
const fmtPeriode = p => String(p || '?').replace(/^(\d+)y$/, (_, n) => `${n} an${n > 1 ? 's' : ''}`);
function etendueJours(dates) {
  if (!dates || dates.length < 2) return 0;
  return (new Date(dates[dates.length - 1]) - new Date(dates[0])) / 86400000;
}

// Helpers null-safe : une donnée absente s'affiche « — », jamais 0
const isNum = v => typeof v === 'number' && isFinite(v);
const fmtNum = (v, d = 2, suffixe = '') => isNum(v) ? `${fr(v, d)}${suffixe}` : '—';
const fmtPct = (v, d = 1) => fmtNum(v, d, '\u00a0%');
const formatEuro = (v, d = 2) => fmtNum(v, d, '\u00a0€');
// Prix unitaire : 2 décimales, ou 4 chiffres significatifs sous 1 € (« 0,006 € » et non « 0,01 € »)
const formatPrix = v => !isNum(v) || v <= 0 || v >= 1 ? formatEuro(v) : `${_format(2, Math.min(12, 3 - Math.floor(Math.log10(v)))).format(v)}\u00a0€`;
// Quantité : jusqu'à 6 décimales (parts d'ETF ou de crypto), sans zéro inutile
const fmtQuantite = v => isNum(v) ? _format(0, 6).format(v).replace('-', '−') : '—';
// Valeur déjà mise en forme, précédée de « + » si elle est positive
const avecSigne = (v, texte) => (v > 0 ? '+' : '') + texte;
const fmtPctSigne = (v, d = 1) => avecSigne(v, fmtPct(v, d));
// Gain ou perte : signe et couleur, `f` met en forme la valeur absolue
const fmtGain = (v, f) => isNum(v) ? `<span class="${v > 0 ? 'val-pos' : (v < 0 ? 'val-neg' : '')}">${v > 0 ? '+' : (v < 0 ? '−' : '')}${f(Math.abs(v))}</span>` : '—';
// Couleur d'un gain ou d'une perte : seul emploi du vert et du rouge dans l'interface, avec fmtGain et classeVariation
const couleurGain = v => (!isNum(v) || v === 0 ? '' : (v > 0 ? 'var(--c-pos)' : 'var(--c-neg)'));
// Même règle pour une courbe : nom de la variable de couleur, neutre si la variation est nulle ou inconnue
const couleurCourbe = v => (!isNum(v) || v === 0 ? '--c-main' : (v > 0 ? '--c-pos' : '--c-neg'));
// Pastille d'une variation : verte ou rouge, neutre si elle est nulle ou inconnue
const classeVariation = v => (!isNum(v) || v === 0 ? 'pill-neutral' : (v > 0 ? 'badge-gain' : 'badge-perte'));
// Grand chiffre : ce qui suit la virgule est en retrait (« 36,22 % »)
const ecrireChiffre = (id, texte) => { document.getElementById(id).innerHTML = escapeHtml(texte).replace(/,\d+/g, d => `<span class="decimales">${d}</span>`); };
// Seuil d'alerte du rapport affiché, défini dans config.py (SEUILS_ALERTE)
const seuil = cle => ((appState.derived || {}).seuils_alerte || {})[cle] ?? null;
// Écart entre deux pourcentages : en points (« +2,0 pts »), pas en %
const fmtPoints = (v, d = 1) => isNum(v) ? `${v < 0 ? '−' : '+'}${fr(Math.abs(v), d)}\u00a0pts` : '—';
// Message rédigé par Python (« -16,9 % ») : même signe moins et même espace insécable que les nombres de l'interface
const typographie = s => String(s ?? '').replace(/(^|[\s(])-(?=\d)/g, '$1−').replace(/(\d) (?=[%€])/g, '$1\u00a0');
const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Secteur, zone ou type du CSV : « Marches_Emergents » → « Marchés émergents » (config.LIBELLES). La valeur elle-même ne change pas
const libelleClasse = v => (v ? ((appState.derived || {}).libelles || {})[v] || String(v).replace(/_/g, ' ') : '—');
// Zone redessinée : le focus du clavier revient sur l'élément équivalent (même libellé, sinon même rang) au lieu de repartir en
// haut de la page. À appeler avant de redessiner ; renvoie la fonction qui rend le focus
function memoriserFocus(zone) {
  const elements = () => [...zone.querySelectorAll('button, a[href], input, select, textarea, [tabindex="0"]')].filter(e => !e.disabled);
  const nom = e => e.getAttribute('aria-label') || e.textContent.trim();
  const avant = elements(), rang = avant.indexOf(document.activeElement), libelle = rang < 0 ? '' : nom(avant[rang]);
  return () => {
    if (rang < 0 || (document.activeElement && document.activeElement !== document.body)) return;
    const apres = elements();
    (apres.find(e => nom(e) === libelle) || apres[Math.min(rang, apres.length - 1)])?.focus();
  };
}
function redessinerAvecFocus(zone, html) {
  const rendreFocus = memoriserFocus(zone);
  zone.innerHTML = html;
  rendreFocus();
}
// Boutons à choix unique : actif visible (couleur) et annoncé (aria-pressed)
const choisirBouton = (selecteur, cle, valeur) => document.querySelectorAll(selecteur).forEach(b => {
  b.classList.toggle('active', b.dataset[cle] === valeur);
  b.setAttribute('aria-pressed', String(b.dataset[cle] === valeur));
});
// Un graphique est une image pour un lecteur d'écran : `texte` en donne l'essentiel
const decrireGraphique = (id, texte) => {
  const canvas = document.getElementById(id);
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', texte);
};
// Temps écoulé pendant un calcul long ; renvoie la fonction qui l'arrête
function chronometrer(el) {
  const debut = Date.now();
  const afficher = () => { const s = Math.round((Date.now() - debut) / 1000); el.textContent = `Calcul en cours… ${s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')}`}`; };
  afficher();
  const minuteur = setInterval(afficher, 1000);
  return () => clearInterval(minuteur);
}
function shortenTickers(list) {
  const courts = list.map(t => String(t).replace(/\.[A-Za-z]{1,4}$/, ''));
  return courts.map((c, i) => courts.indexOf(c) === courts.lastIndexOf(c) ? c : list[i]);
}

// Bandeau d'état : erreurs en cours (chargement, rapport, crypto), PUIS rapport ancien et avertissements, toujours valables
// puisque les chiffres affichés n'ont pas changé. Une phrase simple d'abord ; le détail technique et les avertissements
// au-delà de 3 sont dépliables.
function renderStatusBanner() {
  const el = document.getElementById('status-banner');
  if (!el) return;
  const { status, erreurs } = appState;
  const parts = [], details = [];
  let autres = [];
  const erreur = (prefixe, e) => {
    parts.push(prefixe + e.message);
    if (e.detail) details.push(e.detail);
  };
  if (erreurs.chargement) erreur('Chargement incomplet : ', erreurs.chargement);
  if (erreurs.rapport) erreur('Actualisation impossible : ', erreurs.rapport);
  if (erreurs.crypto) erreur('Rapport crypto : ', erreurs.crypto);
  let kind = parts.length ? 'error' : null;
  if (status && status.ok === false) {
    if (status.error_code !== 'absent') kind = 'error';  // premier lancement : une étape à faire, pas une panne
    erreur('', { message: status.error || 'Données indisponibles.', detail: status.detail });
  } else if (status) {
    const avertissements = status.warnings || [];
    if (appState.rapportDepasse) parts.push('Positions modifiées depuis ce rapport : les chiffres affichés sont dépassés. Utilisez « Actualiser le rapport ».');
    if (status.stale) parts.push(`Rapport ancien (${fmtJour(status.report_date)}, ${status.report_age_days} j). Utilisez « Actualiser le rapport ».`);
    if (avertissements.length) parts.push(avertissements.slice(0, 3).join(' · '));
    autres = avertissements.slice(3);
  }
  if (parts.length && !kind) kind = 'warn';
  el.textContent = parts.join(' — ');
  const depliant = (titre, lignes) => {
    if (!lignes.length) return;
    const bloc = document.createElement('details'), resume = document.createElement('summary');
    resume.textContent = titre;
    bloc.append(resume, ...lignes.map(l => Object.assign(document.createElement('p'), { textContent: l })));
    el.append(bloc);
  };
  depliant(autres.length > 1 ? `Voir les ${autres.length} autres avertissements` : 'Voir l’autre avertissement', autres);
  depliant('Voir le détail technique', [...new Set(details)]);
  el.className = 'status-banner' + (kind ? ` visible ${kind}` : '');
}

// `message` vide : la source a réussi, son erreur précédente disparaît. `detail` : texte technique, montré à la demande
function signalerErreur(source, message, detail = null) {
  appState.erreurs[source] = message ? { message, detail } : null;
  renderStatusBanner();
}

// En haut à gauche : jour du rapport en grand, puis son heure et la date des cours
function afficherDateRapport(data) {
  const moment = data.genere_le || data.date, complet = fmtMoment(moment), heure = complet.split(' à ')[1];
  const detail = (heure ? `à ${heure}` : '') + libelleCours(data);
  document.getElementById('header-jour').textContent = fmtJour(moment);
  document.getElementById('header-date').textContent = detail.replace(/^ · /, '') || 'date des cours inconnue';
  document.getElementById('date-rapport').title = `Données : ${complet}${libelleCours(data)}`;
}

// Date réelle des cours, qui peut précéder leur téléchargement (la nuit, Yahoo n'a pas toujours la dernière clôture) ;
// l'heure n'est donnée que s'ils sont du jour même. Anciens rapports sans date par ligne : heure seule.
function libelleCours(data) {
  const recup = typeof data.cours_recuperes_le === 'string' ? data.cours_recuperes_le : '';
  const heure = recup.slice(11, 16);
  const dates = (data.positions || []).map(p => p.date_cours).filter(d => typeof d === 'string').sort();
  if (!dates.length) return heure ? ` · cours de ${heure}` : '';
  const derniere = dates[dates.length - 1];
  const enRetard = dates.filter(d => d < derniere).length;
  return ` · cours du ${fmtJour(derniere)}`
    + (heure && derniere === recup.slice(0, 10) ? ` à ${heure}` : '')
    + (enRetard ? ` (${enRetard} ligne${enRetard > 1 ? 's' : ''} plus ancienne${enRetard > 1 ? 's' : ''})` : '');
}

// 1. GESTION DU MODE SOMBRE / CLAIR
const themeToggleBtn = document.getElementById('theme-toggle');
const htmlElement = document.documentElement;

function appliquerTheme(theme, redessiner = true) {
  appState.isDark = theme === 'dark';
  htmlElement.setAttribute('data-theme', theme);
  themerInfobulles();
  // Relue à chaque fois : Lucide remplace l'élément par un nouveau <svg> (même id)
  document.getElementById('theme-icon').setAttribute('data-lucide', appState.isDark ? 'sun' : 'moon');
  lucide.createIcons();
  if (redessiner && appState.data) updateAllCharts();
}

themeToggleBtn.addEventListener('click', () => {
  const nouveau = appState.isDark ? 'light' : 'dark';
  try { localStorage.setItem('tq-theme', nouveau); } catch (e) { /* stockage indisponible : thème non mémorisé */ }
  appliquerTheme(nouveau);
});

// Au lancement : dernier thème choisi, sinon celui du Mac (clair / sombre)
(() => {
  let memo = null;
  try { memo = localStorage.getItem('tq-theme'); } catch (e) { /* ignoré */ }
  const systeme = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  appliquerTheme(memo === 'dark' || memo === 'light' ? memo : systeme, false);
})();

// 2. NAVIGATION
const navLinks = document.querySelectorAll('.nav-link');
const tabContents = document.querySelectorAll('.tab-content');

// L'encoche se place sous la page ouverte ; elle s'efface pour Réglages, ouvert depuis le dock
function placerEncoche() {
  const encoche = document.getElementById('nav-encoche'), lien = document.querySelector('.navigation .nav-link.active');
  encoche.style.opacity = lien ? 1 : 0;
  if (!lien) return;
  encoche.style.width = `${lien.offsetWidth - 22}px`;
  encoche.style.transform = `translateX(${lien.offsetLeft + 11}px)`;
}
new ResizeObserver(placerEncoche).observe(document.querySelector('.navigation'));

function switchTab(targetId) {
  // Le défilement est commun à toutes les pages : une page nouvellement ouverte commence en haut
  const nouveau = !document.getElementById(targetId)?.classList.contains('active');
  tabContents.forEach(tab => {
    tab.classList.toggle('active', tab.id === targetId);
  });

  navLinks.forEach(link => {
    const actif = link.dataset.tab === targetId;
    link.classList.toggle('active', actif);
    if (actif) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  placerEncoche();
  if (nouveau) document.querySelector('.dashboard-canvas').scrollTop = 0;

  // Thème changé pendant que la page était cachée
  if (themeDirtyTabs.delete(targetId)) redessinerPage(targetId);
  // Un graphique dessiné dans une page cachée prend sa taille à l'affichage
  setTimeout(() => {
    document.querySelectorAll(`#${targetId} canvas`).forEach(c => Chart.getChart(c)?.resize());
  }, 50);
  if (targetId === 'page-crypto' && !cryptoState.charge) loadCrypto();  // dépêches : chargées par observerActualites
}

navLinks.forEach(link => {
  link.addEventListener('click', (e) => {
    e.preventDefault();
    switchTab(link.dataset.tab);
  });
});

// Pages dont les couleurs sont fixées au dessin (graphiques, treemap, corrélations) : redessinées quand le thème change,
// tout de suite si la page est affichée, sinon à son ouverture
const THEME_TABS = {
  'page-accueil': () => { renderCourbeIndice(); renderPrevuRealise(); },
  'page-performance': () => { renderPerformanceReelle(); renderNavChart(); renderHistory(); },
  'page-risque': () => hydrateRisque(),
  'page-prevision': () => renderMonteCarlo(),
  'page-positions': () => { renderRepartition(); renderTreemap(); },
  'page-crypto': () => { if (cryptoState.charge) renderCrypto(); }
};
let themeDirtyTabs = new Set();

function redessinerPage(pageId) {
  if (!THEME_TABS[pageId] || (!appState.data && pageId !== 'page-crypto')) return;
  THEME_TABS[pageId]();
}

function updateAllCharts() {
  const actif = document.querySelector('.tab-content.active').id;
  themeDirtyTabs = new Set(Object.keys(THEME_TABS).filter(id => id !== actif));
  redessinerPage(actif);
}
