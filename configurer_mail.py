#!/usr/bin/env python3
"""
Ajouter (ou retirer) une boîte mail pour ARIA.

    python3 configurer_mail.py

Le mot de passe est tapé ici, sans s'afficher, et rangé dans le trousseau du système
(KWallet). Il n'est jamais écrit dans le dépôt git ni montré à ARIA dans la discussion.
"""

import getpass
import sys

import aria_mail as m


def demander(question: str, defaut: str = "") -> str:
    try:
        reponse = input(f"{question}{f' [{defaut}]' if defaut else ''} : ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(0)
    return reponse or defaut


def afficher(comptes: list[dict]) -> None:
    if not comptes:
        print("\nAucune boîte mail configurée pour l'instant.")
        return
    print("\nBoîtes mail d'ARIA :")
    for i, c in enumerate(comptes, 1):
        print(f"  {i}. {c['nom']:8} {c['adresse']}  ({c['serveur']}:{c['port']})")


def ajouter(comptes: list[dict]) -> None:
    print("\nQuelle messagerie ?\n  1. Gmail\n  2. iCloud\n  3. Proton (avec Proton Mail Bridge)\n  4. Autre (IMAP)")
    choix = demander("Ton choix", "1")
    genre = {"1": "gmail", "2": "icloud", "3": "proton", "4": "autre"}.get(choix)
    if not genre:
        print("Choix inconnu.")
        return
    if genre == "autre":
        compte = {"type": "autre", "nom": demander("Nom affiché (ex. Orange)", "Mail"),
                  "serveur": demander("Serveur IMAP (ex. imap.orange.fr)"),
                  "port": int(demander("Port", "993")), "securite": "ssl"}
    else:
        modele = m.TYPES[genre]
        compte = {"type": genre, "nom": modele["nom"], "serveur": modele["serveur"],
                  "port": modele["port"], "securite": modele["securite"]}
        if "verifier_certificat" in modele:
            compte["verifier_certificat"] = modele["verifier_certificat"]
        print("\n⚠ " + modele["aide"])
    compte["adresse"] = demander("\nAdresse e-mail")
    if "@" not in compte["adresse"]:
        print("Ce n'est pas une adresse e-mail.")
        return
    if genre == "proton":
        port = demander("Port IMAP affiché dans Bridge", "1143")
        compte["port"] = int(port)
    if any(c["adresse"] == compte["adresse"] for c in comptes):
        print("Cette adresse est déjà configurée : je la remplace.")
        comptes[:] = [c for c in comptes if c["adresse"] != compte["adresse"]]
    if len([c for c in comptes if c["nom"] == compte["nom"]]):
        compte["nom"] = f"{compte['nom']} {compte['adresse'].split('@')[0]}"
    try:
        mdp = getpass.getpass("Mot de passe (d'application) — il ne s'affiche pas : ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if genre == "gmail":
        mdp = mdp.replace(" ", "")   # Google l'affiche en 4 groupes de 4 lettres
    print("Test de la connexion…")
    try:
        imap = m.connexion(compte, mdp)
        imap.select("INBOX", readonly=True)
        _, donnees = imap.uid("search", None, "UNSEEN")
        nombre = len((donnees[0] or b"").split())
        m._fermer(imap)
    except m.ErreurMail as e:
        print(f"✘ Échec : {e}\nRien n'a été enregistré. Vérifie le mot de passe et réessaie.")
        return
    print(f"✔ Connexion réussie : {nombre} mail(s) non lu(s).")
    ou = m.enregistrer_mot_de_passe(compte, mdp)
    comptes.append(compte)
    m.sauver_comptes(comptes)
    print(f"✔ Compte enregistré. Mot de passe rangé dans {ou}.")


def retirer(comptes: list[dict]) -> None:
    afficher(comptes)
    if not comptes:
        return
    n = demander("Numéro du compte à retirer (Entrée pour annuler)")
    if not n.isdigit() or not 1 <= int(n) <= len(comptes):
        return
    compte = comptes.pop(int(n) - 1)
    m.oublier_mot_de_passe(compte)
    m.sauver_comptes(comptes)
    print(f"✔ {compte['adresse']} retiré (et son mot de passe effacé).")


def main() -> None:
    print("=== Les boîtes mail d'ARIA (lecture seule) ===")
    while True:
        comptes = m.charger_comptes()
        afficher(comptes)
        print("\n  a. Ajouter une boîte   r. Retirer une boîte   q. Quitter")
        choix = demander("Ton choix", "a" if not comptes else "q").lower()
        if choix.startswith("a"):
            ajouter(comptes)
        elif choix.startswith("r"):
            retirer(comptes)
        else:
            break
    print("Terminé. Dans ARIA, dis « mes mails ».")


if __name__ == "__main__":
    main()
