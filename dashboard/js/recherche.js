// 3. RECHERCHE GLOBALE : pages, blocs et actifs (ticker, nom, secteur, zone)
const searchInput = document.getElementById('top-search-input');
const searchDropdown = document.getElementById('search-dropdown');
const searchContainer = document.getElementById('search-assistant-container');

// Insensible à la casse, aux accents, aux _ ' - /
const normSearch = s => String(s ?? '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
  .replace(/[_'’\-\/]+/g, ' ').replace(/\s+/g, ' ').trim();

// Mots-clés supplémentaires pour retrouver un bloc par ce qu'il contient
const BLOCK_SYNONYMS = [
  [/a surveiller/, 'alertes seuils perte volatilite surchauffe redondance core cible hors tolerance liquidites cash'],
  [/depuis le dernier mercredi/, 'variation semaine changement comparaison lignes ajoutees retirees modifiees alertes nouvelles resolues'],
  [/marches/, 'indices cac 40 stoxx s&p 500 vix volatilite taux euro dollar petrole brent or macro bourse'],
  [/prevu et realise/, 'prevision ecart fourchette monte carlo var depassement backtest'],
  [/ce qui a fait bouger/, 'contribution contributions lignes hausse baisse effet des cours variation gagnants perdants'],
  [/^performance$/, 'semaine 7 jours mois variation hebdomadaire evolution pourcentage'],
  [/^valeur totale$/, 'plus value gain performance portefeuille patrimoine'],
  [/face au msci world/, 'indice benchmark comparaison ecart marche'],
  [/part de liquidites/, 'cash especes livret investis'],
  [/var historique/, 'risque perte'],
  [/performance reelle/, 'twr tri rendement resultat total gain realise latent dividendes frais versements retraits indice courbe annualise journal'],
  [/gains realises par ligne/, 'plus value vente vendue latent dividendes frais resultat'],
  [/evolution|nav/, 'performance courbe evolution de la valeur historique graphique horizon portefeuille'],
  [/allocation d actifs/, 'repartition classes camembert donut cash liquidites'],
  [/allocation core/, 'jauge cible satellite coeur repartition'],
  [/exposition par secteur/, 'secteurs industrie repartition'],
  [/exposition geographique/, 'zones pays regions geo repartition'],
  [/positions detenues/, 'tableau lignes actifs titres ponderation prix achat quantite plus value performance part du risque lots fiche notes trier'],
  [/matrice risque/, 'volatilite rendement scatter nuage'],
  [/surchauffe/, 'mm50 moyenne mobile tension'],
  [/correlation/, 'heatmap diversification redondance'],
  [/poids du portefeuille/, 'treemap carte concentration'],
  [/monte carlo/, 'prevision projection cone fourchette mediane un mois simulation scenarios probabilite perte drawdown stress prudent central favorable agite'],
  [/lignes de positions/, 'edition editer csv modifier ajouter supprimer trier'],
  [/journal des transactions/, 'operations achat vente frais versement retrait division gain realise plus value saisie historique ordre'],
  [/rapprochement/, 'ecart comparer verifier quantite prix de revient liquidites controle journal'],
  [/dividendes attendus/, 'revenu dividende rendement versement yoc yield sur cout income'],
  [/simulateur/, 'poids curseur what if allocation changer'],
  [/reequilibrage/, 'cible cibles tolerance ordres achat vente apport versement repartir frais liquidites minimales allocation'],
  [/evolution entre/, 'historique rapports courbe temps suivi exclure retablir'],
  [/methodologie/, 'parametres hypotheses calcul periode explication sharpe var'],
  [/seuils/, 'alerte limite cible core surchauffe redondance configuration'],
  [/indicateurs macro/, 'previsions probabilite chance economie ocde fed taux inflation croissance pib chine etats unis petrole brent euro dollar bce impact effet secteur sensibilite hausse baisse stable'],
  [/ordres du plan/, 'seuil seuils vente achat declenche chance probabilite toucher theses propositions plan execution'],
  [/avis par ligne/, 'prevision ia assistant these probabilite invalidation conviction'],
  [/calendrier/, 'dates resultats dividende detachement bce fed evenements agenda'],
  [/bilan des avis/, 'prevision brier reussite score fiabilite'],
  [/depeches/, 'actualites news titres presse']
];

let searchBlocks = null;
function getSearchBlocks() {
  if (searchBlocks) return searchBlocks;
  const out = [];
  document.querySelectorAll('.tab-content').forEach(tab => {
    const h1 = tab.querySelector('.canvas-header h1');
    const tabTitle = h1 ? h1.textContent.trim() : tab.id;
    const subEl = tab.querySelector('.canvas-header p');
    const tabSub = subEl ? subEl.textContent.trim() : '';
    out.push({ kind: 'tab', tab: tab.id, tabTitle, title: tabTitle, sub: tabSub, target: tab.id,
               titleKey: normSearch(tabTitle), key: normSearch(`${tabTitle} ${tabSub} page onglet vue`) });
    const add = (el, title, sub, prefix, i) => {
      if (!title) return;
      if (!el.id) el.id = `blk-${tab.id}-${prefix}${i}`;
      const tk = normSearch(title);
      const syn = BLOCK_SYNONYMS.filter(([re]) => re.test(tk)).map(x => x[1]).join(' ');
      out.push({ kind: 'bloc', tab: tab.id, tabTitle, title, sub, target: el.id, titleKey: tk,
                 key: normSearch(`${title} ${sub} ${syn}`) });
    };
    tab.querySelectorAll('.chart-panel, .core-gauge-panel').forEach((el, i) => {
      const h = el.querySelector('.panel-head h2'), p = el.querySelector('.panel-head p');
      add(el, el.dataset.titre || (h && h.textContent.trim()), p ? p.textContent.trim() : '', 'p', i);
    });
    tab.querySelectorAll('.kpi-card').forEach((el, i) => {
      const h = el.querySelector('.kpi-header > span');
      add(el, h && h.textContent.trim(), '', 'k', i);
    });
  });
  searchBlocks = out;
  return out;
}

// Chaque bloc n'existe que dans une page : son titre suffit à le trouver
function blockByTitle(fragment) {
  return getSearchBlocks().find(b => b.kind === 'bloc' && b.titleKey.includes(fragment)) || null;
}

// Où apparaît un actif ? (page + bloc), d'après les données réellement affichées
function getTickerOccurrences(ticker, pos) {
  const occ = [];
  const d = appState.derived || {}, data = appState.data || {};
  const add = (fragment, detail, extra) => {
    const b = blockByTitle(fragment);
    if (b) occ.push(Object.assign({ tab: b.tab, tabTitle: b.tabTitle, block: b.target, blockTitle: b.title, detail, ticker }, extra || {}));
  };
  const isCash = ticker.toUpperCase() === 'CASH';
  if ((d.alertes || []).some(a => a.ticker === ticker || a.ticker_lie === ticker)) add('a surveiller', 'alerte en cours');
  if (isNum(pos.valeur) && pos.valeur > 0) add('allocation d actifs', 'inclus dans la répartition');
  if (pos.secteur) add('exposition par secteur', libelleClasse(pos.secteur));
  if (pos.zone_geo) add('exposition geographique', libelleClasse(pos.zone_geo));
  if (!pos.absente) add('positions detenues', 'ligne du tableau');
  if (!isCash && isNum(pos.volatilite_pct) && isNum(pos.performance_pct)) add('matrice risque', 'point du nuage volatilité / rendement');
  if ((d.surchauffe || []).some(l => l.ticker === ticker)) add('surchauffe', 'suivi MM50');
  if (d.stress && d.stress.marche.lignes.some(l => l.ticker === ticker)) add('scenarios de choc', 'effet sur la ligne');
  if ((((data.rejeu_2022 || {}).lignes) || []).some(l => l.ticker === ticker)) add('rejeu de 2022', 'variation en 2022');
  if (((data.matrice_correlation || {}).tickers || []).includes(ticker)) add('correlations entre', 'ligne et colonne de la matrice');
  if ((d.treemap || []).some(t => t.full_ticker === ticker)) add('poids du portefeuille', 'tuile du treemap', { slow: true });
  if (!isCash && isNum(pos.valeur) && pos.valeur > 0) add('simulateur de', 'curseur de poids');
  if (reequilibrage.plan && reequilibrage.plan.lignes.some(l => l.ticker === ticker)) add('reequilibrage', 'cible et écart');
  if ((((data.dividendes || {}).lignes) || []).some(l => l.ticker === ticker && l.statut !== 'indisponible')) add('dividendes attendus', 'ligne du tableau');
  if (newsState.charge && newsState.items.some(i => (i.tickers || []).includes(ticker))) add('depeches', 'dépêches chargées');
  if ((appState.positionsRows || []).some(r => String(r.ticker || '').trim() === ticker)) add('lignes de positions', 'ligne du fichier CSV');
  if ((((data.performance_reelle || {}).lignes) || []).some(l => l.ticker === ticker)) add('gains realises par ligne', 'résultat réel');
  if (journal.lignes.some(l => l.ticker === ticker)) add('journal des transactions', 'opérations enregistrées');
  if ((journal.rapprochement || []).some(r => r.ticker === ticker)) add('rapprochement', 'ligne comparée');
  if (previsions && previsions.theses && previsions.theses.ordres.some(o => o.ticker === ticker)) add('ordres du plan', 'seuil acté');
  if (previsions && previsions.lignes.some(l => l.ticker === ticker && (l.avis || l.fiche))) add('avis par ligne', 'thèse et avis');
  return occ;
}

function runSearch(query) {
  const tokens = normSearch(query).split(' ').filter(Boolean);
  const allBlocks = getSearchBlocks().filter(b => !document.getElementById(b.target).hidden);  // sans journal, pas de performance réelle
  if (!tokens.length) return { blocks: allBlocks.filter(b => b.kind === 'tab'), assets: [], empty: true };

  const blocks = allBlocks.map(b => {
    if (!tokens.every(t => b.key.includes(t))) return { b, s: 0 };
    let s = 1;
    if (tokens.every(t => b.titleKey.includes(t))) s = 3;
    if (b.titleKey.startsWith(tokens[0])) s += 1;
    if (b.kind === 'tab') s += 0.5;
    return { b, s };
  }).filter(x => x.s > 0).sort((a, b) => b.s - a.s).slice(0, 8).map(x => x.b);

  // Actifs : une entrée par ticker, plus les lignes vendues dont il reste une note
  const assets = [];
  [...lignesDuRapport(), ...notesSansLigne().map(n => ({ ...n, absente: true }))].forEach(p => {
    const hay = normSearch([p.ticker, p.ticker.replace(/\.[A-Za-z]{1,4}$/, ''), p.nom, p.secteur, p.zone_geo, p.type, libelleClasse(p.secteur), libelleClasse(p.zone_geo)].join(' '));
    if (!tokens.every(t => hay.includes(t))) return;
    const tk = normSearch(p.ticker), nm = normSearch(p.nom);
    let s = 1;
    if (tk === tokens[0] || tk.replace(/ [a-z]{1,4}$/, '') === tokens[0]) s = 4;
    else if (tk.startsWith(tokens[0])) s = 3;
    else if (nm.startsWith(tokens[0])) s = 2;
    assets.push({ p, s });
  });
  assets.sort((a, b) => b.s - a.s || (b.p.valeur || 0) - (a.p.valeur || 0));
  return { blocks, assets: assets.map(x => Object.assign({ score: x.s }, x.p)), empty: false };
}

let searchNavItems = [], searchNavIdx = -1;

function renderSearch(query) {
  const { blocks, assets, empty } = runSearch(query);
  const blocksHtml = blocks.length ? `<div class="search-section-title" role="presentation">${empty ? 'Aller à une page' : 'Pages & blocs'}</div>` +
    blocks.map(b => `
      <div class="search-item" data-nav data-tab="${escapeHtml(b.tab)}" data-block="${escapeHtml(b.target)}">
        <div class="search-item-left">
          <span class="search-item-ticker">${escapeHtml(b.title)}</span>
          <span class="search-item-name">${b.kind === 'tab' ? 'Page' : 'Page ' + escapeHtml(b.tabTitle)}${b.sub ? ' • ' + escapeHtml(b.sub) : ''}</span>
        </div>
        <div class="search-item-right"><span class="pill-badge pill-neutral">${b.kind === 'tab' ? 'page' : 'bloc'}</span></div>
      </div>`).join('') : '';

  const shown = assets.slice(0, 15);
  const assetsHtml = assets.length ? `<div class="search-section-title" role="presentation">Actifs (${assets.length})</div>` + shown.map(a => {
    const occ = getTickerOccurrences(a.ticker, a);
    const perf = a.performance_pct;
    return `
      <div class="search-asset" role="group" aria-label="${escapeHtml(a.nom)}">
        <div class="search-item" data-nav data-fiche="${escapeHtml(a.ticker)}" title="Ouvrir la fiche">
          <div class="search-item-left">
            <span class="search-item-ticker">${escapeHtml(a.ticker)}</span>
            <span class="search-item-name">${escapeHtml(a.nom)} • ${a.absente ? 'note d’une ligne absente du rapport' : escapeHtml(libelleClasse(a.secteur))}</span>
          </div>
          <div class="search-item-right">
            <div style="font-weight:500; font-size:0.85rem;">${formatEuro(a.valeur)}</div>
            <div style="font-size:0.75rem; font-weight:500;">${fmtGain(perf, v => fmtPct(v, 2))}</div>
          </div>
        </div>
        <div class="search-occ">${occ.map(o => `<button type="button" class="search-chip" data-nav data-tab="${escapeHtml(o.tab)}" data-block="${escapeHtml(o.block)}" data-ticker="${escapeHtml(o.ticker)}" ${o.slow ? 'data-slow="1"' : ''} title="${escapeHtml(o.detail)}"><b>${escapeHtml(o.tabTitle)}</b> › ${escapeHtml(o.blockTitle.replace(/\s*\(.*\)\s*$/, ''))}</button>`).join('')}</div>
      </div>`;
  }).join('') + (assets.length > shown.length ? `<div class="search-empty">+ ${assets.length - shown.length} autres actifs : affinez la recherche</div>` : '') : '';

  let html;
  if (!blocks.length && !assets.length) {
    html = `<div class="search-empty">Aucun résultat pour « ${escapeHtml(query)} ».<br>Essayez un ticker, un nom, un secteur ou un bloc (exposition, corrélation, treemap…).</div>`;
  } else {
    html = (assets.length && assets[0].score >= 3) ? assetsHtml + blocksHtml : blocksHtml + assetsHtml;
  }
  searchDropdown.innerHTML = html;
  searchDropdown.classList.add('open');
  searchInput.setAttribute('aria-expanded', 'true');
  // Le focus reste dans le champ : les flèches désignent un résultat, annoncé par aria-activedescendant
  searchNavItems = [...searchDropdown.querySelectorAll('[data-nav]')];
  searchNavItems.forEach((el, i) => { el.id = `resultat-${i}`; el.tabIndex = -1; el.setAttribute('role', 'option'); el.setAttribute('aria-selected', 'false'); });
  setSearchActive(-1);
}

function closeSearch() {
  searchDropdown.classList.remove('open');
  searchInput.setAttribute('aria-expanded', 'false');
  setSearchActive(-1);
}

function setSearchActive(i) {
  searchNavIdx = i;
  searchNavItems.forEach((el, j) => { el.classList.toggle('active', j === i); el.setAttribute('aria-selected', String(j === i)); });
  const el = searchNavItems[i];
  if (el) { searchInput.setAttribute('aria-activedescendant', el.id); el.scrollIntoView({ block: 'nearest' }); }
  else searchInput.removeAttribute('aria-activedescendant');
}

function flashEl(el) {
  if (!el) return;
  el.classList.remove('search-flash');
  void el.offsetWidth; // relance l'animation
  el.classList.add('search-flash');
  setTimeout(() => el.classList.remove('search-flash'), 2400);
}

// Éléments du bloc qui représentent précisément le ticker (ligne, tuile, en-tête de heatmap…)
function findTickerTargets(block, ticker) {
  if (!block) return [];
  const out = [];
  block.querySelectorAll('tbody tr').forEach(tr => {
    const c = tr.querySelector('td');
    if (c && c.textContent.trim() === ticker) out.push(tr);
  });
  block.querySelectorAll('.list-item-row').forEach(r => {
    const s = r.querySelector('span');
    if (s && s.textContent.trim() === ticker) out.push(r);
  });
  block.querySelectorAll('.alerte-ligne').forEach(b => { if (b.dataset.ticker === ticker || b.dataset.tickerLie === ticker) out.push(b); });
  block.querySelectorAll('.treemap-tile').forEach(t => {
    if ((t.getAttribute('title') || '').startsWith(ticker + ' (')) out.push(t);
  });
  const ct = ((appState.data || {}).matrice_correlation || {}).tickers || [];
  if (ct.includes(ticker)) {
    const label = shortenTickers(ct)[ct.indexOf(ticker)];
    block.querySelectorAll('th.heatmap-th').forEach(th => { if (th.textContent.trim() === label) out.push(th); });
  }
  return out;
}

// Affiche l'infobulle du point correspondant dans le nuage Risque / Performance
function highlightScatterPoint(block, ticker) {
  try {
    if (!block || !block.querySelector('#riskScatterChart') || !scatterChart) return;
    const i = scatterChart.data.datasets[0].data.findIndex(d => d.ticker === ticker);
    if (i < 0) return;
    const el = scatterChart.getDatasetMeta(0).data[i];
    const act = [{ datasetIndex: 0, index: i }];
    scatterChart.setActiveElements(act);
    scatterChart.tooltip.setActiveElements(act, { x: el.x, y: el.y });
    scatterChart.update();
    setTimeout(() => {
      scatterChart.setActiveElements([]);
      scatterChart.tooltip.setActiveElements([], { x: 0, y: 0 });
      scatterChart.update();
    }, 3500);
  } catch (err) { console.warn('[Recherche] point non surligné', err); }
}

function goToResult(r) {
  closeSearch();
  switchTab(r.tab);
  setTimeout(() => {
    const block = document.getElementById(r.block || r.tab);
    // tickerLie : seconde ligne d'une paire (alerte de redondance)
    const targets = [r.ticker, r.tickerLie].filter(Boolean).flatMap(t => findTickerTargets(block, t));
    const focusEl = targets[0] || block;
    if (block) { block.tabIndex = -1; block.focus({ preventScroll: true }); }  // Tab continue depuis le bloc trouvé
    if (focusEl) focusEl.scrollIntoView({ behavior: 'smooth', block: targets[0] ? 'center' : 'start' });
    if (targets.length) targets.forEach(flashEl); else flashEl(block);
    if (r.ticker) highlightScatterPoint(block, r.ticker);
  }, r.slow ? 450 : 80); // le treemap est redessiné à l'affichage de la page
}

// En se fermant, la fiche rend le focus au champ de recherche : la liste ne doit pas se rouvrir pour autant
let focusRendu = false;
function ouvrirFicheDepuisRecherche(ticker) {
  closeSearch();
  focusRendu = document.activeElement === searchInput;
  ouvrirFiche(ticker);
}

if (searchInput && searchDropdown) {
  searchInput.addEventListener('input', () => renderSearch(searchInput.value));
  searchInput.addEventListener('focus', () => {
    if (focusRendu) focusRendu = false;
    else renderSearch(searchInput.value);
  });
  searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!searchDropdown.classList.contains('open')) renderSearch(searchInput.value);
      if (!searchNavItems.length) return;
      const step = e.key === 'ArrowDown' ? 1 : -1;
      setSearchActive((searchNavIdx + step + searchNavItems.length) % searchNavItems.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const el = searchNavItems[searchNavIdx >= 0 ? searchNavIdx : 0];
      if (el) el.click();
    } else if (e.key === 'Escape') {
      closeSearch();
      searchInput.blur();
    }
  });
  searchDropdown.addEventListener('click', (e) => {
    const el = e.target.closest('[data-nav]');
    if (!el) return;
    e.stopPropagation();
    if (el.dataset.fiche) { ouvrirFicheDepuisRecherche(el.dataset.fiche); return; }
    goToResult({ tab: el.dataset.tab, block: el.dataset.block, ticker: el.dataset.ticker || null, slow: el.dataset.slow === '1' });
  });
  // Un clic dans la liste ne retire pas le focus du champ ; la liste se ferme quand il en sort (Tab, clic ailleurs)
  searchDropdown.addEventListener('mousedown', (e) => e.preventDefault());
  searchContainer.addEventListener('focusout', (e) => { if (!searchContainer.contains(e.relatedTarget)) closeSearch(); });
  document.addEventListener('click', (e) => {
    if (!searchContainer.contains(e.target)) closeSearch();
  });
  // Raccourci ⌘K / Ctrl+K
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (ficheEl.open && !fermerFiche()) return;
      searchInput.focus();
      searchInput.select();
      renderSearch(searchInput.value);  // champ déjà actif : pas d'événement focus
    }
  });
}
