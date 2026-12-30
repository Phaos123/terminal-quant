// --- PAGE ACCUEIL : indicateurs clés, marchés, prévu et réalisé, contributions, alertes, évolution depuis le dernier mercredi ---
function hydrateAccueil() {
  renderIndicateursCles();
  renderCourbeIndice();
  renderMarches();
  renderPrevuRealise();
  renderContributions();
  renderAlertes();
  renderDepuisDernierRapport();
}

function renderIndicateursCles() {
  const mg = appState.data.metriques_globales || {}, d = appState.derived || {};
  const nombre = v => (isNum(v) ? v : null);
  const ecrire = (id, texte) => { document.getElementById(id).textContent = texte; };
  const valTot = nombre(mg.valeur_totale), perf = nombre(mg.performance_globale), gain = nombre(mg.plus_value);
  const liquidites = d.liquidites || {}, montantLiq = nombre(liquidites.valeur);

  ecrireChiffre('kpi-total-val', formatEuro(valTot, 2));
  renderPerformancePeriode();

  // Anciens rapports sans plus-value : déduite de la performance
  const netGain = gain ?? (valTot !== null && perf !== null && perf > -100 ? valTot - valTot / (1 + perf / 100) : null);
  document.getElementById('kpi-gain-val').innerHTML = fmtGain(netGain, v => formatEuro(v, 0));
  ecrire('kpi-perf-badge', perf !== null ? fmtPctSigne(perf, 2) : '—');
  document.getElementById('kpi-perf-badge').className = `kpi-badge ${classeVariation(perf)}`;

  ecrireChiffre('kpi-liq-val', fmtPct(liquidites.pct, 1));
  document.getElementById('kpi-liq-barre').style.width = `${isNum(liquidites.pct) ? Math.min(100, Math.max(0, liquidites.pct)) : 0}%`;
  ecrire('kpi-liq-montant', formatEuro(montantLiq, 0));
  ecrire('kpi-investi', valTot !== null && montantLiq !== null ? `pour ${formatEuro(valTot - montantLiq, 0)} investis` : '—');

  const e = d.ecart_indice, badgeIndice = document.getElementById('kpi-indice-badge');
  ecrireChiffre('kpi-indice-val', e ? fmtPoints(e.ecart_points) : '—');
  badgeIndice.textContent = e ? 'sur 1 mois' : '—';
  badgeIndice.className = `kpi-badge ${e ? classeVariation(e.ecart_points) : 'pill-neutral'}`;
  const legende = (couleur, nom, v) => `<span class="legend-item"><span class="dot" style="background: var(${couleur});"></span>${nom} ${fmtPctSigne(v)}</span>`;
  document.getElementById('kpi-indice-sub').innerHTML = e
    ? legende('--c-main', 'Portefeuille', e.portefeuille_pct) + legende('--c-bench', 'Indice', e.indice_pct) : 'historique trop court';
}

// Performance sur une semaine ou un mois (prevu_realise.performances) : effet des cours, sans les versements
let periodeAccueil = 'semaine';
function renderPerformancePeriode() {
  const p = ((appState.derived || {}).performances || {})[periodeAccueil], badge = document.getElementById('kpi-periode-badge');
  choisirBouton('#kpi-periode [data-periode]', 'periode', periodeAccueil);
  ecrireChiffre('kpi-periode-val', p ? fmtPctSigne(p.pct, 2) : '—');
  badge.textContent = p && isNum(p.eur) ? avecSigne(p.eur, formatEuro(p.eur, 0)) : '—';
  badge.className = `kpi-badge ${classeVariation(p ? p.eur : null)}`;
  document.getElementById('kpi-periode-sub').textContent = p ? `${p.estimee ? 'estimé, ' : ''}depuis le ${fmtJour(p.depuis)}`
    : `aucun rapport d’il y a ${periodeAccueil === 'mois' ? 'un mois' : 'une semaine'}`;
  document.getElementById('kpi-periode').title = p && p.estimee
    ? 'Estimation : vos lignes actuelles appliquées au passé, car le suivi des rapports ne remonte pas encore à un mois.'
    : 'Effet des cours sur les titres gardés d’un rapport à l’autre, liquidités comprises. Achats, ventes, versements et dividendes non comptés.';
}
document.getElementById('kpi-periode').addEventListener('click', (e) => {
  const bouton = e.target.closest('[data-periode]');
  if (!bouton) return;
  periodeAccueil = bouton.dataset.periode;
  renderPerformancePeriode();
});

// Les deux courbes de l'écart avec l'indice, en % depuis le même jour : leurs dernières valeurs sont celles de la légende
function renderCourbeIndice() {
  const { ecart_indice: e, indice_exposition_egale: indice } = appState.derived || {}, courbe = (appState.data || {}).courbe_nav || {};
  if (indiceChart) { indiceChart.destroy(); indiceChart = null; }
  document.getElementById('indiceChart').parentElement.hidden = !e;
  if (!e) return;
  const points = courbe.dates.map((date, i) => ({ date, p: courbe.valeurs[i], i: indice.valeurs[i] })).filter(x => x.date >= e.depuis && isNum(x.p) && isNum(x.i));
  const base = points[0], serie = cle => points.map(x => (x[cle] / base[cle] - 1) * 100), axe = cv('--c-axe');
  decrireGraphique('indiceChart', `Depuis le ${fmtJour(e.depuis)} : portefeuille ${fmtPctSigne(e.portefeuille_pct)}, indice ${fmtPctSigne(e.indice_pct)}`);
  indiceChart = new Chart(document.getElementById('indiceChart').getContext('2d'), {
    type: 'line',
    data: { labels: points.map(x => x.date), datasets: [
      { label: 'Portefeuille', data: serie('p'), borderColor: cv('--c-main'), backgroundColor: degrade('--c-main', 0.22), fill: 'start', borderWidth: 2, tension: 0.35, pointRadius: 0, pointFinal: '--c-main' },
      { label: 'Indice', data: serie('i'), borderColor: cv('--c-bench'), borderWidth: 1.5, tension: 0.35, pointRadius: 0 }
    ] },
    options: {
      responsive: true, maintainAspectRatio: false, layout: { padding: { right: 10, top: 6 } },
      interaction: { mode: 'index', intersect: false },
      plugins: { legend: { display: false }, tooltip: { callbacks: {
        title: i => (i.length ? fmtJour(points[i[0].dataIndex].date) : ''), label: c => ` ${c.dataset.label} : ${fmtPctSigne(c.parsed.y)}`
      } } },
      scales: {
        x: { grid: { display: false }, ticks: { color: axe, font: { size: 10 }, maxTicksLimit: 4, maxRotation: 0, callback: (_v, i) => fmtJour(points[i].date).slice(0, 5) } },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: axe, font: { size: 10 }, maxTicksLimit: 4, callback: y => fmtPct(y, 0) } }
      }
    }
  });
}

// Liste limitée à `max` lignes, le reste derrière un bouton : l'accueil doit tenir sans défiler
function remplirListe(el, lignes, max) {
  el.innerHTML = lignes.slice(0, max).join('') + (lignes.length > max
    ? `<div class="liste-suite" hidden>${lignes.slice(max).join('')}</div><button type="button" class="lien-suite">${lignes.length - max > 1 ? `Voir les ${lignes.length - max} suivantes` : 'Voir la suivante'}</button>` : '');
}
document.getElementById('page-accueil').addEventListener('click', (e) => {
  const suite = e.target.closest('.lien-suite');
  if (!suite) return;
  const reste = suite.previousElementSibling;
  reste.hidden = false;
  suite.remove();
  reste.querySelector('button')?.focus();  // au clavier, la lecture continue à la première ligne révélée
});

// --- Marchés (relevés par le générateur : marches.py) ---
function renderMarches() {
  const indices = ((appState.data || {}).marches || {}).indices, grille = document.getElementById('marches-grille');
  const sous = document.getElementById('marches-sous-titre');
  if (!Array.isArray(indices) || !indices.length) {
    sous.textContent = 'Absents de ce rapport : utilisez « Actualiser le rapport ».';
    grille.innerHTML = '';
    return;
  }
  const dates = indices.map(i => i.date).filter(d => typeof d === 'string').sort();
  sous.textContent = dates.length
    ? `Cours du ${fmtJour(dates[0])}${dates[0] === dates[dates.length - 1] ? '' : ` au ${fmtJour(dates[dates.length - 1])}`}, relevés avec le rapport`
    : 'Indices indisponibles lors de ce rapport.';
  const variation = (i, v) => {
    if (!isNum(v)) return '<span>—</span>';
    // Vert et rouge réservés aux indices d'actions : une hausse des taux ou de l'or n'est ni bonne ni mauvaise en soi
    const classe = i.hausse_favorable && v ? (v > 0 ? 'val-pos' : 'val-neg') : '';
    return `<span class="${classe}">${v > 0 ? '+' : (v < 0 ? '−' : '')}${fr(Math.abs(v), i.en_points ? 2 : 1)}\u00a0${i.en_points ? 'pt' : '%'}</span>`;
  };
  grille.innerHTML = indices.map(i => `<div class="marche" title="${escapeHtml(i.nom)}${i.date ? ` : cours du ${fmtJour(i.date)}` : ' : indisponible'}">
      <div class="marche-nom">${escapeHtml(i.nom)}</div>
      <div class="marche-valeur">${fmtNum(i.valeur, i.decimales, escapeHtml(i.unite))}</div>
      <div class="marche-var"><span>1 jour</span>${variation(i, i.var_1j)}</div>
      <div class="marche-var"><span>1 mois</span>${variation(i, i.var_1m)}</div>
    </div>`).join('');
}

// --- Prévu et réalisé (calculé par prevu_realise.py) ---
const POSITIONS_FOURCHETTE = { dans: 'dans la fourchette', dessus: 'au-dessus de la fourchette', sous: 'sous la fourchette' };
const VERDICTS_VAR = {
  coherente: 'estimation cohérente',
  sous_estimee: 'risque sous-estimé',
  surestimee: 'risque surestimé'
};

function renderPrevuRealise() {
  const pr = (appState.derived || {}).prevu_realise || {}, f = pr.fourchette, v = pr.var;
  document.getElementById('prevu-corps').style.display = f ? '' : 'none';
  document.getElementById('prevu-sous-titre').textContent = f
    ? `Prévision du ${fmtJour(f.date_depart)}, après ${f.jours_ecoules} jour${f.jours_ecoules > 1 ? 's' : ''} de bourse`
    : 'Pas encore de prévision d’un autre jour à comparer.';
  const pct = x => fmtPctSigne(x, 1);
  const ligne = (nom, valeur, aide) => `<div class="ligne-chiffre" title="${escapeHtml(aide)}"><span>${escapeHtml(nom)}</span><span>${escapeHtml(valeur)}</span></div>`;
  document.getElementById('prevu-lignes').innerHTML =
    (f ? ligne('Réalisé, hors versements', `${pct(f.realise_pct)}, ${f.trop_tot ? 'trop tôt pour conclure' : POSITIONS_FOURCHETTE[f.position]}`,
      'Effet des cours sur les titres gardés d’un rapport à l’autre, liquidités comprises. Dividendes non comptés.')
      + ligne('Écart au scénario médian', fmtPoints(f.ecart_median_points), 'Le scénario médian suppose un rendement annuel fixe (page Prévision) : une hypothèse, pas une prévision des cours.') : '')
    + (v ? ligne('Jours pires que la VaR', `${v.depassements} pour ${fr(v.attendus, 0)} attendus, ${VERDICTS_VAR[v.verdict]}`,
      `Sur ${v.jours} jours, avec vos poids actuels appliqués au passé. Chaque jour est comparé à la VaR des ${v.fenetre} jours précédents.`) : '');

  if (prevuChart) { prevuChart.destroy(); prevuChart = null; }
  if (!f) return;
  const canvas = document.getElementById('prevuChart'), axe = cv('--c-axe'), prevu = cv('--c-bench-expo');
  canvas.setAttribute('aria-label', `Réalisé ${pct(f.realise_pct)} après ${f.jours_ecoules} jours, ${POSITIONS_FOURCHETTE[f.position]}`);
  const courbe = cle => f.fourchette.map(p => ({ x: p.jour, y: p[cle] }));
  prevuChart = new Chart(canvas.getContext('2d'), {
    type: 'line',
    data: { datasets: [
      { label: 'Haut de la fourchette', data: courbe('p90'), borderColor: cva('--c-bench-expo', 0.5), borderWidth: 1, pointRadius: 0, fill: '+2', backgroundColor: cva('--c-bench-expo', 0.12) },
      { label: 'Scénario médian', data: courbe('p50'), borderColor: prevu, borderWidth: 1.5, borderDash: [4, 4], pointRadius: 0 },
      { label: 'Bas de la fourchette', data: courbe('p10'), borderColor: cva('--c-bench-expo', 0.5), borderWidth: 1, pointRadius: 0 },
      // Segments droits entre deux rapports : la performance n'est connue qu'à leurs dates
      { label: 'Réalisé', data: f.realise.map(p => ({ x: p.jour, y: p.pct, date: p.date })), borderColor: cv('--c-main'), backgroundColor: cv('--c-main'), borderWidth: 2, pointRadius: 3, clip: 6, pointFinal: '--c-main' }
    ] },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: 'nearest', axis: 'x', intersect: false },
      plugins: { legend: { display: false }, tooltip: { callbacks: {
        title: i => (i.length ? `Jour ${i[0].parsed.x}` : ''),
        label: c => ` ${c.dataset.label} : ${pct(c.parsed.y)}${c.raw.date ? ` (${fmtJour(c.raw.date)})` : ''}`
      } } },
      scales: {
        x: { type: 'linear', min: 0, max: f.horizon_jours, grid: { display: false },
             ticks: { color: axe, stepSize: f.horizon_jours > 42 ? 21 : 5, maxRotation: 0, callback: x => (x === 0 ? 'Départ' : `${x} j`) } },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: axe, maxTicksLimit: 5, callback: y => `${fmtQuantite(y)}\u00a0%` } }
      }
    }
  });
}

// --- Contributions depuis le dernier mercredi (calculées par comparaison.py) ---
const MAX_CONTRIBUTIONS = 6;
const SANS_REFERENCE = 'Pas encore de rapport du mercredi précédent, ou d’avant, à comparer.';
// Le rapport de référence est celui du mercredi, sauf s'il n'y en a pas eu ce jour-là : le jour est donc toujours nommé
const jourReference = r => `${new Date(r.moment).toLocaleDateString('fr-FR', { weekday: 'long' })} ${fmtMoment(r.moment)}`;

function renderContributions() {
  const comp = (appState.derived || {}).comparaison || {}, c = comp.contributions;
  const liste = document.getElementById('contributions-liste');
  document.getElementById('contributions-sous-titre').textContent = comp.precedent
    ? `Effet des cours en euros, depuis le ${jourReference(comp.precedent)}` : SANS_REFERENCE;
  if (!c) {
    liste.innerHTML = comp.precedent ? '<p class="accueil-vide">Détail impossible : le fichier de ce rapport n’est plus disponible, ou un cours y manque.</p>' : '';
    return;
  }
  const somme = l => l.reduce((s, x) => s + x.effet, 0);
  // Une ligne de plus que la limite ne vaut pas un regroupement « Autres lignes »
  const n = c.lignes.length > MAX_CONTRIBUTIONS + 1 ? MAX_CONTRIBUTIONS : c.lignes.length;
  const visibles = c.lignes.slice(0, n), autres = c.lignes.slice(n);
  const rangs = [...visibles, ...(autres.length ? [{ nom: `${autres.length} autres lignes`, effet: somme(autres) }] : [])];
  if (Math.abs(c.mouvements) >= 0.5) rangs.push({ nom: 'Achats, ventes et versements', aide: 'Achats, ventes, versements, retraits, dividendes, et variation des titres achetés ou vendus entre les deux rapports', effet: c.mouvements, mouvement: true });
  const max = Math.max(...rangs.map(r => Math.abs(r.effet)), 1);
  const barre = r => {
    const largeur = Math.abs(r.effet) / max * 50, couleur = r.mouvement ? 'var(--c-bench)' : (r.effet < 0 ? 'var(--c-neg)' : 'var(--c-pos)');
    return `<span class="contribution-barre"><i style="width:${largeur.toFixed(1)}%;${r.effet < 0 ? 'right' : 'left'}:50%;background:${couleur};"></i></span>`;
  };
  const montant = v => fmtGain(Math.round(v) || 0, x => formatEuro(x, 0));
  const total = c.cours + c.mouvements;
  liste.innerHTML = rangs.map(r => {
    const contenu = `<span title="${escapeHtml(r.aide || r.nom)}">${escapeHtml(r.nom)}</span>${barre(r)}<span>${r.mouvement ? avecSigne(r.effet, formatEuro(r.effet, 0)) : montant(r.effet)}</span>`;
    return r.ticker ? `<button type="button" class="contribution" data-ticker="${escapeHtml(r.ticker)}">${contenu}</button>` : `<div class="contribution">${contenu}</div>`;
  }).join('') + `<div class="contribution contribution-total"><span>Variation de la valeur totale</span><span></span><span>${montant(total)}</span></div>`;
}

document.getElementById('contributions-liste').addEventListener('click', (e) => {
  const ligne = e.target.closest('[data-ticker]');
  if (ligne) ouvrirFiche(ligne.dataset.ticker);
});

// --- À surveiller ---
// Type d'alerte (alertes.py) : libellé, et ce qui s'ouvre au clic, la fiche de la ligne ou un bloc (fragment de titre, comme
// dans recherche.js)
const TYPES_ALERTE = {
  perte: { libelle: 'Perte', fiche: true },
  core: { libelle: 'Part Core', bloc: 'allocation core' },
  surchauffe: { libelle: 'Surchauffe', bloc: 'surchauffe' },
  volatilite: { libelle: 'Volatilité', fiche: true },
  redondance: { libelle: 'Redondance', bloc: 'correlations entre' },
  liquidites: { libelle: 'Liquidités', bloc: 'reequilibrage' },
  cible: { libelle: 'Hors cible', bloc: 'reequilibrage' }
};
const MAX_ALERTES = 6;

function renderAlertes() {
  const alertes = (appState.derived || {}).alertes, liste = document.getElementById('alertes-liste');
  const resume = document.getElementById('alertes-resume');
  renderChat();
  if (!Array.isArray(alertes)) {
    resume.textContent = 'Alertes indisponibles : aucune position dans le rapport.';
    liste.innerHTML = '';
    return;
  }
  const hautes = alertes.filter(a => a.gravite === 'haute').length;
  resume.textContent = alertes.length
    ? `${alertes.length} alerte${alertes.length > 1 ? 's' : ''}, ${hautes ? `dont ${hautes}` : 'aucune'} de gravité haute. Cliquez pour ouvrir la fiche ou le bloc concerné.`
    : 'Seuils et cible Core : page Réglages. Cibles par ligne : page Simulateur.';
  if (!alertes.length) {
    const core = isNum(((appState.derived || {}).core_info || {}).pct_core) ? ' et la part Core est dans sa cible' : '';
    liste.innerHTML = `<p class="accueil-vide">Aucune alerte : aucun seuil n’est franchi${core}.</p>`;
    return;
  }
  remplirListe(liste, alertes.map((a, i) => {
    const type = TYPES_ALERTE[a.type] || {}, bloc = type.bloc && blockByTitle(type.bloc);
    const cible = type.fiche ? `Ouvrir la fiche de ${a.nom}` : (bloc ? `Ouvrir ${bloc.tabTitle} › ${bloc.title}` : '');
    return `<button type="button" class="alerte-ligne" data-alerte="${i}" data-ticker="${escapeHtml(a.ticker)}" data-ticker-lie="${escapeHtml(a.ticker_lie)}"${cible ? ` title="${escapeHtml(cible)}"` : ''}>
      <span class="pill-badge ${a.gravite === 'haute' ? 'pill-fort' : 'pill-amber'}">${a.gravite === 'haute' ? 'Haute' : 'Moyenne'}</span>
      <span class="alerte-texte">${escapeHtml(typographie(a.message))}</span>
      <span class="alerte-type">${escapeHtml(type.libelle || a.type)} ›</span>
    </button>`;
  }), MAX_ALERTES);
}

document.getElementById('alertes-liste').addEventListener('click', (e) => {
  const ligne = e.target.closest('[data-alerte]');
  if (ligne) ouvrirAlerte(((appState.derived || {}).alertes || [])[Number(ligne.dataset.alerte)]);
});

function ouvrirAlerte(a) {
  const type = a && TYPES_ALERTE[a.type];
  if (!type) return;
  if (type.fiche) { ouvrirFiche(a.ticker); return; }
  const bloc = blockByTitle(type.bloc);
  if (bloc) goToResult({ tab: bloc.tab, block: bloc.target, ticker: a.ticker, tickerLie: a.ticker_lie });
}

// --- Depuis le dernier mercredi (calculé par comparaison.py) ---
const MAX_LIGNES = 4, MAX_ALERTES_CHANGEES = 3;

function texteLigneChangee(l, sens) {
  const nom = l.liquidites ? 'Liquidités' : `${l.nom} (${l.ticker})`;
  const qte = v => (l.liquidites ? formatEuro(v, 0) : fmtQuantite(v));
  if (sens !== 'modifiees') return `${nom} : ${qte(sens === 'ajoutees' ? l.quantite_apres : l.quantite_avant)}${l.liquidites ? '' : ' titres'}`;
  const parts = [];
  if (l.quantite_avant !== l.quantite_apres) parts.push(`${l.liquidites ? '' : 'quantité '}${qte(l.quantite_avant)} → ${qte(l.quantite_apres)}`);
  const pa = formatPrix(l.prix_achat_avant), pb = formatPrix(l.prix_achat_apres);
  if (!l.liquidites && pa !== pb) parts.push(`prix d’achat ${pa} → ${pb}`);
  return `${nom} : ${parts.join(', ') || 'prix d’achat ajusté'}`;
}

function renderDepuisDernierRapport() {
  const c = (appState.derived || {}).comparaison || {}, prec = c.precedent;
  const sous = document.getElementById('depuis-sous-titre'), corps = document.getElementById('depuis-corps');
  const exclu = c.affiche_exclu ? ' Le rapport affiché est exclu de la courbe.' : '';
  corps.style.display = prec ? '' : 'none';
  if (!prec) {
    sous.textContent = `${SANS_REFERENCE}${exclu}`;
    return;
  }
  sous.textContent = `Comparé au rapport du ${jourReference(prec)}.${exclu}`;

  const absent = '<p class="accueil-vide">Comparaison impossible : le fichier de ce rapport n’est plus disponible.</p>';
  const rangee = (pastille, classe, texte) => `<div class="changement"><span class="pill-badge ${classe}">${pastille}</span><span>${escapeHtml(texte)}</span></div>`;
  const remplir = (id, lignes, max, vide) => {
    const el = document.getElementById(id);
    if (!lignes) el.innerHTML = absent;
    else if (!lignes.length) el.innerHTML = `<p class="accueil-vide">${vide}</p>`;
    else remplirListe(el, lignes, max);
  };
  const L = c.lignes, A = c.alertes;
  remplir('depuis-lignes', L && [
    ...L.ajoutees.map(l => rangee('Ajoutée', 'pill-neutral', texteLigneChangee(l, 'ajoutees'))),
    ...L.retirees.map(l => rangee('Retirée', 'pill-neutral', texteLigneChangee(l, 'retirees'))),
    ...L.modifiees.map(l => rangee('Modifiée', 'pill-neutral', texteLigneChangee(l, 'modifiees')))
  ], MAX_LIGNES, 'Aucune ligne ajoutée, retirée ou modifiée.');
  const alerte = a => (a.type === 'core' ? 'Part Core hors cible' : `${(TYPES_ALERTE[a.type] || {}).libelle || a.type} : ${a.nom}`);
  remplir('depuis-alertes', A && [
    ...A.nouvelles.map(a => rangee('Nouvelle', a.gravite === 'haute' ? 'pill-fort' : 'pill-amber', alerte(a))),
    ...A.resolues.map(a => rangee('Résolue', 'pill-neutral', alerte(a)))
  ], MAX_ALERTES_CHANGEES, 'Aucune alerte nouvelle ou résolue.');
}

// Copie du rapport pour une IA : le texte est rédigé et copié par Python, avec la stratégie et les notes du moment
const btnCopierIa = document.getElementById('btn-copier-ia');
btnCopierIa.addEventListener('click', async () => {
  if (!window.pywebview || !window.pywebview.api) return;
  const texte = document.getElementById('btn-copier-ia-texte'), libelle = texte.textContent;
  btnCopierIa.disabled = true;
  let res = null;
  try {
    res = await window.pywebview.api.copy_report_for_ai(document.getElementById('copie-masquer').checked);
  } catch (err) {
    console.error('[Copie pour l’IA]', err);
  }
  if (res && res.success) texte.textContent = res.masque ? '✓ Copié sans montants' : '✓ Copié avec les montants';
  else alert((res && res.error) || ERREUR_INTERNE);
  setTimeout(() => { texte.textContent = libelle; btnCopierIa.disabled = false; }, res && res.success ? 2500 : 0);
});
