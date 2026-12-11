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
    compte["adresse"] = compte["adresse"].strip().lower()
    if "@" not in compte["adresse"]:
        print("Ce n'est pas une adresse e-mail.")
        return
    # « @icloud.py » au lieu de « @icloud.com » : une faute de frappe fait échouer la connexion
    domaines = {"icloud": ("icloud.com", "me.com", "mac.com"), "gmail": ("gmail.com", "googlemail.com")}
    domaine = compte["adresse"].split("@", 1)[1]
    if genre in domaines and domaine not in domaines[genre]:
        proche = next((d for d in domaines[genre] if d.split(".")[0] == domaine.split(".")[0]), None)
        if proche:
            print(f"⚠ « @{domaine} » : tu voulais sûrement dire « @{proche} ». Je corrige.")
            compte["adresse"] = compte["adresse"].split("@")[0] + "@" + proche
        elif not demander(f"⚠ « @{domaine} » n'est pas une adresse {compte['nom']} habituelle "
                          f"({', '.join(domaines[genre])}). Continuer quand même ? (o/n)", "n").lower().startswith("o"):
            return
    if genre == "proton":
        port = demander("Port IMAP affiché dans Bridge", "1143")
        compte["port"] = int(port)
    if any(c["adresse"] == compte["adresse"] for c in comptes):
        print("Cette adresse est déjà configurée : je la remplace.")
        comptes[:] = [c for c in comptes if c["adresse"] != compte["adresse"]]
    if len([c for c in comptes if c["nom"] == compte["nom"]]):
        compte["nom"] = f"{compte['nom']} {compte['adresse'].split('@')[0]}"
    print("\nAstuce : pour COLLER dans ce terminal, c'est Ctrl+Maj+V (ou clic droit › Coller),"
          " pas Ctrl+V.")
    # L'agenda iCloud a déjà un mot de passe pour app qui marche : il sert aussi pour les mails.
    deja = None
    if genre == "icloud":
        try:
            import aria_agenda
            ids = aria_agenda._identifiants_propres()
        except Exception:
            ids = None
        if ids and demander(f"\nJ'ai déjà le mot de passe pour app de ton agenda iCloud ({ids[0]}). "
                            "Le réutiliser pour les mails ? (o/n)", "o").lower().startswith("o"):
            deja = ids[1]
    if genre == "icloud" and m.pause_icloud():
        m.lever_pause_icloud()   # tu réessaies toi-même : la pause de sécurité d'ARIA est levée
    visible = None
    nombre = None
    restants = 3
    while restants:
        try:
            if deja:
                mdp, deja = deja, None
                print("Je prends le mot de passe de l'agenda.")
            else:
                if visible is None:
                    visible = demander("Afficher le mot de passe pendant que tu le tapes ? (o/n)",
                                       "o").lower().startswith("o")
                if visible:
                    mdp = input("Mot de passe (d'application) : ")
                else:
                    mdp = getpass.getpass("Mot de passe (d'application) — il ne s'affiche pas : ")
        except (EOFError, KeyboardInterrupt):
            print()
            return
        # On enlève les caractères invisibles (un Ctrl+V tapé par erreur, des espaces collés…)
        mdp = "".join(c for c in mdp if c.isprintable()).strip()
        if genre in ("gmail", "icloud"):
            mdp = mdp.replace(" ", "")   # Google l'affiche en 4 groupes de 4 lettres
        if not mdp:
            print("Je n'ai rien reçu. Réessaie (Ctrl+Maj+V pour coller).")
            continue
        attendu = {"gmail": "16 lettres", "icloud": "19 caractères avec les tirets (xxxx-xxxx-xxxx-xxxx)"}.get(genre)
        print(f"Reçu : {len(mdp)} caractères" + (f" (attendu : {attendu})." if attendu else "."))
        print("Test de la connexion…")
        essais = [mdp]   # un seul essai par mot de passe : trop d'échecs et Apple bloque un moment
        erreur = None
        for variante in essais:
            try:
                imap = m.connexion(compte, variante)
                imap.select("INBOX", readonly=True)
                _, donnees = imap.uid("search", None, "UNSEEN")
                nombre = len((donnees[0] or b"").split())
                m._fermer(imap)
                mdp = variante
                break
            except m.ErreurMail as e:
                erreur = e
        if nombre is not None:
            break
        print(f"✘ Échec : {erreur}")
        if genre == "icloud":
            diagnostic_icloud(compte["adresse"], mdp)
            # Chaque échec compte pour Apple (mails + agenda) : un seul essai iCloud par lancement.
            print("Je m'arrête là pour iCloud : chaque essai raté rallonge le blocage d'Apple.\n"
                  "Si ton compte Apple est bloqué, AUCUN mot de passe ne marchera tant qu'il n'est pas "
                  "débloqué : débloque-le d'abord, attends un peu, puis relance UNE fois.")
            break
        restants -= 1
        if restants:
            print(f"Vérifie le mot de passe et réessaie (il te reste {restants} essai{'s' if restants > 1 else ''}).")
    if nombre is None:
        print("Rien n'a été enregistré.")
        return
    print(f"✔ Connexion réussie : {nombre} mail(s) non lu(s).")
    ou = m.enregistrer_mot_de_passe(compte, mdp)
    comptes.append(compte)
    m.sauver_comptes(comptes)
    print(f"✔ Compte enregistré. Mot de passe rangé dans {ou}.")
    if genre == "icloud":
        # Le même mot de passe pour app sert à l'agenda : on le met à jour d'un coup, après vérification.
        try:
            import aria_agenda
            ids = aria_agenda._identifiants_propres()
        except Exception:
            ids, aria_agenda = None, None
        if aria_agenda and (not ids or ids[1] != mdp) and demander(
                "Utiliser aussi ce mot de passe pour ton AGENDA iCloud ? (o/n)", "o").lower().startswith("o"):
            ident = ids[0] if ids else compte["adresse"]
            try:
                aria_agenda.decouvrir((ident, mdp))
                aria_agenda.enregistrer_identifiants(ident, mdp)
                print("✔ Agenda iCloud mis à jour : F10 dans ARIA pour vérifier.")
            except Exception as e:
                print(f"✘ Agenda pas mis à jour : {e}")


def diagnostic_icloud(adresse: str, mdp: str) -> None:
    """Le même mot de passe ouvre-t-il l'agenda (CalDAV) ? Ça dit d'où vient le refus des mails."""
    try:
        import aria_agenda
        aria_agenda.decouvrir((adresse, mdp))
    except Exception as e:
        texte = str(e)
        if "refuse" in texte:
            print("  → Diagnostic : Apple refuse AUSSI ce mot de passe pour l'agenda. Soit il a été révoqué "
                  "(c'est le cas de tous quand on change le mot de passe de son compte Apple), soit ton "
                  "compte Apple est bloqué pour le moment (trop d'essais).\n"
                  "    Une fois le compte débloqué, crée un nouveau mot de passe pour app sur "
                  "https://account.apple.com, puis relance configurer_mail.py (il met aussi l'agenda à jour).")
        else:
            print(f"  → Diagnostic impossible ({texte}).")
        return
    print("  → Diagnostic : ce mot de passe ouvre bien ton AGENDA, mais Apple le refuse pour les MAILS.\n"
          "    Causes possibles :\n"
          "    1. iCloud Mail est désactivé : sur l'iPhone, Réglages › ton nom › iCloud › iCloud Mail "
          "(« Utiliser sur cet iPhone » activé).\n"
          "    2. Trop d'essais ratés (ARIA a réessayé l'ancien mot de passe toutes les 5 min) : Apple "
          "bloque les mails un moment. Attends une heure, puis réessaie UNE fois.\n"
          "    3. Ce n'est pas l'adresse principale de tes mails iCloud (regarde l'expéditeur de tes mails envoyés).")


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
