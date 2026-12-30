// --- PAGE CRYPTO : hors stratégie, rapport séparé généré uniquement à la demande ---
// (cryptoChart et cryptoState sont déclarés dans core.js)

async function loadCrypto() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_crypto) return;
  try {
    const res = await window.pywebview.api.get_crypto();
    cryptoState.charge = true;
    if (res && res.ok) cryptoState.data = res.data;
    signalerErreur('crypto', res && res.ok ? null : (res && res.error) || ERREUR_INTERNE, res && res.detail);
  } catch (err) {
    console.error('[Crypto]', err);
  }
  renderCrypto();
}


function renderCrypto() {
  const d = cryptoState.data;
  const m = (d && d.metriques) || {};
  const setTxt = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };

  const coursDu = d && typeof d.date_cours === 'string' ? ` · cours du ${fmtJour(d.date_cours)}` : '';
  setTxt('crypto-date', d ? `Rapport du ${fmtMoment(d.genere_le || d.date)}${coursDu}` : 'Aucun rapport');
  const alerte = document.getElementById('crypto-avertissement');
  if (alerte) {
    alerte.textContent = ((d && d.avertissements) || []).join(' ');
    alerte.classList.toggle('visible', !!alerte.textContent);
  }
  ecrireChiffre('crypto-kpi-valeur', formatEuro(m.valeur_totale, 0));
  setTxt('crypto-kpi-perf', fmtPctSigne(m.performance_pct));
  document.getElementById('crypto-kpi-perf').className = `kpi-badge ${classeVariation(m.performance_pct)}`;
  setTxt('crypto-kpi-pv', isNum(m.plus_value) ? `${avecSigne(m.plus_value, formatEuro(m.plus_value, 0))}` : '—');
  setTxt('crypto-kpi-achat', formatEuro(m.valeur_achat, 0));
  ecrireChiffre('crypto-kpi-vol', fmtPct(m.volatilite_pct, 1));
  setTxt('crypto-kpi-var', fmtPct(m.var95_pct));
  ecrireChiffre('crypto-kpi-dd', fmtPct(m.max_drawdown, 1));
  setTxt('crypto-kpi-periode', d && d.periode ? fmtPeriode(d.periode) : '—');
  const pv = document.getElementById('crypto-kpi-pv');
  if (pv) pv.style.color = couleurGain(m.plus_value);

  // Tableau
  const tbody = document.getElementById('crypto-tbody');
  if (tbody) {
    const positions = (d && d.positions) || [];
    if (!d) {
      tbody.innerHTML = `<tr><td colspan="10" style="text-align:center; color:var(--text-muted); padding:24px;">
        Aucun rapport crypto. Cliquez sur « Générer le rapport crypto ».</td></tr>`;
    } else if (!positions.length) {
      tbody.innerHTML = `<tr><td colspan="10" style="text-align:center; color:var(--text-muted); padding:24px;">
        Aucune ligne crypto dans positions.csv (type « crypto » ou secteur « Crypto »).</td></tr>`;
    } else {
      tbody.innerHTML = positions.map(p => `
        <tr${p.erreur ? ` title="${escapeHtml(p.erreur)}"` : ''}>
          <td style="font-weight:500;">${escapeHtml(p.ticker)}</td>
          <td>${escapeHtml(p.nom)}</td>
          <td>${fmtQuantite(p.quantite)}</td>
          <td>${formatPrix(p.prix_achat)}</td>
          <td>${p.erreur ? '<span class="val-ecart">indisponible</span>' : formatPrix(p.prix_actuel)}</td>
          <td style="font-weight:500;">${formatEuro(p.valeur)}</td>
          <td>${fmtPct(p.poids_crypto_pct, 1)}</td>
          <td style="font-weight:500; color:${couleurGain(p.performance_pct)};">${fmtPctSigne(p.performance_pct)}</td>
          <td>${fmtPct(p.volatilite_pct, 1)}</td>
          <td>${fmtPct(p.max_drawdown, 1)}</td>
        </tr>`).join('');
    }
  }

  // Courbe de valeur
  const canvas = document.getElementById('cryptoChart');
  if (!canvas) return;
  if (cryptoChart) { cryptoChart.destroy(); cryptoChart = null; }
  const courbe = (d && d.courbe) || {};
  const dates = courbe.dates || [], valeurs = courbe.valeurs || [];
  if (dates.length < 2) return;
  const ej = etendueJours(dates), dernier = valeurs.length - 1;
  const couleur = couleurCourbe(isNum(valeurs[0]) && isNum(valeurs[dernier]) ? valeurs[dernier] - valeurs[0] : null);  // selon la période affichée
  decrireGraphique('cryptoChart', `Valeur des cryptos : ${formatEuro(valeurs[0], 0)} le ${fmtJour(dates[0])}, ${formatEuro(valeurs[dernier], 0)} le ${fmtJour(dates[dernier])}`);
  cryptoChart = new Chart(canvas.getContext('2d'), {
    type: 'line',
    data: {
      labels: dates,
      datasets: [{
        label: 'Crypto',
        data: valeurs,
        borderColor: cv(couleur),
        backgroundColor: degrade(couleur),
        pointFinal: couleur,
        borderWidth: 2.2,
        fill: 'start',
        pointRadius: 0,
        tension: 0.2,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: 10 } },
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: c => ` ${formatEuro(c.parsed.y, 0)}` } },
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: cv('--c-axe'), maxTicksLimit: 8, callback: (v, i) => fmtDateAxe(dates[i], ej) } },
        y: { grid: { color: cv('--c-grid') }, ticks: { color: cv('--c-axe'), callback: v => formatEuro(v, 0) } },
      },
    },
  });
}

// Bouton « Générer le rapport crypto » : seule façon de calculer la crypto
const btnCrypto = document.getElementById('btn-refresh-crypto');
const txtCrypto = document.getElementById('btn-refresh-crypto-text');
if (btnCrypto) {
  btnCrypto.addEventListener('click', async () => {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.refresh_crypto) return;
    btnCrypto.disabled = true;
    const arreterChrono = chronometrer(txtCrypto);
    try {
      const res = await window.pywebview.api.refresh_crypto().finally(arreterChrono);
      if (res && res.ok) {
        cryptoState.data = res.data;
        cryptoState.charge = true;
        txtCrypto.textContent = '✓ À jour';
        signalerErreur('crypto', null);
        renderCrypto();
      } else {
        txtCrypto.textContent = '⚠️ Échec';
        signalerErreur('crypto', (res && res.error) || ERREUR_INTERNE, res && res.detail);
      }
    } catch (err) {
      console.error(err);
      txtCrypto.textContent = '⚠️ Échec';
      signalerErreur('crypto', ERREUR_INTERNE, String(err));
    }
    setTimeout(() => { txtCrypto.textContent = 'Générer le rapport crypto'; btnCrypto.disabled = false; }, 3000);
  });
}
