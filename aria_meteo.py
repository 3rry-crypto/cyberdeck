#!/usr/bin/env python3
"""
ARIA — la météo (aucun affichage ici).

Données : Open-Meteo (https://open-meteo.com), gratuit et sans clé.
    « ma ville est Lyon »            -> on cherche la ville (latitude, longitude)
    « quel temps fait-il ? »          -> maintenant + aujourd'hui
    « météo demain », « va-t-il pleuvoir demain ? », « météo à Paris »

Seules la latitude et la longitude de ta ville sont envoyées à Open-Meteo.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

URL_VILLES = "https://geocoding-api.open-meteo.com/v1/search"
URL_PREVISIONS = "https://api.open-meteo.com/v1/forecast"
DUREE_CACHE = 20 * 60     # on ne redemande pas la météo plus d'une fois toutes les 20 min

# Codes météo WMO -> français
CODES = {
    0: "ciel dégagé", 1: "ciel plutôt dégagé", 2: "quelques nuages", 3: "ciel couvert",
    45: "brouillard", 48: "brouillard givrant",
    51: "bruine légère", 53: "bruine", 55: "forte bruine", 56: "bruine verglaçante", 57: "bruine verglaçante",
    61: "pluie faible", 63: "pluie", 65: "forte pluie", 66: "pluie verglaçante", 67: "pluie verglaçante",
    71: "neige faible", 73: "neige", 75: "forte neige", 77: "grains de neige",
    80: "quelques averses", 81: "averses", 82: "fortes averses", 85: "averses de neige", 86: "fortes averses de neige",
    95: "orages", 96: "orages avec grêle", 99: "orages avec grêle",
}
PLUIE = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
NEIGE = {71, 73, 75, 77, 85, 86}
ORAGE = {95, 96, 99}


class MeteoIndisponible(Exception):
    pass


def _lire(url: str, parametres: dict, delai: float) -> dict:
    adresse = url + "?" + urllib.parse.urlencode(parametres)
    requete = urllib.request.Request(adresse, headers={"User-Agent": "ARIA-cyberdeck"})
    try:
        with urllib.request.urlopen(requete, timeout=delai) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise MeteoIndisponible(f"le service météo ne répond pas ({e})") from e


def chercher_villes(nom: str, delai: float = 6) -> list[dict]:
    """« Lyon » ou « Lyon, France » -> [{nom, region, pays, lat, lon}, …] (la plus connue d'abord)."""
    nom, _, pays = nom.partition(",")
    d = _lire(URL_VILLES, {"name": nom.strip(), "count": 10, "language": "fr", "format": "json"}, delai)
    villes = [{"nom": v.get("name", nom), "region": v.get("admin1", ""), "pays": v.get("country", ""),
               "lat": v["latitude"], "lon": v["longitude"]}
              for v in d.get("results", []) if "latitude" in v]
    if pays.strip():
        voulu = pays.strip().lower()
        villes = [v for v in villes if voulu in v["pays"].lower() or voulu in v["region"].lower()] or villes
    return villes


def nom_complet(ville: dict) -> str:
    return ", ".join(x for x in (ville["nom"], ville.get("region"), ville.get("pays")) if x)


_cache: dict[tuple, tuple[float, dict]] = {}


def previsions(lat: float, lon: float, delai: float = 6) -> dict:
    cle = (round(lat, 3), round(lon, 3))
    if cle in _cache and time.time() - _cache[cle][0] < DUREE_CACHE:
        return _cache[cle][1]
    d = _lire(URL_PREVISIONS, {
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                 "precipitation_sum,wind_speed_10m_max",
    }, delai)
    if "daily" not in d:
        raise MeteoIndisponible(d.get("reason", "réponse inattendue du service météo"))
    _cache[cle] = (time.time(), d)
    return d


# ---------------------------------------------------------------- en phrases

def _degres(x) -> str:
    return f"{round(x)} °C" if x is not None else "?"


def _jour(d: dict, i: int) -> dict:
    j = d["daily"]

    def val(cle):
        liste = j.get(cle) or []
        return liste[i] if i < len(liste) else None
    return {"code": val("weather_code"), "max": val("temperature_2m_max"), "min": val("temperature_2m_min"),
            "pluie": val("precipitation_probability_max"), "cumul": val("precipitation_sum"),
            "vent": val("wind_speed_10m_max")}


def maintenant(d: dict) -> str:
    """« Il fait 5 °C (ressenti 2 °C), ciel couvert. »"""
    c = d.get("current") or {}
    if "temperature_2m" not in c:
        return ""
    ressenti = c.get("apparent_temperature")
    texte = f"Il fait {_degres(c['temperature_2m'])}"
    if ressenti is not None and abs(ressenti - c["temperature_2m"]) >= 2:
        texte += f" (ressenti {_degres(ressenti)})"
    texte += f", {CODES.get(c.get('weather_code'), 'temps incertain')}"
    if (c.get("wind_speed_10m") or 0) >= 30:
        texte += f", avec du vent à {round(c['wind_speed_10m'])} km/h"
    return texte + "."


def journee(d: dict, i: int) -> str:
    """« Aujourd'hui : pluie, de 3 à 9 °C, 80 % de risque de pluie. »"""
    j = _jour(d, i)
    quand = ("Aujourd'hui", "Demain", "Après-demain")[i]
    texte = f"{quand} : {CODES.get(j['code'], 'temps incertain')}, de {_degres(j['min'])} à {_degres(j['max'])}"
    if j["pluie"] is not None and j["pluie"] >= 20:
        texte += f", {j['pluie']} % de risque de {'neige' if j['code'] in NEIGE else 'pluie'}"
    return texte + "."


def conseils(d: dict, i: int) -> list[str]:
    j = _jour(d, i)
    sortie = []
    if j["code"] in ORAGE:
        sortie.append("Des orages sont prévus : reste prudent si tu sors.")
    elif j["code"] in NEIGE:
        sortie.append("Il va neiger : couvre-toi et fais attention sur la route.")
    elif j["code"] in PLUIE or (j["pluie"] or 0) >= 50:
        sortie.append("Prends un parapluie.")
    if j["min"] is not None and j["min"] <= 0:
        sortie.append("Il va geler : attention au verglas.")
    elif j["max"] is not None and j["max"] <= 5:
        sortie.append("Il fera froid : couvre-toi bien.")
    if j["max"] is not None and j["max"] >= 30:
        sortie.append("Il va faire très chaud : pense à boire de l'eau.")
    if (j["vent"] or 0) >= 60:
        sortie.append(f"Gros coups de vent prévus ({round(j['vent'])} km/h).")
    return sortie


def bulletin(d: dict, ville: str, jour: int | None = None) -> str:
    """Le bulletin complet. jour None = maintenant + aujourd'hui (+ demain le soir)."""
    morceaux = []
    if jour is None:
        morceaux.append(f"À {ville}, {maintenant(d)[0].lower()}{maintenant(d)[1:]}" if maintenant(d) else f"À {ville}.")
        if datetime.now().hour < 18:
            morceaux += [journee(d, 0)] + conseils(d, 0)
        else:
            morceaux += [journee(d, 1)] + conseils(d, 1)
    else:
        morceaux += [f"À {ville}. {journee(d, jour)}"] + conseils(d, jour)
    return " ".join(m for m in morceaux if m)


def jour_demande(phrase: str) -> int | None:
    """phrase normalisée -> 1 (demain), 2 (après-demain), ou None (maintenant)."""
    if re.search(r"\bapres demain\b", phrase):
        return 2
    if re.search(r"\bdemain\b", phrase):
        return 1
    return None


MOTS_PAS_VILLE = {"la maison", "l exterieur", "dehors", "demain", "apres demain", "aujourd hui", "ce soir",
                  "cette nuit", "ce matin", "midi", "la plage"}


def ville_demandee(phrase: str) -> str | None:
    """« quel temps fait il a paris demain » -> « paris » (ou None)."""
    texte = re.sub(r"\b(apres demain|demain|aujourd hui|ce soir|cette nuit|ce matin|maintenant|stp|s il te plait|aria)\b",
                   " ", phrase)
    m = re.search(r"\b(?:a|au|aux|sur|pour|en)\s+([a-z][a-z' -]{1,40}?)\s*$", texte.strip())
    if not m:
        return None
    ville = m.group(1).strip()
    if ville in MOTS_PAS_VILLE or ville.startswith(("la maison", "l exterieur")) or len(ville) < 2:
        return None
    return ville
