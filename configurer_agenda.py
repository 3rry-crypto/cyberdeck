#!/usr/bin/env python3
"""
Donne à ARIA l'accès (en lecture seule) à ton agenda iCloud.

Il faut :
  - ton identifiant Apple (l'adresse avec laquelle tu te connectes à iCloud) ;
  - un « mot de passe pour app » (pas ton mot de passe Apple !), créé sur
    https://account.apple.com › Connexion et sécurité › Mots de passe pour app.
    Celui de tes mails iCloud marche aussi.

Le mot de passe va dans le trousseau du système (KWallet), jamais dans un fichier du dépôt.
"""

import getpass
import sys
from datetime import datetime, timedelta

import aria_agenda


def main() -> None:
    print(__doc__)
    ident = input("Identifiant Apple : ").strip()
    mdp = getpass.getpass("Mot de passe pour app (xxxx-xxxx-xxxx-xxxx, rien ne s'affiche) : ").strip()
    if not ident or not mdp:
        sys.exit("Rien n'a été enregistré.")
    try:
        calendriers = aria_agenda.decouvrir((ident, mdp))
    except aria_agenda.ErreurAgenda as e:
        sys.exit(f"✘ {e}\nRien n'a été enregistré : vérifie l'identifiant et le mot de passe pour app.")
    aria_agenda.enregistrer_identifiants(ident, mdp)
    print(f"✔ Connexion réussie : {len(calendriers)} calendrier(s) : " + ", ".join(c["nom"] for c in calendriers))
    try:
        prochains = aria_agenda.evenements(datetime.now().astimezone(),
                                           datetime.now().astimezone() + timedelta(days=7))
        print(f"  {len(prochains)} événement(s) dans les 7 prochains jours.")
    except aria_agenda.ErreurAgenda as e:
        print(f"  (lecture des événements : {e})")
    print("Dans ARIA : « mon agenda », « qu'est-ce que j'ai demain ? », « mon prochain rendez-vous ».")


if __name__ == "__main__":
    main()
