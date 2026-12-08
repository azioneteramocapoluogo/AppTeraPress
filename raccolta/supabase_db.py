"""Accesso a Supabase tramite API REST diretta (niente libreria supabase-py,
che non supporta le nuove chiavi sb_secret_)."""

import os
from datetime import datetime

from urllib.parse import urlparse

import requests

# Teniamo solo "https://xxxx.supabase.co": se nel secret c'è anche
# "/rest/v1" o altro, lo togliamo (altrimenti Supabase risponde PGRST125).
_u = urlparse(os.environ["SUPABASE_URL"].strip())
URL = f"{_u.scheme}://{_u.netloc}"
KEY = os.environ["SUPABASE_KEY"]

HEADERS = {"apikey": KEY, "Content-Type": "application/json"}
# Le vecchie chiavi (JWT) vogliono anche l'header Authorization;
# le nuove sb_secret_ / sb_publishable_ no.
if not KEY.startswith("sb_"):
    HEADERS["Authorization"] = f"Bearer {KEY}"

TABELLA = f"{URL}/rest/v1/articoli"


def inserisci(righe: list[dict]) -> int:
    """Inserisce gli articoli ignorando quelli già presenti (stesso url).
    Restituisce quanti sono davvero nuovi."""
    nuovi = 0
    for i in range(0, len(righe), 50):
        blocco = righe[i:i + 50]
        r = requests.post(
            TABELLA,
            params={"on_conflict": "url", "select": "url"},
            headers={**HEADERS, "Prefer": "resolution=ignore-duplicates,return=representation"},
            json=blocco,
            timeout=30,
        )
        if not r.ok:
            raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")
        nuovi += len(r.json())
    return nuovi


def url_esistenti(urls: list[str]) -> set[str]:
    """Quali di questi url sono già nel database."""
    if not urls:
        return set()
    lista = ",".join('"' + u.replace('"', "") + '"' for u in urls)
    r = requests.get(
        TABELLA,
        params={"select": "url", "url": f"in.({lista})"},
        headers=HEADERS,
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")
    return {riga["url"] for riga in r.json()}


def ultimo_raccolto(fonte: str) -> datetime | None:
    """Quando è stato raccolto l'ultimo articolo nuovo di questa fonte."""
    r = requests.get(
        TABELLA,
        params={
            "select": "raccolto_il",
            "fonte": f"eq.{fonte}",
            "order": "raccolto_il.desc",
            "limit": "1",
        },
        headers=HEADERS,
        timeout=30,
    )
    if not r.ok or not r.json():
        return None
    return datetime.fromisoformat(r.json()[0]["raccolto_il"])


def da_filtrare(limite: int = 200) -> list[dict]:
    """Articoli ancora da passare al filtro politico, dal più vecchio."""
    r = requests.get(
        TABELLA,
        params={
            "select": "id,fonte,titolo,testo",
            "stato": "eq.da_filtrare",
            "order": "raccolto_il.asc",
            "limit": str(limite),
        },
        headers=HEADERS,
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")
    return r.json()


def segna_filtrato(id_articolo: int, stato: str, motivo: str) -> None:
    from datetime import timezone
    r = requests.patch(
        TABELLA,
        params={"id": f"eq.{id_articolo}"},
        headers={**HEADERS, "Prefer": "return=minimal"},
        json={
            "stato": stato,
            "motivo_filtro": (motivo or "")[:500],
            "filtrato_il": datetime.now(timezone.utc).isoformat(),
        },
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")


# ---------- funzioni generiche (tappa 2b in poi) ----------

def _url(tabella: str) -> str:
    return f"{URL}/rest/v1/{tabella}"


def leggi(tabella: str, parametri: dict) -> list[dict]:
    r = requests.get(_url(tabella), params=parametri, headers=HEADERS, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Supabase {tabella} {r.status_code}: {r.text[:300]}")
    return r.json()


def crea(tabella: str, righe: list[dict] | dict) -> list[dict]:
    """Inserisce e restituisce le righe create (con il loro id)."""
    r = requests.post(
        _url(tabella),
        headers={**HEADERS, "Prefer": "return=representation"},
        json=righe,
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {tabella} {r.status_code}: {r.text[:300]}")
    return r.json()


def inserisci_nuovi(tabella: str, righe: list[dict], chiave: str) -> list[dict]:
    """Inserisce le righe ignorando quelle già presenti (stessa chiave).
    Restituisce solo le righe davvero nuove."""
    nuove = []
    for i in range(0, len(righe), 100):
        r = requests.post(
            _url(tabella),
            params={"on_conflict": chiave},
            headers={**HEADERS, "Prefer": "resolution=ignore-duplicates,return=representation"},
            json=righe[i:i + 100],
            timeout=30,
        )
        if not r.ok:
            raise RuntimeError(f"Supabase {tabella} {r.status_code}: {r.text[:300]}")
        nuove += r.json()
    return nuove


def aggiorna(tabella: str, filtri: dict, dati: dict) -> None:
    r = requests.patch(
        _url(tabella),
        params=filtri,
        headers={**HEADERS, "Prefer": "return=minimal"},
        json=dati,
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {tabella} {r.status_code}: {r.text[:300]}")


def elimina(tabella: str, filtri: dict) -> None:
    r = requests.delete(
        _url(tabella),
        params=filtri,
        headers={**HEADERS, "Prefer": "return=minimal"},
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Supabase {tabella} {r.status_code}: {r.text[:300]}")
