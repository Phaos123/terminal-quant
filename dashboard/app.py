# -*- coding: utf-8 -*-
"""
Terminal Quant — Portfolio Dashboard Desktop (pywebview + HTML/CSS/JS)
Interface native macOS, 100 % locale, sans CDN. Python 3.9+.
"""
from __future__ import annotations

import sys
from pathlib import Path

# La racine du projet doit être importable ; `config` n'utilise que la stdlib, on peut donc
# relancer dans le venv AVANT d'importer webview (absent du Python système).
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dashboard import config  # noqa: E402

config.relancer_dans_le_venv()

import json  # noqa: E402
import logging  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import webbrowser  # noqa: E402
from contextlib import nullcontext  # noqa: E402
from urllib.parse import urlparse  # noqa: E402
from datetime import date  # noqa: E402
from typing import Any  # noqa: E402

try:
    import webview  # noqa: E402
except ImportError:
    sys.exit("❌ Module « webview » introuvable : le venv est absent ou cassé.\n"
             "   Lancez « outils/Réparer (nouveau Mac).command ».")

from dashboard import (  # noqa: E402
    actualites,
    cibles,
    import_courtier,
    macro,
    notes_positions,
    positions_csv,
    previsions,
    rapport_ia,
    reequilibrage,
    transactions,
)
from dashboard.alertes import alertes_du_rapport  # noqa: E402
from dashboard.comparaison import comparer_au_precedent  # noqa: E402
from dashboard.io_utils import copier_presse_papiers  # noqa: E402
from dashboard.lignes import construire_lignes  # noqa: E402
from dashboard.prevu_realise import performances, prevu_realise  # noqa: E402
from dashboard.stress_tests import scenarios  # noqa: E402
from dashboard.data_loader import (  # noqa: E402
    RapportError,
    calculer_core_satellite,
    calculer_liquidites,
    calculer_profil_risque,
    calculer_top_concentrations,
    charger_dernier_rapport,
    charger_historique_rapports,
    classer_surchauffe,
    construire_treemap,
    ecart_indice,
    exclure_rapport,
    extraire_tendance_var,
    indice_exposition_egale,
    seuils_alerte,
    trouver_dernier_rapport_json,
)

log = logging.getLogger("dashboard.app")


def _donnees_vides() -> dict:
    return {"date": None, "metriques_globales": {}, "positions": [], "exposition_secteur": {},
            "exposition_zone": {}, "matrice_correlation": {}, "courbe_nav": {}, "monte_carlo": {}}


def _derives_vides() -> dict:
    return {"var_actuelle": None, "var_precedente": None, "alertes": None, "comparaison": None, "performances": {"semaine": None, "mois": None},
            "liquidites": calculer_liquidites([], 0),
            "core_info": calculer_core_satellite([], 0),
            "profil_risque": {}, "concentration_top3": None,
            "concentration_top5": None, "surchauffe": [], "seuils_alerte": seuils_alerte({}),
            "indice_exposition_egale": None, "ecart_indice": None,
            "prevu_realise": {"fourchette": None, "var": None}, "stress": None,
            "lignes": [], "treemap": [], "core_tickers": sorted(config.CORE_TICKERS),
            "secteurs_autorises": list(config.SECTEURS_AUTORISES),
            "zones_autorises": list(config.ZONES_AUTORISEES), "libelles": config.LIBELLES}


def _historique() -> list[dict]:
    """Évolution entre les rapports ; vide en cas d'erreur, qui ne doit pas masquer le rapport affiché."""
    try:
        return charger_historique_rapports()
    except Exception:  # noqa: BLE001
        log.exception("Historique des rapports indisponible")
        return []


def _age_jours(date_rapport) -> int | None:
    try:
        return (date.today() - date.fromisoformat(str(date_rapport)[:10])).days
    except ValueError:
        return None


def _prefixe_arch() -> list:
    """Sur Mac Apple Silicon, force arm64 (le venv est installé en arm64, pas pour Rosetta)."""
    if sys.platform != "darwin" or not Path("/usr/bin/arch").exists():
        return []
    try:
        sortie = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return []
    return ["/usr/bin/arch", "-arm64"] if sortie == "1" else []


def _fin_de_sortie(texte: str, n: int = 400) -> str:
    texte = (texte or "").strip()
    return texte[-n:] if texte else "aucun message"


# Ce que l'utilisateur lit quand le rapport ne peut pas être affiché ; le détail technique est renvoyé à part (`detail`)
_MESSAGES_RAPPORT = {
    "absent": "Aucun rapport pour l'instant. Cliquez sur « Actualiser le rapport » pour créer le premier.",
    "illisible": "Le dernier rapport est abîmé. Cliquez sur « Actualiser le rapport » pour en créer un nouveau.",
    "calcul": "Certains indicateurs n'ont pas pu être calculés. Cliquez sur « Actualiser le rapport » pour réessayer.",
    "inattendue": "Le rapport n'a pas pu être ouvert. Cliquez sur « Actualiser le rapport » pour en créer un nouveau.",
}
_SANS_POSITION = ("Bienvenue. Ajoutez d'abord vos lignes dans la page Positions (« Nouvelle position »), puis cliquez sur "
                  "« Actualiser le rapport ».")
_MESSAGES_RAPPORT["invalide"] = _MESSAGES_RAPPORT["illisible"]


def _echec_generateur(res: subprocess.CompletedProcess) -> dict:
    """Erreur d'un générateur : sa dernière ligne si elle est destinée à l'utilisateur (« ERREUR : … » ou calcul déjà en
    cours), sinon une phrase simple et la fin de la sortie en détail."""
    detail = _fin_de_sortie(res.stderr or res.stdout)
    derniere = ((res.stderr or "").strip().splitlines() or [""])[-1]
    if derniere.startswith("ERREUR : "):
        return {"error": derniere[len("ERREUR : "):]}
    if derniere.startswith("Une génération"):
        return {"error": derniere}
    return {"error": "Le calcul s'est arrêté de façon inattendue. Réessayez dans quelques minutes.", "detail": detail}


def _delai_depasse() -> str:
    return (f"Le calcul a dépassé {config.REFRESH_TIMEOUT_S // 60} minutes et a été arrêté. Vérifiez votre connexion "
            "internet, puis réessayez.")


_LANCEMENT_IMPOSSIBLE = "Le calcul n'a pas pu démarrer. Lancez « outils/Réparer (nouveau Mac).command », puis réessayez."


def _aucune_position() -> bool:
    """positions.csv absent ou sans ligne ; un fichier illisible n'est pas un fichier vide."""
    try:
        return not positions_csv.lire_lignes()
    except positions_csv.PositionsIllisibles:
        return False


class DashboardAPI:
    """API exposée à JavaScript (les attributs préfixés par `_` ne le sont pas)."""

    def __init__(self):
        self._cache_lock = threading.Lock()
        self._cache_cle = None
        self._cache_valeur = None
        self._refresh_lock = threading.Lock()
        self._exclus_lock = threading.Lock()
        self._csv_lock = threading.Lock()
        self._csv_version = ""  # version de positions.csv affichée par l'interface ("" : jamais lue)
        self._journal_lock = threading.Lock()
        self._journal_version = ""  # même rôle pour transactions.csv
        self._notes_lock = threading.Lock()
        self._cibles_lock = threading.Lock()
        self._previsions_lock = threading.Lock()
        self._macro_lock = threading.Lock()
        self._news_lock = threading.Lock()
        self._news_cache = None  # (horodatage monotone, résultat)
        self._crypto_lock = threading.Lock()
        self._crypto_cache_cle = None
        self._crypto_cache_valeur = None

    # --- Données ---------------------------------------------------------
    @staticmethod
    def _cle_fichier(chemin: Path | None):
        if chemin is None:
            return None
        try:
            st = chemin.stat()
        except OSError:
            return None
        return (str(chemin), st.st_mtime_ns, st.st_size)

    def get_data(self, force: bool = False) -> dict:
        """Données + calculs dérivés + `status` (erreur, avertissements, ancienneté).
        Mis en cache tant que ni le fichier de rapport ni les cibles, dont dépendent les alertes, ne changent."""
        rapport = self._cle_fichier(trouver_dernier_rapport_json())
        cle = None if rapport is None else (rapport, self._cle_fichier(config.CIBLES_FILE))
        with self._cache_lock:
            if not force and cle is not None and cle == self._cache_cle and self._cache_valeur is not None:
                return self._cache_valeur
            payload = self._construire_payload()
            self._cache_cle = cle if payload["status"]["ok"] else None
            self._cache_valeur = payload
            return payload

    def _construire_payload(self) -> dict:
        status: dict[str, Any] = {"ok": True, "error": None, "detail": None, "error_code": None, "warnings": [],
                  "report_file": None, "report_date": None, "report_age_days": None, "stale": False}
        try:
            data, avertissements, chemin_utilise = charger_dernier_rapport()
        except RapportError as exc:
            log.error("Chargement du rapport : [%s] %s", exc.code, exc)
            status.update(ok=False, error=_MESSAGES_RAPPORT.get(exc.code, _MESSAGES_RAPPORT["inattendue"]),
                          detail=None if exc.code == "absent" else str(exc), error_code=exc.code)
            if exc.code == "absent" and _aucune_position():
                status["error"] = _SANS_POSITION
            return {"data": _donnees_vides(), "derived": _derives_vides(), "status": status}
        except Exception as exc:  # noqa: BLE001 - dernier filet : l'UI doit toujours recevoir un statut
            log.exception("Erreur inattendue au chargement du rapport")
            status.update(ok=False, error=_MESSAGES_RAPPORT["inattendue"], detail=str(exc), error_code="inattendue")
            return {"data": _donnees_vides(), "derived": _derives_vides(), "status": status}

        age = _age_jours(data.get("date"))
        status.update(warnings=avertissements, report_file=chemin_utilise.name,
                      report_date=data.get("date"), report_age_days=age,
                      stale=age is not None and age > config.RAPPORT_PERIME_JOURS)
        try:
            derived = self._calculer_derives(data)
        except Exception as exc:  # noqa: BLE001
            log.exception("Erreur dans les calculs dérivés")
            derived = _derives_vides()
            status.update(ok=False, error=_MESSAGES_RAPPORT["calcul"], detail=str(exc), error_code="calcul")
        return {"data": data, "derived": derived, "status": status}

    @staticmethod
    def _calculer_derives(data: dict) -> dict:
        positions = data.get("positions", [])
        valeur_totale = data.get("metriques_globales", {}).get("valeur_totale")
        historique = _historique()
        comparaison = comparer_au_precedent(data, historique)
        var_actuelle, var_prec = extraire_tendance_var(
            data, ignorer=frozenset(r["moment"] for r in historique if r["exclu"] and r["moment"]),
            jusqu_au=(comparaison["precedent"] or {}).get("moment", "")[:10])
        top3, top5 = calculer_top_concentrations(positions, valeur_totale)
        return {
            "var_actuelle": var_actuelle,
            "var_precedente": var_prec,
            "alertes": alertes_du_rapport(data),
            "comparaison": comparaison,
            "performances": performances(data, historique),
            "liquidites": calculer_liquidites(positions, valeur_totale),
            "core_info": calculer_core_satellite(positions, valeur_totale),
            "profil_risque": calculer_profil_risque(data),
            "concentration_top3": top3,
            "concentration_top5": top5,
            "surchauffe": classer_surchauffe(positions),
            "seuils_alerte": seuils_alerte(data),
            "indice_exposition_egale": indice_exposition_egale(data),
            "ecart_indice": ecart_indice(data),
            "prevu_realise": prevu_realise(data, historique),
            "stress": scenarios(data),
            "lignes": construire_lignes(data),
            "treemap": construire_treemap(positions, valeur_totale),
            "core_tickers": sorted(config.CORE_TICKERS),
            "secteurs_autorises": list(config.SECTEURS_AUTORISES),
            "zones_autorises": list(config.ZONES_AUTORISEES),
            "libelles": config.LIBELLES,
        }

    def get_treemap(self, largeur=None, hauteur=None) -> list:
        """Treemap recalculé aux dimensions réelles du conteneur (appelé par l'interface)."""
        data = self.get_data()["data"]
        return construire_treemap(data.get("positions", []),
                                  data.get("metriques_globales", {}).get("valeur_totale"),
                                  largeur, hauteur)

    # --- Génération du rapport ------------------------------------------
    def refresh_report(self) -> dict:
        """Lance generateur_rapport.py (un seul calcul à la fois, avec délai maximal)."""
        if not self._refresh_lock.acquire(blocking=False):
            return {"success": False, "code": "occupe", "error": "Un calcul est déjà en cours."}
        try:
            if not config.GENERATEUR.exists():
                return {"success": False, "code": "script_absent",
                        "error": f"Le programme de calcul ({config.GENERATEUR.name}) est introuvable dans le dossier du projet."}
            python_bin = config.venv_python() or Path(sys.executable)
            log.info("Génération du rapport avec %s", python_bin)
            try:
                res = subprocess.run(_prefixe_arch() + [str(python_bin), str(config.GENERATEUR), "--cours-frais"],
                                     cwd=str(config.ROOT_DIR),
                                     capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=config.REFRESH_TIMEOUT_S, check=False)
            except subprocess.TimeoutExpired:
                log.error("Génération interrompue : délai de %s s dépassé", config.REFRESH_TIMEOUT_S)
                return {"success": False, "code": "timeout", "error": _delai_depasse()}
            except OSError as exc:
                log.error("Lancement du générateur impossible : %s", exc)
                return {"success": False, "code": "lancement", "error": _LANCEMENT_IMPOSSIBLE, "detail": str(exc)}

            if res.returncode != 0:
                log.error("Générateur en échec (code %s) : %s", res.returncode, _fin_de_sortie(res.stderr or res.stdout))
                return {"success": False, "code": "echec", **_echec_generateur(res)}

            payload = self.get_data(force=True)
            if not payload["status"]["ok"]:
                return {"success": False, "code": "rapport", "error": payload["status"]["error"],
                        "detail": payload["status"]["detail"]}
            return {"success": True, "payload": payload}
        finally:
            self._refresh_lock.release()

    # --- Copie pour une IA ------------------------------------------------
    def copy_report_for_ai(self, masquer: bool = False) -> dict:
        """Copie le rapport affiché en Markdown, avec la stratégie et les notes du moment. `masquer` : sans montants, quantités
        ni textes libres ; toute autre valeur que False masque aussi, pour ne jamais copier un montant par erreur."""
        payload = self.get_data()
        if not payload["status"]["ok"]:
            return {"success": False, "error": payload["status"]["error"]}
        sans_montants = masquer is not False
        try:
            copier_presse_papiers(rapport_ia.rediger(payload["data"], _historique(), sans_montants))
        except Exception as exc:  # noqa: BLE001 - rien n'est copié : l'interface doit le dire
            log.exception("Copie du rapport impossible")
            return {"success": False, "error": "Le rapport n'a pas pu être copié. Réessayez.", "detail": str(exc)}
        return {"success": True, "masque": sans_montants}

    # --- Crypto (hors stratégie, rapport séparé à la demande) ----------
    def get_crypto(self) -> dict:
        """Dernier rapport crypto lisible (data = None s'il n'a jamais été généré), mis en cache tant que le fichier le plus
        récent ne change pas. Si celui-ci est abîmé, le précédent est renvoyé avec un avertissement."""
        fichiers = sorted(config.CRYPTO_RAPPORTS_DIR.glob("data_crypto_*.json"), key=lambda p: p.name, reverse=True)
        if not fichiers:
            with self._cache_lock:
                self._crypto_cache_cle = None
                self._crypto_cache_valeur = None
            return {"ok": True, "data": None}
        cle = self._cle_fichier(fichiers[0])
        with self._cache_lock:
            if cle is not None and cle == self._crypto_cache_cle and self._crypto_cache_valeur is not None:
                return self._crypto_cache_valeur
        erreur = None
        for chemin in fichiers:
            try:
                data = json.loads(chemin.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or not isinstance(data.get("positions"), list):
                    raise ValueError("contenu inattendu")
                break
            except (OSError, ValueError) as exc:
                log.error("Rapport crypto illisible (%s) : %s", chemin.name, exc)
                erreur = erreur or exc
        else:
            return {"ok": False, "error": "Le rapport crypto est abîmé. Cliquez sur « Générer le rapport crypto » pour en créer "
                                          "un nouveau.", "detail": str(erreur)}
        if erreur:
            data["avertissements"] = ["Le dernier rapport crypto est inutilisable : le précédent est affiché. "
                                      "Générez-le à nouveau.", *(data.get("avertissements") or [])]
        res = {"ok": True, "data": data}
        with self._cache_lock:
            self._crypto_cache_cle = cle
            self._crypto_cache_valeur = res
        return res

    def refresh_crypto(self) -> dict:
        """Lance generateur_crypto.py (uniquement sur demande depuis la page Crypto)."""
        if not self._crypto_lock.acquire(blocking=False):
            return {"ok": False, "error": "Un calcul crypto est déjà en cours."}
        try:
            python_bin = config.venv_python() or Path(sys.executable)
            try:
                res = subprocess.run(_prefixe_arch() + [str(python_bin), str(config.GENERATEUR_CRYPTO)],
                                     cwd=str(config.ROOT_DIR), capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", timeout=config.REFRESH_TIMEOUT_S, check=False)
            except subprocess.TimeoutExpired:
                return {"ok": False, "error": _delai_depasse()}
            except OSError as exc:
                return {"ok": False, "error": _LANCEMENT_IMPOSSIBLE, "detail": str(exc)}
            if res.returncode != 0:
                log.error("Générateur crypto en échec (code %s) : %s", res.returncode, _fin_de_sortie(res.stderr or res.stdout))
                return {"ok": False, **_echec_generateur(res)}
            return self.get_crypto()
        finally:
            self._crypto_lock.release()

    # --- Évolution entre rapports (index léger) --------------------------
    def get_history(self) -> list:
        return _historique()

    def set_report_excluded(self, fichier: str, exclu: bool) -> dict:
        """Écarte un rapport de la courbe et des comparaisons, ou le rétablit (aucun rapport n'est supprimé). Renvoie
        l'historique et les calculs dérivés : la comparaison peut porter désormais sur un autre rapport."""
        with self._exclus_lock:
            try:
                exclure_rapport(str(fichier), bool(exclu))
            except (OSError, ValueError) as exc:
                log.error("Exclusion d'un rapport impossible : %s", exc)
                return {"success": False, "error": f"Modification impossible : {exc}."}
        return {"success": True, "historique": self.get_history(), "derived": self.get_data(force=True)["derived"]}

    # --- Actualités ------------------------------------------------------
    def get_news(self, force: bool = False) -> dict:
        """Dépêches par ticker (Marketaux / yfinance) : cache mémoire 30 min + cache fichier du jour."""
        with self._news_lock:
            positions = self.get_data()["data"].get("positions", [])
            tickers = [p.get("ticker") for p in positions if isinstance(p.get("ticker"), str)]
            if (not force and self._news_cache and time.monotonic() - self._news_cache[0] < config.NEWS_CACHE_S
                    and self._news_cache[1]["tickers"] == tickers):
                return self._news_cache[1]
            try:
                res = actualites.recuperer_actualites(
                    tickers=tickers,
                    fournisseur=config.NEWS_FOURNISSEUR,
                    par_ticker=config.NEWS_PAR_TICKER,
                    maximum=config.NEWS_MAX_TOTAL,
                    force_refresh=force,
                )
                res["success"] = bool(res.get("items")) or not res.get("erreurs")
            except Exception as exc:  # noqa: BLE001
                log.exception("Actualités indisponibles")
                res = {"success": False, "items": [], "erreurs": [str(exc)], "source": config.NEWS_FOURNISSEUR}
            res["tickers"] = tickers
            if not res.get("recupere_le"):
                res["recupere_le"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if res.get("items"):
                self._news_cache = (time.monotonic(), res)
            return res

    @staticmethod
    def open_url(url: str) -> bool:
        """Ouvre un lien dans le navigateur par défaut (http/https uniquement)."""
        p = urlparse(url or "")
        if p.scheme not in ("http", "https") or not p.netloc:
            return False
        return bool(webbrowser.open(url))

    # --- positions.csv ---------------------------------------------------
    def export_positions_csv(self) -> dict:
        """Copie exacte de positions.csv à l'endroit choisi. Un lien de téléchargement ouvrirait le fichier à la place de
        l'interface : pywebview désactive les téléchargements par défaut."""
        try:
            contenu = config.POSITIONS_CSV.read_bytes()
        except OSError as exc:
            log.error("Export de positions.csv impossible : %s", exc)
            return {"success": False, "error": f"Lecture de positions.csv impossible : {exc}"}
        type_dialogue = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG  # pywebview 5
        choix = webview.windows[0].create_file_dialog(type_dialogue, directory=str(Path.home() / "Downloads"),
                                                      save_filename=f"positions_{date.today().isoformat()}.csv")
        if not choix:
            return {"success": False, "annule": True}
        cible = Path(str(choix if isinstance(choix, str) else choix[0]))
        try:
            cible.write_bytes(contenu)
        except OSError as exc:
            log.error("Export vers %s impossible : %s", cible, exc)
            return {"success": False, "error": f"Écriture impossible : {exc}"}
        return {"success": True, "fichier": cible.name}

    def get_positions_rows(self) -> list:
        with self._csv_lock:
            self._csv_version = ""  # reste inconnue si la lecture échoue : aucun enregistrement possible
            lignes, self._csv_version = positions_csv.lire_lignes_et_version()
            return lignes

    # --- transactions.csv ------------------------------------------------
    @staticmethod
    def _positions_du_fichier() -> tuple[list | None, str | None]:
        """Lignes valides de positions.csv, ou (None, raison) : le journal reste utilisable sans elles."""
        try:
            lignes, erreurs = positions_csv.valider_lignes(positions_csv.lire_lignes())
        except positions_csv.PositionsIllisibles as exc:
            return None, str(exc)
        return (None, "positions.csv : " + " ".join(erreurs[:4])) if erreurs else (lignes, None)

    def _etat_journal(self, lignes: list) -> dict:
        positions, erreur = self._positions_du_fichier()
        return {**transactions.etat(lignes, positions), "illisible": False, "erreur_positions": erreur,
                "version": self._journal_version}  # comparée à celle du rapport : sa performance réelle est-elle encore à jour ?

    def get_journal(self) -> dict:
        """Journal des transactions, bilan et rapprochement. `illisible` : fichier à ne pas modifier, raison dans `erreur`."""
        with self._journal_lock:
            self._journal_version = ""  # reste inconnue si la lecture échoue : aucun enregistrement possible
            try:
                lignes, self._journal_version = transactions.lire()
            except positions_csv.PositionsIllisibles as exc:
                return {**self._etat_journal([]), "illisible": True, "erreur": str(exc)}
            return self._etat_journal(lignes)

    def save_journal(self, lignes: list) -> dict:
        """Remplace le contenu du journal, s'il est valide ; `journal` : nouvel état à afficher."""
        with self._journal_lock:
            cryptos = transactions.cryptos_de(self._positions_du_fichier()[0] or [])
            res = transactions.enregistrer(lignes, cryptos, self._journal_version)
            if res["success"]:
                self._journal_version = res["version"]
                res["journal"] = self._etat_journal(lignes)
            return res

    def get_positions_initiales(self, jour: str) -> dict:
        """Aperçu des positions initiales tirées de positions.csv, pour commencer le journal ; n'écrit rien."""
        positions, erreur = self._positions_du_fichier()
        if positions is None:
            return {"success": False, "error": erreur}
        return {"success": True, "lignes": transactions.lignes_initiales(positions, jour)}

    # --- Import d'un export du courtier ----------------------------------
    def open_import(self) -> dict:
        """Lit l'export choisi par l'utilisateur ; n'écrit rien. `tickers` : correspondances ISIN déjà connues."""
        type_dialogue = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG  # pywebview 5
        choix = webview.windows[0].create_file_dialog(type_dialogue, directory=str(Path.home() / "Downloads"),
                                                      file_types=("Fichiers CSV (*.csv)",))
        if not choix:
            return {"success": False, "annule": True}
        chemin = Path(str(choix if isinstance(choix, str) else choix[0]))
        try:
            operations = import_courtier.lire_export(chemin.read_bytes())
        except import_courtier.ExportIllisible as exc:
            return {"success": False, "error": str(exc)}
        except OSError as exc:
            log.error("Lecture de l'export impossible : %s", exc)
            return {"success": False, "error": f"Lecture de {chemin.name} impossible : {exc}"}
        return {"success": True, "fichier": chemin.name, "operations": operations,
                "tickers": import_courtier.lire_correspondances()}

    def _journal_valide(self) -> tuple[list, set]:
        """Lignes du journal sur le disque, triées, et cryptos à refuser. Lève PositionsIllisibles s'il est inutilisable."""
        cryptos = transactions.cryptos_de(self._positions_du_fichier()[0] or [])
        lignes, _, erreurs = transactions.verifier(transactions.lire()[0], cryptos)
        if erreurs:
            raise positions_csv.PositionsIllisibles("Corrigez d'abord les erreurs du journal.")
        return lignes, cryptos

    def prepare_import(self, operations: list, tickers: dict) -> dict:
        """Aperçu : statut de chaque opération face au journal. `blocage` : ce qui empêcherait d'ajouter les nouvelles."""
        with self._journal_lock:
            try:
                journal, cryptos = self._journal_valide()
            except positions_csv.PositionsIllisibles as exc:
                return {"success": False, "error": str(exc)}
        lignes = import_courtier.classer(operations, journal, import_courtier.normaliser_tickers(tickers), cryptos)
        nouvelles = [l["ligne"] for l in lignes if l["statut"] == import_courtier.NOUVELLE]
        erreurs = transactions.verifier(journal + nouvelles, cryptos)[2]
        return {"success": True, "lignes": lignes, "blocage": transactions.texte_erreurs(erreurs, maximum=2) if erreurs else None}

    def save_import(self, lignes: list, tickers: dict) -> dict:
        """Ajoute au journal les opérations confirmées par l'utilisateur, avec les contrôles de save_journal."""
        with self._journal_lock:
            try:
                journal, cryptos = self._journal_valide()
            except positions_csv.PositionsIllisibles as exc:
                return {"success": False, "error": str(exc)}
            res = transactions.enregistrer(journal + lignes, cryptos, self._journal_version)
            if not res["success"]:
                return res
            self._journal_version = res["version"]
            res["journal"] = self._etat_journal(journal + lignes)
        try:
            import_courtier.enregistrer_correspondances(tickers)
        except OSError as exc:  # sans gravité : les tickers seront redemandés
            log.warning("Correspondances ISIN non enregistrées : %s", exc)
        return res

    # --- notes_positions.json --------------------------------------------
    def get_notes(self) -> dict:
        """Notes par ticker, y compris celles des lignes vendues. `error` : fichier illisible, notes à ne pas modifier."""
        with self._notes_lock:
            try:
                return {"notes": notes_positions.lire_notes(), "error": None}
            except notes_positions.NotesIllisibles as exc:
                return {"notes": {}, "error": str(exc)}

    def save_note(self, ticker: str, champs: dict, connue: dict | None = None) -> dict:
        """Enregistre la note d'une ligne ; `connue` : celle que l'interface affichait (None s'il n'y en avait pas)."""
        with self._notes_lock:
            return notes_positions.enregistrer_note(ticker, champs, connue)

    # --- cibles.json et rééquilibrage --------------------------------------
    def get_cibles(self) -> dict:
        """Cibles de l'utilisateur et leurs contrôles (cibles.etat)."""
        with self._cibles_lock:
            return cibles.etat()

    def save_cibles(self, nouvelles: dict, connues: dict | None = None) -> dict:
        """Enregistre les cibles si elles sont valides ; `connues` : contenu que l'interface affichait. Renvoie leur état et les
        calculs dérivés, car les alertes de l'accueil en dépendent."""
        with self._cibles_lock:
            res = cibles.enregistrer(nouvelles, connues)
            etat = cibles.etat()
        if res["success"]:
            res["derived"] = self.get_data(force=True)["derived"]
        return {**res, "etat": etat}

    def calculer_reequilibrage(self, mode: str = "complet", apport: float | None = None) -> dict:
        """Ordres qui rapprochent le rapport affiché des cibles (reequilibrage.calculer) ; n'écrit et ne passe rien.
        `error` : calcul impossible faute de rapport ou de cibles valides."""
        payload = self.get_data()
        if not payload["status"]["ok"]:
            return {"success": False, "error": payload["status"]["error"]}
        actives = cibles.actives()
        if actives is None:
            return {"success": False, "error": "Aucune cible valide : le calcul attend vos cibles."}
        data = payload["data"]
        return {"success": True, **reequilibrage.calculer(data["positions"], data["metriques_globales"].get("valeur_totale"),
                                                           actives, mode, apport)}

    # --- theses.json et previsions.json --------------------------------------
    def _donnees_rapport(self) -> dict:
        payload = self.get_data()
        return payload["data"] if payload["status"]["ok"] else {}

    def get_previsions(self) -> dict:
        """Page Prévision (previsions.etat). Les avis déposés par une tâche automatique sont d'abord enregistrés (`depot`) ; ceux arrivés
        à échéance sont mesurés avec les cours du rapport affiché."""
        with self._previsions_lock:
            data = self._donnees_rapport()
            depot = previsions.importer_depot(data)
            return {**previsions.etat(data), "depot": depot}

    def get_macro(self, actualiser: bool = False) -> dict:
        """Indicateurs macro (macro.py). Sans `actualiser` : dernières réponses gardées, immédiat ; sinon les sources sont relues, une à la fois."""
        with self._macro_lock if actualiser else nullcontext():
            recu = macro.releve(reseau=actualiser)
        return macro.lecture(self._donnees_rapport(), recu)

    def open_prevision(self) -> dict:
        """Texte du fichier choisi par l'utilisateur ; n'écrit rien."""
        type_dialogue = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG  # pywebview 5
        choix = webview.windows[0].create_file_dialog(type_dialogue, directory=str(Path.home() / "Downloads"),
                                                      file_types=("Fichiers JSON (*.json)",))
        if not choix:
            return {"success": False, "annule": True}
        chemin = Path(str(choix if isinstance(choix, str) else choix[0]))
        try:
            return {"success": True, "fichier": chemin.name, "texte": chemin.read_text(encoding="utf-8-sig")}
        except (OSError, UnicodeDecodeError) as exc:
            log.error("Lecture de %s impossible : %s", chemin.name, exc)
            return {"success": False, "error": f"Lecture de {chemin.name} impossible."}

    def check_prevision(self, texte: str) -> dict:
        """Aperçu d'un document de thèses ou d'un avis hebdomadaire, reconnu d'après son contenu ; n'écrit rien."""
        with self._previsions_lock:
            examen = previsions.examiner(texte, self._donnees_rapport())
        return {c: v for c, v in examen.items() if c != "contenu"}

    def save_prevision(self, texte: str) -> dict:
        """Enregistre après de nouveaux contrôles ; `etat` : page à afficher."""
        with self._previsions_lock:
            data = self._donnees_rapport()
            try:
                res = previsions.enregistrer(texte, data)
            except previsions.PrevisionsIllisibles as exc:
                res = {"success": False, "error": str(exc)}
            return {**res, "etat": previsions.etat(data)} if res["success"] else res

    def copy_forecast_prompt(self) -> dict:
        """Copie la consigne qui demande à l'IA le JSON attendu, avec les tickers du rapport."""
        try:
            copier_presse_papiers(previsions.consigne(self._donnees_rapport()))
        except Exception as exc:  # noqa: BLE001 - rien n'est copié : l'interface doit le dire
            log.exception("Copie de la consigne impossible")
            return {"success": False, "error": "La consigne n'a pas pu être copiée. Réessayez.", "detail": str(exc)}
        return {"success": True}

    # --- positions.csv et rapport ----------------------------------------
    def rapport_depasse(self) -> bool:
        """Positions modifiées (dans l'application ou non) depuis le rapport affiché ?"""
        payload = self.get_data()
        if not payload["status"]["ok"]:
            return False
        with self._csv_lock:
            return positions_csv.differe_du_rapport(payload["data"]["positions"])

    def save_positions_rows(self, rows: list) -> dict:
        with self._csv_lock:
            res = positions_csv.sauvegarder_lignes(rows, version_attendue=self._csv_version)
            self._csv_version = res.get("version", self._csv_version)
            return res


def _identite_macos() -> None:
    """Affiche « Terminal Quant » (nom + icône) au lieu de « Python » dans le Dock et la barre de menus."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle, NSProcessInfo

        NSProcessInfo.processInfo().setProcessName_("Terminal Quant")
        info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Terminal Quant"
            info["CFBundleDisplayName"] = "Terminal Quant"
        icone = config.DASHBOARD_DIR / "assets" / "icone.png"
        if icone.exists():
            image = NSImage.alloc().initWithContentsOfFile_(str(icone))
            if image is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(image)
    except Exception:  # noqa: BLE001 - purement cosmétique
        log.debug("Identité macOS non appliquée", exc_info=True)


def _activer_tab_macos(window) -> None:
    """Tab passe par tous les boutons et liens : par défaut, WebKit ne s'arrête qu'aux champs de saisie."""
    if sys.platform != "darwin":
        return
    try:
        from PyObjCTools import AppHelper
        from webview.platforms.cocoa import BrowserView

        preferences = BrowserView.instances[window.uid].webview.configuration().preferences()
        if preferences.respondsToSelector_("setTabFocusesLinks:"):  # macOS 12.3 et suivants
            AppHelper.callAfter(preferences.setTabFocusesLinks_, True)
    except Exception:  # noqa: BLE001 - confort : l'application reste utilisable à la souris
        log.warning("Navigation au clavier incomplète : la touche Tab ignorera les boutons.", exc_info=True)


def main():
    config.rendre_fichiers_prives()
    config.configurer_logging()
    _identite_macos()
    api = DashboardAPI()
    window = webview.create_window(
        title="Terminal Quant — Portfolio Dashboard",
        url=config.INDEX_HTML.as_uri(),
        js_api=api,
        width=1420,
        height=920,
        min_size=(1160, 740),
        background_color="#ffffff",
    )
    window.events.shown += lambda: _activer_tab_macos(window)
    webview.start(debug=False)


if __name__ == "__main__":
    main()
