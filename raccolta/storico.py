"""TeraPress 2.0 · Storico dell'albo pretorio (si lancia a mano, una volta).

La pagina dell'albo mostra solo gli atti in pubblicazione (gli ultimi 15-30 giorni),
ma l'API del dettaglio risponde anche per quelli scaduti. Qui si leggono uno per uno
tutti i numeri di pubblicazione dell'anno che mancano nel database, dal più recente al più vecchio,
così il resoconto dell'albo ha i dati di tutto l'anno.

- Gli atti recuperati NON fanno partire le notifiche delle spese (avvisata_il già pieno).
- Le descrizioni in italiano semplice, la fase e il beneficiario li scrive poi l'AI,
  pochi alla volta, nei giri orari normali (albo.py).
- Se il tempo finisce, basta rilanciarlo: riparte dai numeri che mancano.
"""

import os
import re
import sys
import time
from datetime import datetime, timezone

import requests

import supabase_db as db
from albo import allegati_da, area_breve, dettaglio, fase_da_regole, importo, RE_ENTRATA

ANNO = int(os.environ.get("ANNO_STORICO") or datetime.now().year)
MINUTI_MASSIMI = 100
PAUSA = 0.25                    # secondi tra una richiesta e l'altra: cortesia verso il sito
BLOCCO = 50                     # atti salvati per volta
MANCANTI_DI_FILA = 200          # tanti numeri di fila senza risposta = siamo arrivati all'inizio dell'anno


def _data(testo) -> str | None:
    t = str(testo or "")[:10]
    return t if re.match(r"\d{4}-\d{2}-\d{2}$", t) else None


def atto_da(numero: str, dati: dict, adesso: str) -> dict | None:
    pub = dati.get("pubblicazioneAlbo") or {}
    client = dati.get("datiClient") or {}
    if not pub or (client.get("annullamento") or {}).get("isAnnullata"):
        return None
    dal = _data(pub.get("DATAINIZIOPUBBL"))
    oggetto = re.sub(r"\s+", " ", str(pub.get("OGGETTO") or "")).strip()
    if not dal or not oggetto:
        return None
    provenienza = re.sub(r"\s+", " ", str(pub.get("area") or "")).strip() or None
    cifra = importo(oggetto)
    reg = pub.get("numRegistroGenerale")
    return {
        "numero": numero,
        "pubblicato_dal": dal,
        "pubblicato_al": _data(pub.get("DATAFINEPUBBL")),
        "provenienza": provenienza,
        "tipologia": str(pub.get("DESCR_NATURA_ATTO") or "").strip() or "ATTO",
        "atto": str(client.get("tipoligaContent") or "").strip() or None,
        "oggetto": oggetto,
        "importo": cifra,
        "entrata": bool(cifra and RE_ENTRATA.search(oggetto)),
        "reg_generale": str(reg) if reg not in (None, 0, "0", "") else None,
        "fase": fase_da_regole(oggetto),
        "area": area_breve(provenienza),
        "allegati": allegati_da(dati),
        "avvisata_il": adesso,          # niente notifiche per gli atti vecchi
    }


def numeri_presenti() -> set[str]:
    presenti: set[str] = set()
    inizio = 0
    while True:
        righe = db.leggi("albo_atti", {"select": "numero", "numero": f"like.{ANNO}/*",
                                       "order": "numero", "limit": "1000", "offset": str(inizio)})
        presenti |= {r["numero"] for r in righe}
        if len(righe) < 1000:
            return presenti
        inizio += 1000


def main() -> int:
    presenti = numeri_presenti()
    progressivi = [int(n.split("/")[1]) for n in presenti if n.split("/")[1].isdigit()]
    ultimo = max(progressivi) if progressivi else 6000
    print(f"Storico {ANNO}: {len(presenti)} atti già salvati, cerco quelli mancanti da {ANNO}/{ultimo} all'indietro")

    sessione = requests.Session()
    inizio = time.monotonic()
    adesso = datetime.now(timezone.utc).isoformat()
    da_salvare: list[dict] = []
    salvati = vuoti = di_fila = 0

    def salva() -> None:
        nonlocal salvati, da_salvare
        if da_salvare:
            salvati += len(db.inserisci_nuovi("albo_atti", da_salvare, "numero"))
            da_salvare = []

    for prog in range(ultimo, 0, -1):
        numero = f"{ANNO}/{prog}"
        if numero in presenti:
            continue
        if time.monotonic() - inizio > MINUTI_MASSIMI * 60:
            print(f"::warning::Tempo finito a {numero}: rilancia lo storico per continuare")
            break
        try:
            dati = dettaglio(numero, sessione)
        except (requests.RequestException, ValueError):
            dati = None
        atto = atto_da(numero, dati, adesso) if dati else None
        if atto is None:
            vuoti += 1
            di_fila += 1
            if di_fila >= MANCANTI_DI_FILA:
                print(f"{MANCANTI_DI_FILA} numeri di fila senza atto: fine a {numero}")
                break
        else:
            di_fila = 0
            da_salvare.append(atto)
            if len(da_salvare) >= BLOCCO:
                salva()
                print(f"  … fino a {numero}: {salvati} atti salvati")
        time.sleep(PAUSA)
    salva()
    minuti = (time.monotonic() - inizio) / 60
    print(f"Storico {ANNO}: {salvati} atti recuperati, {vuoti} numeri senza atto, {minuti:.0f} minuti")
    return 0


if __name__ == "__main__":
    sys.exit(main())
