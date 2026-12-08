"""Notifiche push sui telefoni tramite Firebase Cloud Messaging (API HTTP v1).

Le notifiche vanno a un "tema" (topic): ogni telefono con l'app installata
si iscrive da solo ai temi che sceglie nelle impostazioni ("rassegna", "breaking",
"sedute", "spese-50000", "storia-58"...),
quindi non serve tenere un elenco di telefoni nel database.
La chiave del server sta nel secret di GitHub FIREBASE_SERVICE_ACCOUNT."""

import json
import os

import requests
from google.auth.transport.requests import Request
from google.oauth2 import service_account

AMBITO = "https://www.googleapis.com/auth/firebase.messaging"


def _credenziali():
    grezzo = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not grezzo:
        return None
    info = json.loads(grezzo)
    cred = service_account.Credentials.from_service_account_info(info, scopes=[AMBITO])
    cred.refresh(Request())
    return cred, info["project_id"]


def invia_tema(tema: str, titolo: str, corpo: str, dati: dict | None = None,
               canale: str = "rassegna", tag: str | None = None) -> bool:
    """Manda una notifica a tutti i telefoni iscritti al tema. True se è partita."""
    try:
        c = _credenziali()
    except Exception as ex:
        print(f"::warning::Chiave Firebase non valida, notifica non inviata: {ex}")
        return False
    if not c:
        print("::warning::Manca il secret FIREBASE_SERVICE_ACCOUNT: notifica non inviata")
        return False
    cred, progetto = c

    messaggio = {
        "message": {
            "topic": tema,
            "notification": {"title": titolo, "body": corpo},
            # i dati arrivano all'app quando si tocca la notifica (devono essere testi)
            "data": {k: str(v) for k, v in (dati or {}).items()},
            "android": {
                "priority": "high",
                "notification": {
                    "channel_id": canale,
                    "tag": tag or tema,        # una nuova notifica con lo stesso tag sostituisce la vecchia
                    "icon": "ic_notifica",
                    "color": "#E5392B",
                },
            },
        }
    }
    r = requests.post(
        f"https://fcm.googleapis.com/v1/projects/{progetto}/messages:send",
        headers={"Authorization": f"Bearer {cred.token}", "Content-Type": "application/json"},
        json=messaggio,
        timeout=30,
    )
    if not r.ok:
        print(f"::warning::Notifica non inviata: Firebase {r.status_code}: {r.text[:300]}")
        return False
    print(f"  🔔 notifica inviata ({tema}): {titolo} · {corpo}")
    return True
