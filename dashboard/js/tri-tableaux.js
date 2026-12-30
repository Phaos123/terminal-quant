// 3 bis. TRI DES TABLEAUX (clic sur l'en-tête : croissant → décroissant → ordre par défaut)
const sortState = {};  // un état { key, dir } par tableau, déclaré dans le fichier de sa page
const texteNombre = v => String(v || '').replace(/ /g, '').replace(/,/g, '.');  // « 1 234,5 » → « 1234.5 », comme Python
const toNum = v => {
  if (isNum(v)) return v;
  if (typeof v === 'string' && v.trim() !== '') {
    const n = Number(texteNombre(v));
    return isFinite(n) ? n : null;
  }
  return null;
};

// Tri stable ; les valeurs absentes restent toujours en fin de liste, quel que soit le sens
function sortRows(rows, state, accessors, defaultCmp) {
  if (!state.key) return defaultCmp ? [...rows].sort(defaultCmp) : [...rows];
  const get = accessors[state.key];
  const vide = v => v === null || v === undefined || v === '' || (typeof v === 'number' && !isFinite(v));
  return rows.map((r, i) => ({ r, i })).sort((x, y) => {
    const a = get(x.r), b = get(y.r);
    if (vide(a) && vide(b)) return x.i - y.i;
    if (vide(a)) return 1;
    if (vide(b)) return -1;
    const c = (typeof a === 'number' && typeof b === 'number') ? a - b
      : String(a).localeCompare(String(b), 'fr', { sensitivity: 'base', numeric: true });
    return c !== 0 ? c * state.dir : x.i - y.i;
  }).map(o => o.r);
}

function refreshSortIndicators(tableId, stateKey, cols) {
  const st = sortState[stateKey];
  document.querySelectorAll(`#${tableId} thead th`).forEach((th, i) => {
    if (!cols[i]) return;
    th.setAttribute('aria-sort', st.key === cols[i] ? (st.dir === 1 ? 'ascending' : 'descending') : 'none');
  });
}

function setupSortableTable(tableId, stateKey, cols, redraw) {
  document.querySelectorAll(`#${tableId} thead th`).forEach((th, i) => {
    const key = cols[i];
    if (!key) return;
    th.classList.add('sortable');
    th.setAttribute('tabindex', '0');
    th.title = 'Cliquer pour trier : croissant, décroissant, puis ordre par défaut';
    const toggle = () => {
      const st = sortState[stateKey];
      if (st.key !== key) { st.key = key; st.dir = 1; }
      else if (st.dir === 1) { st.dir = -1; }
      else { st.key = null; st.dir = 1; }
      refreshSortIndicators(tableId, stateKey, cols);
      redraw();
    };
    th.addEventListener('click', toggle);
    th.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
    });
  });
  refreshSortIndicators(tableId, stateKey, cols);
}
