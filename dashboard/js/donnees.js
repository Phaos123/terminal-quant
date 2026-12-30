const ERREUR_INTERNE = 'Une erreur interne est survenue. Réessayez ou relancez l’application.';

// 4. CHARGEMENT ET HYDRATATION DES DONNÉES DEPUIS PYTHON
// Lignes de positions.csv ; un fichier illisible est signalé dans le tableau, jamais présenté comme vide
async function chargerLignesPositions() {
  if (!window.pywebview.api.get_positions_rows) return;
  if (appState.positionsEnAttente) return;  // modifications affichées mais pas encore enregistrées : ne pas les perdre
  try {
    appState.positionsRows = await window.pywebview.api.get_positions_rows();
    appState.positionsErreur = null;
  } catch (err) {
    console.error('[positions.csv]', err);
    appState.positionsRows = [];
    appState.positionsErreur = (err && err.message) || 'positions.csv est illisible.';
  }
  renderEditorTable();
}

// Bandeau « positions modifiées » : la comparaison avec le rapport affiché est faite par Python, donc encore juste après
// un redémarrage, une modification annulée ou un changement fait hors de l'application
async function verifierRapportDepasse() {
  if (!(window.pywebview && window.pywebview.api && window.pywebview.api.rapport_depasse)) return;
  try {
    appState.rapportDepasse = await window.pywebview.api.rapport_depasse();
  } catch (err) {
    console.error('[Rapport dépassé ?]', err);
  }
  renderStatusBanner();
}

async function loadDataFromPython() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const res = await window.pywebview.api.get_data();
    if (!res || !res.data) throw new Error('réponse vide');
    appState.data = res.data;
    appState.derived = res.derived;
    appState.status = res.status;
    afficherDateRapport(res.data);
    hydrateAllViews();
    signalerErreur('chargement', null);
  } catch (err) {
    console.error('[PyWebView] Erreur initialisation :', err);
    if (!appState.data) document.getElementById('header-date').textContent = 'Données indisponibles';
    signalerErreur('chargement', `${appState.data ? 'certains chiffres n’ont pas pu être affichés' : 'le rapport n’a pas pu être lu'}. Cliquez sur « Actualiser le rapport » ou relancez l’application.`, String(err));
  }
  chargerNotes();
  // Positions pour l'édition : chargées même si le rapport ne l'a pas été
  await chargerLignesPositions();
  await verifierRapportDepasse();
  await chargerJournal();
}

// Bouton 'Actualiser le rapport'
const btnRefresh = document.getElementById('btn-refresh-report');
const txtRefresh = document.getElementById('btn-refresh-text');

if (btnRefresh) {
  btnRefresh.addEventListener('click', async () => {
    if (!window.pywebview || !window.pywebview.api) return;

    btnRefresh.disabled = true;
    const arreterChrono = chronometrer(txtRefresh);  // un calcul complet peut durer plusieurs minutes
    btnRefresh.classList.remove('success', 'error');

    try {
      const resp = await window.pywebview.api.refresh_report().finally(arreterChrono);
      if (resp && resp.success && resp.payload) {
        txtRefresh.textContent = "✓ À jour";
        btnRefresh.classList.add('success');

        appState.data = resp.payload.data;
        appState.derived = resp.payload.derived;
        appState.status = resp.payload.status;
        signalerErreur('rapport', null);
        signalerErreur('chargement', null);
        newsState.charge = false;  // les lignes ont pu changer : dépêches redemandées dès que leur bloc est affiché
        chargerActualitesSiVisibles();

        afficherDateRapport(resp.payload.data);
        hydrateAllViews();

        await chargerLignesPositions();
        await verifierRapportDepasse();
      } else {
        txtRefresh.textContent = "⚠️ Échec calcul";
        btnRefresh.classList.add('error');
        signalerErreur('rapport', (resp && resp.error) || ERREUR_INTERNE, resp && resp.detail);
      }
    } catch (err) {
      console.error(err);
      signalerErreur('rapport', ERREUR_INTERNE, String(err));
      txtRefresh.textContent = "⚠️ Échec calcul";
      btnRefresh.classList.add('error');
    }

    setTimeout(() => {
      txtRefresh.textContent = "Actualiser le rapport";
      btnRefresh.disabled = false;
      btnRefresh.classList.remove('success', 'error');
    }, 3000);
  });
}

// Export de positions.csv : la copie est faite par Python (un lien de téléchargement remplacerait l'interface par le fichier)
const btnExport = document.getElementById('btn-export-csv');
if (btnExport) {
  btnExport.addEventListener('click', async () => {
    if (!window.pywebview || !window.pywebview.api) return;
    btnExport.disabled = true;  // une seule boîte d'enregistrement à la fois
    try {
      const res = await window.pywebview.api.export_positions_csv();
      if (!res || (!res.success && !res.annule)) alert((res && res.error) || 'Export impossible.');
    } catch (err) {
      alert((err && err.message) || 'Export impossible.');
    } finally {
      btnExport.disabled = false;
    }
  });
}

// 5. HYDRATATION DE TOUTES LES PAGES (la crypto a son propre rapport, chargé à l'ouverture de sa page)

function hydrateAllViews() {
  if (!appState.data) return;

  hydrateAccueil();
  hydratePositions();
  hydratePerformance();
  hydrateRisque();
  hydrateSimulateur();
  hydrateReglages();
  renderMonteCarlo();
  chargerMacro(false);
  chargerPrevisions();
  renderNotesSansLigne();
  rafraichirFiche();
  loadHistory();
}
