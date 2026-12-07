"""
aria_push.py — notifications d'ARIA sur le téléphone, même page fermée (Web Push).

Le téléphone s'abonne depuis la page mobile (bouton 🔔, iPhone : page ajoutée à
l'écran d'accueil, iOS 16.4 ou plus). ARIA envoie ensuite ses rappels et alertes
par le service de notifications d'Apple (ou de Google) : le contenu est chiffré
de bout en bout (norme Web Push), ce service ne peut pas le lire.

Fichiers (droits 600, hors du dépôt) dans ~/.local/share/cyberdeck/ :
  push_vapid.pem          clé privée qui signe les envois
  push_abonnements.json   les appareils abonnés
"""

from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path

DOSSIER = Path.home() / ".local" / "share" / "cyberdeck"
FICHIER_CLE = DOSSIER / "push_vapid.pem"
FICHIER_ABONNEMENTS = DOSSIER / "push_abonnements.json"
# Exigé par la norme ; aucune adresse personnelle. Apple refuse « localhost » (403 BadJwtToken).
CONTACT = "mailto:aria@example.com"
_verrou = threading.Lock()


def _ecrire_prive(chemin: Path, contenu: bytes) -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(contenu)


def _vapid():
    from py_vapid import Vapid
    if not FICHIER_CLE.exists():
        v = Vapid()
        v.generate_keys()
        from cryptography.hazmat.primitives import serialization
        pem = v.private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption())
        _ecrire_prive(FICHIER_CLE, pem)
    return Vapid.from_file(str(FICHIER_CLE))


def cle_publique() -> str:
    """La clé publique (base64url) que la page donne au navigateur pour s'abonner."""
    from cryptography.hazmat.primitives import serialization
    brut = _vapid().public_key.public_bytes(serialization.Encoding.X962,
                                            serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(brut).decode().rstrip("=")


def _lire() -> list[dict]:
    try:
        return json.loads(FICHIER_ABONNEMENTS.read_text())
    except (OSError, ValueError):
        return []


def _sauver(abonnements: list[dict]) -> None:
    _ecrire_prive(FICHIER_ABONNEMENTS, json.dumps(abonnements, indent=1).encode())


def abonner(abonnement: dict) -> bool:
    """Ajoute un appareil (objet PushSubscription du navigateur)."""
    point = str(abonnement.get("endpoint", ""))
    cles = abonnement.get("keys") or {}
    if not point.startswith("https://") or not cles.get("p256dh") or not cles.get("auth"):
        return False
    with _verrou:
        abonnements = [a for a in _lire() if a.get("endpoint") != point]
        abonnements.append({"endpoint": point, "keys": {"p256dh": cles["p256dh"], "auth": cles["auth"]}})
        _sauver(abonnements[-10:])
    return True


def nombre() -> int:
    return len(_lire())


def envoyer(titre: str, texte: str, attendre: bool = False) -> int:
    """Notifie tous les appareils abonnés. Renvoie le nombre d'envois réussis (si attendre)."""
    abonnements = _lire()
    if not abonnements:
        return 0
    resultat = {"ok": 0}

    def travail():
        try:
            from pywebpush import WebPushException, webpush
        except ImportError:
            return
        donnees = json.dumps({"titre": titre[:80], "texte": texte[:300]}, ensure_ascii=False)
        perimes = []
        for a in abonnements:
            try:
                webpush(a, donnees, vapid_private_key=str(FICHIER_CLE), vapid_claims={"sub": CONTACT},
                        ttl=3600, timeout=10)
                resultat["ok"] += 1
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", 0)
                if code in (404, 410):   # l'appareil s'est désabonné
                    perimes.append(a["endpoint"])
            except Exception:
                pass
        if perimes:
            with _verrou:
                _sauver([a for a in _lire() if a.get("endpoint") not in perimes])

    if attendre:
        travail()
    else:
        threading.Thread(target=travail, daemon=True).start()
    return resultat["ok"]
