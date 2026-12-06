"""
Retrouver un mot de passe rangé dans le trousseau, quel que soit celui qui répond.

`secret-tool` parle au service de secrets « par défaut » du bureau. Sous KDE c'est KWallet
(ksecretd)… sauf si un autre programme installe gnome-keyring, qui prend alors la place
(vu le 06/12/2026 : Proton VPN l'a amené). Les mots de passe rangés avant restent dans KWallet,
qui répond encore sous son propre nom (org.kde.secretservicecompat) : on y regarde aussi.
Lecture seulement ; rien n'est jamais affiché ni écrit dans un fichier.
"""

from __future__ import annotations

import shutil
import subprocess

AUTRES_SERVICES = ("org.kde.secretservicecompat",)       # KWallet, quand il n'est plus le service par défaut


def _par_secret_tool(attributs: dict[str, str]) -> str | None:
    if not shutil.which("secret-tool"):
        return None
    args = ["secret-tool", "lookup"]
    for cle, valeur in attributs.items():
        args += [cle, valeur]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.rstrip("\n") if r.returncode == 0 and r.stdout else None


def _par_dbus(nom_service: str, attributs: dict[str, str]) -> str | None:
    """Protocole Secret Service, session « plain » (sur le bus de la session, rien ne sort du deck)."""
    try:
        import dbus
    except ImportError:
        return None
    try:
        bus = dbus.SessionBus()
        objet = bus.get_object(nom_service, "/org/freedesktop/secrets")
        service = dbus.Interface(objet, "org.freedesktop.Secret.Service")
        _, session = service.OpenSession("plain", dbus.String("", variant_level=1))
        ouverts, fermes = service.SearchItems(dbus.Dictionary(attributs, signature="ss"))
        if not ouverts and fermes:
            debloques, invite = service.Unlock(fermes)
            if invite != "/":                        # KWallet demande son mot de passe : on ne force rien
                return None
            ouverts = list(debloques)
        if not ouverts:
            return None
        secrets = service.GetSecrets(ouverts[:1], session)
        for _chemin, (_s, _params, valeur, _type) in secrets.items():
            return bytes(valeur).decode("utf-8")
    except Exception:          # service absent, refus, format inattendu : on dit seulement « pas trouvé »
        return None
    return None


def chercher(attributs: dict[str, str]) -> str | None:
    """Le mot de passe rangé avec ces attributs, ou None."""
    trouve = _par_secret_tool(attributs)
    if trouve:
        return trouve
    for nom in AUTRES_SERVICES:
        trouve = _par_dbus(nom, attributs)
        if trouve:
            return trouve
    return None
