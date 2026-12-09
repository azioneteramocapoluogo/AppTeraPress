"""TeraPress 2.0 · Testo dei PDF delle determine senza cifra nell'oggetto.

Molte determine non scrivono l'importo nell'oggetto: la cifra c'è solo nel PDF.
Qui, senza AI, si scarica il PDF dell'atto, se ne estrae il testo e se ne salva un estratto
in albo_atti.testo_pdf: l'inizio, la parte dove il dirigente "DETERMINA" e i pezzi intorno a ogni cifra in euro.
Di notte Claude legge l'estratto e scrive l'importo con la frase esatta che lo contiene
(il database accetta la cifra solo se quella frase c'è davvero nel testo: funzione albo_rivedi).

- Nei giri orari (albo.py) se ne leggono pochi alla volta, dai più recenti.
- Per l'arretrato: workflow "Testi dei PDF" (testi_pdf.yml), oppure  python raccolta/testi_pdf.py 1200
- PDF senza testo (scansioni) o atti senza PDF: testo_pdf = '' (non si riprovano).
"""

import io
import re
import sys
import time
from datetime import datetime, timezone

import requests
from pypdf import PdfReader

import supabase_db as db

MAX_PER_GIRO = 60             # nei giri orari
MAX_SECONDI = 240             # tempo massimo nei giri orari
MAX_BYTE = 15 * 1024 * 1024
MAX_PAGINE = 12
LUNGHEZZA_MAX = 8000          # caratteri salvati per atto
INTESTAZIONI = {"User-Agent": "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"}

RE_EURO = re.compile(r"€|\beuro\b|\beur\b", re.I)
RE_DETERMINA = re.compile(r"\bD\s?E\s?T\s?E\s?R\s?M\s?I\s?N\s?A\b")   # il dispositivo, in maiuscolo


def scegli_pdf(allegati: list[dict]) -> dict | None:
    """L'allegato con il testo dell'atto: di solito "Atto Esecutivo" o "Determina"."""
    pdf = [a for a in allegati or [] if str(a.get("nome") or "").lower().endswith(".pdf") and a.get("url")]
    for a in pdf:
        testo = f"{a.get('descrizione') or ''} {a.get('nome') or ''}".lower()
        if "esecutivo" in testo or "determina" in testo:
            return a
    return pdf[0] if pdf else None


def testo_del_pdf(contenuto: bytes) -> str:
    lettore = PdfReader(io.BytesIO(contenuto))
    pagine = []
    for pagina in lettore.pages[:MAX_PAGINE]:
        try:
            pagine.append(pagina.extract_text() or "")
        except Exception:
            pagine.append("")
    testo = " ".join(pagine)
    # alcuni PDF contengono caratteri di controllo (anche \x00) che il database non accetta
    testo = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f�]", " ", testo)
    return re.sub(r"\s+", " ", testo).strip()


def estratto(testo: str) -> str:
    """Inizio, dispositivo e i pezzi intorno alle cifre in euro, uniti senza ripetizioni."""
    if not testo:
        return ""
    intervalli = [(0, min(len(testo), 1200))]
    dispositivo = list(RE_DETERMINA.finditer(testo))
    if dispositivo:
        inizio = dispositivo[-1].start()
        intervalli.append((inizio, min(len(testo), inizio + 3000)))
    for m in RE_EURO.finditer(testo):
        intervalli.append((max(0, m.start() - 250), min(len(testo), m.end() + 250)))
    intervalli.sort()
    uniti: list[list[int]] = []
    for a, b in intervalli:
        if uniti and a <= uniti[-1][1]:
            uniti[-1][1] = max(uniti[-1][1], b)
        else:
            uniti.append([a, b])
    pezzi, totale = [], 0
    for a, b in uniti:
        pezzo = testo[a:b].strip()
        if totale + len(pezzo) > LUNGHEZZA_MAX:
            pezzo = pezzo[: max(0, LUNGHEZZA_MAX - totale)]
        if pezzo:
            pezzi.append(pezzo)
            totale += len(pezzo)
        if totale >= LUNGHEZZA_MAX:
            break
    return " […] ".join(pezzi)


def leggi(massimo: int = MAX_PER_GIRO, secondi: int = MAX_SECONDI) -> int:
    """Estrae il testo dei PDF delle determine senza cifra, dalle più recenti. Restituisce quante ne ha lette."""
    da_fare = db.leggi("albo_atti", {
        "select": "numero,allegati",
        "importo": "is.null",
        "entrata": "is.false",
        "tipologia": "ilike.DETERMINAZIONE*",
        "testo_pdf": "is.null",
        "allegati": "not.is.null",
        "order": "pubblicato_dal.desc",
        "limit": str(massimo),
    })
    sessione = requests.Session()
    inizio = time.monotonic()
    letti = falliti_di_fila = 0
    for a in da_fare:
        if time.monotonic() - inizio > secondi:
            break
        adesso = datetime.now(timezone.utc).isoformat()
        allegato = scegli_pdf(a.get("allegati") or [])
        if allegato is None:
            db.aggiorna("albo_atti", {"numero": f"eq.{a['numero']}"}, {"testo_pdf": "", "pdf_letto_il": adesso})
            continue
        try:
            r = sessione.get(allegato["url"], headers=INTESTAZIONI, timeout=60)
            r.raise_for_status()
            contenuto = r.content[:MAX_BYTE]
            if not contenuto.startswith(b"%PDF"):
                raise ValueError("non è un PDF")
        except (requests.RequestException, ValueError) as ex:
            falliti_di_fila += 1
            if falliti_di_fila >= 5:
                print(f"::warning::PDF dell'albo non raggiungibili, riprovo al prossimo giro: {str(ex)[:150]}")
                break
            continue
        falliti_di_fila = 0
        try:
            testo = estratto(testo_del_pdf(contenuto))
        except Exception as ex:
            print(f"  {a['numero']}: PDF illeggibile ({str(ex)[:80]})")
            testo = ""
        try:
            db.aggiorna("albo_atti", {"numero": f"eq.{a['numero']}"}, {"testo_pdf": testo, "pdf_letto_il": adesso})
        except RuntimeError as ex:
            # testo che il database rifiuta: lo segno come PDF senza testo, così non si riprova all'infinito
            print(f"  {a['numero']}: testo non salvato ({str(ex)[:100]})")
            db.aggiorna("albo_atti", {"numero": f"eq.{a['numero']}"}, {"testo_pdf": "", "pdf_letto_il": adesso})
        letti += 1
        time.sleep(0.25)   # cortesia verso il sito
    return letti


if __name__ == "__main__":
    quanti = int(sys.argv[1]) if len(sys.argv) > 1 else MAX_PER_GIRO
    fatti = leggi(quanti, secondi=110 * 60)
    print(f"Testi dei PDF estratti: {fatti}")
