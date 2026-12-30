# -*- coding: utf-8 -*-
"""Rattrapage du rapport automatique : la vraie fonction du script, avec une horloge simulée."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

OUTILS = Path(__file__).resolve().parent.parent / "outils"
SCRIPT = OUTILS / "auto_rapport_hebdo.sh"
HORLOGE = """
date() {
  local decalage=()
  case "$1" in -v*) decalage=("$1"); shift ;; esac
  /bin/date -j ${decalage[@]+"${decalage[@]}"} -f "%Y-%m-%d %H:%M" "$MAINTENANT" "$1"
}
"""


@unittest.skipUnless(sys.platform == "darwin", "commande date de macOS")
class TestRattrapage(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory(prefix="projet avec espace ")
        self.addCleanup(dossier.cleanup)
        self.projet = Path(dossier.name)
        (self.projet / "rapports").mkdir()

    def a_jour(self, maintenant: str, *rapports: str) -> bool:
        for r in rapports:
            (self.projet / "rapports" / f"data_dashboard_{r}.json").touch()
        fonction = re.search(r"^rapport_a_jour\(\) \{.*?^\}", SCRIPT.read_text(encoding="utf-8"), re.M | re.S)
        assert fonction
        res = subprocess.run(["/bin/bash", "-c", HORLOGE + fonction.group() + "\nrapport_a_jour"], capture_output=True, text=True,
                             env={"PROJET": str(self.projet), "MAINTENANT": maintenant})
        self.assertEqual(res.stderr, "")
        return res.returncode == 0

    def test_aucun_rapport(self):
        self.assertFalse(self.a_jour("2026-12-26 18:30"))

    def test_18h30_malgre_un_rapport_du_matin(self):
        self.assertFalse(self.a_jour("2026-12-29 18:30", "2026-12-28_183005", "2026-12-29_101500"))

    def test_soir_deja_fait(self):
        self.assertTrue(self.a_jour("2026-12-29 21:00", "2026-12-29_183000"))

    def test_lendemain_matin(self):
        self.assertFalse(self.a_jour("2027-01-01 08:09", "2026-12-31_182959"))
        self.assertTrue(self.a_jour("2027-01-01 08:09", "2026-12-31_183004"))

    def test_week_end_sans_nouveau_rapport(self):
        """Cours inchangés : le rapport du vendredi 18 h 30 suffit jusqu'au lundi 18 h 30."""
        for moment in ("2027-01-09 09:00", "2027-01-09 18:30", "2027-01-10 18:30", "2027-01-11 08:00"):
            with self.subTest(moment):
                self.assertTrue(self.a_jour(moment, "2027-01-08_183004"))
        self.assertFalse(self.a_jour("2027-01-11 18:30"))

    def test_week_end_rattrape_le_vendredi(self):
        for moment in ("2027-01-09 18:30", "2027-01-10 18:30", "2027-01-11 08:00"):
            with self.subTest(moment):
                self.assertFalse(self.a_jour(moment, "2027-01-08_101500"))
        self.assertTrue(self.a_jour("2027-01-10 18:30", "2027-01-09_090000"))  # rattrapé le samedi matin

    def test_syntaxe(self):
        for script in (SCRIPT, *OUTILS.glob("*.command")):
            with self.subTest(script.name):
                self.assertEqual(subprocess.run(["/bin/bash", "-n", str(script)], capture_output=True, text=True).stderr, "")

    def test_installation(self):
        texte = (OUTILS / "Installer automatisation rapport.command").read_text(encoding="utf-8")
        self.assertIn("<string>--si-manquant</string>", texte)
        self.assertRegex(texte, r"<key>RunAtLoad</key>\s*<true/>")


if __name__ == "__main__":
    unittest.main()
