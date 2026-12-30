// Initialisation
window.addEventListener('pywebviewready', () => {
  loadDataFromPython();
});

if (window.pywebview && window.pywebview.api) {
  loadDataFromPython();
}
