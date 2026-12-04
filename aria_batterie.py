#!/usr/bin/env python3
"""
ARIA — l'historique de la batterie (aucun affichage ici).

Deux choses sont notées dans ~/.config/cyberdeck/batterie.json :
  - la santé de la batterie, une fois par jour : sa capacité actuelle comparée à sa capacité
    d'origine (lue dans /sys/class/power_supply/BAT*), et le nombre de cycles ;
  - chaque décharge (débranché -> rebranché) : de combien de % elle a baissé, en combien de temps.
    On en déduit l'autonomie moyenne et on compare les premières semaines aux dernières.

Rien n'est noté quand ARIA est fermée (et une pause de plus de 10 min, comme une mise en veille,
coupe la décharge en deux : la veille consomme beaucoup moins).
"""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from aria_core import DOSSIER_MEMOIRE

FICHIER = DOSSIER_MEMOIRE / "batterie.json"
SYS = Path("/sys/class/power_supply")
TROU_MAX = 600          # plus de 10 min sans nouvelles : veille ou ARIA fermée
SAUVEGARDE = 300        # on écrit le fichier toutes les 5 min pendant une décharge
GARDER_JOURS = 365


def virgule(x: float) -> str:
    """7.1 -> « 7,1 » (à la française)."""
    return f"{x:.1f}".replace(".", ",")


def lire_sante() -> dict | None:
    """{"sante": 87.5, "pleine": 41.2, "origine": 47.1, "unite": "Wh", "cycles": 123} ou None."""
    for bat in sorted(SYS.glob("BAT*")):
        def lire(nom):
            try:
                return int((bat / nom).read_text().strip())
            except (OSError, ValueError):
                return None
        for prefixe, unite in (("energy", "Wh"), ("charge", "Ah")):
            pleine, origine = lire(f"{prefixe}_full"), lire(f"{prefixe}_full_design")
            if pleine and origine:
                return {"sante": round(100 * pleine / origine, 1), "pleine": round(pleine / 1e6, 1),
                        "origine": round(origine / 1e6, 1), "unite": unite,
                        "cycles": lire("cycle_count") or None}
    return None


def limite_de_charge() -> str | None:
    """Le deck sait-il limiter la charge (pour ménager la batterie) ? Une phrase, ou None."""
    for bat in sorted(SYS.glob("BAT*")):
        fichier = bat / "charge_control_end_threshold"
        if fichier.exists():
            try:
                seuil = int(fichier.read_text().strip())
            except (OSError, ValueError):
                seuil = None
            if seuil and seuil < 100:
                return f"La charge est déjà limitée à {seuil} %, c'est parfait pour la batterie."
            return ("Ton deck peut limiter la charge, par exemple à 80 %, pour ménager la batterie : "
                    "Configuration du système › Gestion de l'énergie › Limite de charge.")
    for fichier in Path("/sys/bus/platform/drivers/ideapad_acpi").glob("*/conservation_mode"):
        try:
            actif = fichier.read_text().strip() == "1"
        except OSError:
            continue
        if actif:
            return "Le mode conservation de ton Lenovo est actif : la charge s'arrête vers 80 %. Parfait."
        return ("Ton Lenovo a un « mode conservation » qui arrête la charge vers 80 % pour ménager "
                f"la batterie. Pour l'activer : echo 1 | sudo tee {fichier}")
    return None


def _vitesse(decharges: list[dict]) -> tuple[float, float] | None:
    """(% perdus par heure, heures mesurées) sur ces décharges, ou None."""
    perdu = sum(d["de"] - d["a"] for d in decharges)
    heures = sum(d["fin"] - d["debut"] for d in decharges) / 3600
    if heures < 0.5 or perdu <= 0:
        return None
    return perdu / heures, heures


class HistoriqueBatterie:
    def __init__(self, reglages: dict | None = None):
        self.seuil_usure = (reglages or {}).get("usure", 80)
        self.donnees = self._charger()
        self.en_cours: dict | None = self.donnees.pop("en_cours", None)
        self.derniere_sauvegarde = 0.0
        self.sante = lire_sante()
        if self.en_cours and time.time() - self.en_cours["fin"] > TROU_MAX:
            self._clore()

    # -------------------------------------------------- fichier
    def _charger(self) -> dict:
        try:
            d = json.loads(FICHIER.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d.setdefault("sante", [])
        d.setdefault("decharges", [])
        return d

    def sauver(self) -> None:
        limite = time.time() - GARDER_JOURS * 86400
        self.donnees["decharges"] = [d for d in self.donnees["decharges"] if d["fin"] > limite]
        self.donnees["sante"] = self.donnees["sante"][-GARDER_JOURS:]
        contenu = dict(self.donnees, en_cours=self.en_cours)
        try:
            DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
            FICHIER.write_text(json.dumps(contenu, indent=1, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        self.derniere_sauvegarde = time.time()

    # -------------------------------------------------- observation (toutes les 2 s)
    def observer(self, c: dict) -> None:
        b = c.get("batterie")
        if b is None:
            return
        maintenant = time.time()
        aujourd_hui = datetime.now().date().isoformat()
        if not self.donnees["sante"] or self.donnees["sante"][-1]["jour"] != aujourd_hui:
            self.sante = lire_sante()
            if self.sante:
                self.donnees["sante"].append(dict(self.sante, jour=aujourd_hui))
                self.sauver()
        s = self.en_cours
        if c.get("secteur"):
            if s:
                self._clore()
            return
        if s and maintenant - s["fin"] > TROU_MAX:
            self._clore()
            s = None
        if s is None:
            self.en_cours = {"debut": maintenant, "fin": maintenant, "de": b, "a": b}
        else:
            s["fin"], s["a"] = maintenant, min(s["a"], b)
        if maintenant - self.derniere_sauvegarde >= SAUVEGARDE:
            self.sauver()

    def _clore(self) -> None:
        s, self.en_cours = self.en_cours, None
        if s and s["de"] - s["a"] >= 3 and s["fin"] - s["debut"] >= 600:
            self.donnees["decharges"].append(s)
        self.sauver()

    # -------------------------------------------------- ce qu'on en tire
    def decharges(self, depuis_jours: float | None = None) -> list[dict]:
        tout = self.donnees["decharges"] + ([self.en_cours] if self.en_cours else [])
        tout = [d for d in tout if d["de"] - d["a"] >= 1]
        if depuis_jours is not None:
            limite = time.time() - depuis_jours * 86400
            tout = [d for d in tout if d["fin"] > limite]
        return tout

    def autonomie(self, decharges: list[dict]) -> float | None:
        """Heures pour vider la batterie de 100 % à 0 %, à ce rythme."""
        v = _vitesse(decharges)
        return 100 / v[0] if v else None

    def tendance(self) -> tuple[float, float] | None:
        """(autonomie des 2 premières semaines, autonomie des 2 dernières), s'il y a assez de recul."""
        tout = self.decharges()
        if not tout or tout[-1]["fin"] - tout[0]["debut"] < 45 * 86400:
            return None
        debut = [d for d in tout if d["debut"] < tout[0]["debut"] + 14 * 86400]
        fin = [d for d in tout if d["fin"] > tout[-1]["fin"] - 14 * 86400]
        a, b = self.autonomie(debut), self.autonomie(fin)
        return (a, b) if a and b else None

    def par_jour(self, jours: int = 7) -> list[tuple[str, float, int]]:
        """[(« lun. 04/12 », heures sur batterie, % consommés), …] des derniers jours."""
        noms = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
        sortie = []
        for k in range(jours - 1, -1, -1):
            jour = (datetime.now() - timedelta(days=k)).date()
            heures, perdu = 0.0, 0
            for d in self.decharges(jours + 1):
                if datetime.fromtimestamp(d["debut"]).date() == jour:
                    heures += (d["fin"] - d["debut"]) / 3600
                    perdu += d["de"] - d["a"]
            sortie.append((f"{noms[jour.weekday()]} {jour:%d/%m}", heures, perdu))
        return sortie

    def avertissement(self) -> str | None:
        """Une phrase si la batterie s'use (dite au démarrage, au plus une fois par mois)."""
        dernier = self.donnees.get("dernier_avertissement", 0)
        if time.time() - dernier < 30 * 86400:
            return None
        message = None
        if self.sante and self.sante["sante"] < self.seuil_usure:
            message = (f"Ta batterie s'use : elle ne garde plus que {self.sante['sante']:.0f} % de sa "
                       "capacité d'origine. Elle tiendra moins longtemps qu'avant ; pense à la faire "
                       "remplacer un jour.")
        t = self.tendance()
        if t and t[1] < t[0] * 0.8:
            message = ((message + " ") if message else "") + (
                f"Ton autonomie est passée d'environ {virgule(t[0])} h à {virgule(t[1])} h depuis le début.")
        if message:
            self.donnees["dernier_avertissement"] = time.time()
            self.sauver()
        return message

    def points(self, _c: dict) -> list[dict]:
        """Pour l'encart BILAN (aria_core.Surveillance)."""
        if self.sante and self.sante["sante"] < self.seuil_usure:
            return [{"cle": "usure", "niveau": "info", "titre": f"Batterie usée ({self.sante['sante']:.0f} %)",
                     "conseil": "Elle tient moins longtemps : « santé de la batterie » pour les détails."}]
        return []
