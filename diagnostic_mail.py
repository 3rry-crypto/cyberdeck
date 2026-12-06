#!/usr/bin/env python3
"""
Diagnostic des boîtes mail d'ARIA, en LECTURE SEULE : rien n'est déplacé, marqué ni supprimé.

Pour chaque boîte : connexion, ce que le serveur sait faire (MOVE, UIDPLUS), la corbeille trouvée
et si on peut l'ouvrir. Puis les derniers refus notés par ARIA (~/.config/cyberdeck/mail_refus.log).
Aucun mot de passe n'est affiché.

    python3 diagnostic_mail.py
"""

import imaplib
import re
import socket

import aria_mail


def dossiers(imap) -> list[tuple[str, str]]:
    """[(drapeaux, nom)] de tous les dossiers."""
    _, lignes = imap.list()
    sortie = []
    for ligne in lignes or []:
        if isinstance(ligne, bytes):
            m = re.match(r'\((?P<d>[^)]*)\) (?:"[^"]*"|NIL) (?P<n>.+)$', ligne.decode("utf-8", "replace"))
            if m:
                sortie.append((m.group("d"), m.group("n").strip()))
    return sortie


def une_boite(compte: dict) -> None:
    print(f"\n━━ {compte['nom']} ({compte.get('type', '?')}, {compte.get('serveur')})")
    try:
        imap = aria_mail.connexion(compte)
    except (aria_mail.ErreurMail, socket.timeout, OSError) as e:
        print(f"  ✘ connexion : {e}")
        return
    try:
        print("  ✔ connexion")
        _, capa = imap.capability()
        capacites = b" ".join(capa or []).upper().split()
        for c in (b"MOVE", b"UIDPLUS"):
            print(f"  {'✔' if c in capacites else '✘'} le serveur sait faire {c.decode()}")
        tous = dossiers(imap)
        marques = [(d, n) for d, n in tous if "\\trash" in d.lower()]
        print(f"  dossiers : {len(tous)} ; marqués corbeille (\\Trash) : "
              + (", ".join(n for _, n in marques) or "aucun"))
        try:
            corbeille = aria_mail._dossier_corbeille(imap)
        except aria_mail.ErreurMail as e:
            print(f"  ✘ corbeille : {e}")
            if compte.get("type") == "gmail" or "gmail" in str(compte.get("serveur")):
                print("    → Gmail › Paramètres › Libellés : coche « Afficher dans IMAP » pour la Corbeille")
            return
        drapeaux = next((d for d, n in tous if n == corbeille), "")
        print(f"  corbeille choisie : {corbeille}   drapeaux : ({drapeaux})")
        if "\\noselect" in drapeaux.lower():
            print("  ✘ ce dossier ne peut pas recevoir de mails (\\Noselect)")
        statut, donnees = imap.select(aria_mail._guillemets(corbeille), readonly=True)
        if statut == "OK":
            print(f"  ✔ corbeille ouvrable en lecture : {donnees[0].decode()} mail(s)")
        else:
            print(f"  ✘ corbeille refusée à l'ouverture : {aria_mail._texte_reponse(donnees)}")
            if "gmail" in str(compte.get("serveur")):
                print("    → Gmail › Paramètres › Libellés : coche « Afficher dans IMAP » pour la Corbeille")
        statut, donnees = imap.select("INBOX", readonly=True)
        if statut == "OK":
            print(f"  ✔ boîte de réception : {donnees[0].decode()} mail(s)")
    except (OSError, imaplib.IMAP4.error) as e:
        print(f"  ✘ erreur : {e}")
    finally:
        aria_mail._fermer(imap)


def main() -> None:
    print(__doc__)
    for compte in aria_mail.charger_comptes():
        if compte.get("actif", True):
            une_boite(compte)
    refus = aria_mail.lire_refus(15)
    print("\n━━ Derniers refus notés par ARIA")
    print("\n".join("  " + r for r in refus) if refus else "  aucun (ils sont notés depuis la v0.39)")


if __name__ == "__main__":
    main()
