"""TeraPress 2.0 · Albo pretorio del Comune di Teramo.

1. Legge la pagina dell'albo (tutti gli atti in pubblicazione, di solito 200-300)
   e salva in "albo_atti" solo quelli nuovi.
2. Per ogni atto legge nell'oggetto la cifra in euro più alta (senza AI)
   e segna le entrate del Comune, che non sono spese.
3. Per le spese da 5.000 euro in su gpt-oss scrive una riga in italiano semplice.
   L'importo resta quello letto nell'atto: l'AI non lo scrive e non lo tocca.
4. Per ogni atto legge l'elenco degli allegati (i PDF della determina, della delibera...) dall'API
   dell'albo e salva i link per scaricarli. I link restano validi anche dopo la pubblicazione.
Se il sito dell'albo non risponde, il giro finisce con un avviso e riprova all'ora dopo.
"""

import json
import re
import sys
import time
from datetime import datetime
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

import avvisi
import supabase_db as db
from groq_ai import chiedi_con_riserva
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from prompt_albo import SISTEMA_ALBO

BASE_ALBO = "https://albo.tinnvision.cloud"
ENTE = "00174750679"
URL_ALBO = f"{BASE_ALBO}/?ente={ENTE}"
MAX_ALLEGATI = 300            # atti di cui leggere gli allegati per giro
# l'API del dettaglio risponde solo alle richieste fatte "dalla pagina" (come fa il sito con jQuery)
INTESTAZIONI_API = {
    "User-Agent": "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Referer": URL_ALBO,
}
SOGLIA = 5000                 # spese "rilevanti", in euro
DESCRIZIONI_PER_CHIAMATA = 15
MAX_DESCRIZIONI = 45          # per giro; le altre al giro dopo

# una cifra in euro: "€ 30.834,00", "€.14.125,50", "EURO 2659,94", "219,74 EURO"
_NUMERO = r"(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?)"
RE_IMPORTO = [
    re.compile(r"(?:€|\beuro\b)\s*\.?\s*" + _NUMERO, re.I),
    re.compile(_NUMERO + r"\s*(?:€|\beuro\b)", re.I),
]
RE_ENTRATA = re.compile(r"accertament\w*\s+(?:di\s+|d['’]\s*)?entrat|introit|riscossion|incass", re.I)
RE_CIFRE_EURO = re.compile(r"€|\beuro\b|\d{1,3}\.\d{3}", re.I)


def importo(oggetto: str) -> float | None:
    """La cifra in euro più alta scritta nell'oggetto (None se non ce n'è)."""
    cifre = []
    for schema in RE_IMPORTO:
        for m in schema.finditer(oggetto or ""):
            try:
                cifre.append(float(m.group(1).replace(".", "").replace(",", ".")))
            except ValueError:
                pass
    cifre = [c for c in cifre if c > 0]
    return max(cifre) if cifre else None


def data_iso(testo: str) -> str | None:
    try:
        return datetime.strptime(testo.strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def leggi_albo() -> list[dict]:
    r = requests.get(URL_ALBO, timeout=60, headers={
        "User-Agent": "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"})
    r.raise_for_status()
    tabella = BeautifulSoup(r.text, "html.parser").find("table")
    if tabella is None:
        raise RuntimeError("nella pagina dell'albo non c'è la tabella degli atti")
    atti = []
    for tr in tabella.find_all("tr")[1:]:
        c = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(c) < 9 or not re.match(r"\d{4}/\d+", c[1]):
            continue
        periodo = [p.strip() for p in c[8].split(" - ")]
        dal = data_iso(periodo[0]) if periodo else None
        if not dal:
            continue
        tipologia, _, atto = c[3].partition(" NR.")
        oggetto = re.sub(r"\s+", " ", c[4]).strip()
        cifra = importo(oggetto)
        atti.append({
            "numero": c[1],
            "pubblicato_dal": dal,
            "pubblicato_al": data_iso(periodo[1]) if len(periodo) > 1 else None,
            "provenienza": re.sub(r"\s+", " ", c[2]).strip() or None,
            "tipologia": tipologia.strip(),
            "atto": ("NR." + atto).strip() if atto else None,
            "oggetto": oggetto,
            "importo": cifra,
            "entrata": bool(cifra and RE_ENTRATA.search(oggetto)),
            "reg_generale": c[5] if c[5] not in ("", "0") else None,
        })
    return atti


def descrivi() -> int:
    """Una riga in italiano semplice per le spese da 5.000 euro in su che non l'hanno ancora."""
    da_fare = db.leggi("albo_atti", {
        "select": "numero,tipologia,oggetto",
        "descrizione": "is.null",
        "importo": f"gte.{SOGLIA}",
        "entrata": "is.false",
        "order": "pubblicato_dal.desc",
        "limit": str(MAX_DESCRIZIONI),
    })
    scritte = 0
    for i in range(0, len(da_fare), DESCRIZIONI_PER_CHIAMATA):
        gruppo = da_fare[i:i + DESCRIZIONI_PER_CHIAMATA]
        richiesta = json.dumps({"atti": [{"numero": a["numero"], "tipologia": a["tipologia"],
                                          "oggetto": a["oggetto"][:700]} for a in gruppo]}, ensure_ascii=False)
        try:
            risposta, _ = chiedi_con_riserva(SISTEMA_ALBO, richiesta, principale=MODELLO_PRINCIPALE,
                                             riserva=MODELLO_CONTROLLO, max_tokens=2000)
        except Exception as ex:
            print(f"::warning::Descrizioni dell'albo non disponibili, riprovo al prossimo giro: {str(ex)[:200]}")
            break
        validi = {a["numero"] for a in gruppo}
        for d in risposta.get("descrizioni") or []:
            numero, testo = str(d.get("numero") or ""), str(d.get("testo") or "").strip()
            # l'AI non deve scrivere cifre in euro: l'importo vero lo mostra l'app
            if numero not in validi or not testo or len(testo) > 220 or RE_CIFRE_EURO.search(testo):
                continue
            db.aggiorna("albo_atti", {"numero": f"eq.{numero}"}, {"descrizione": testo[:1].upper() + testo[1:]})
            scritte += 1
    return scritte


def allegati_di(numero: str, sessione: requests.Session) -> list[dict] | None:
    """Gli allegati di un atto dall'API dell'albo (None se l'API non risponde: si riprova)."""
    r = sessione.get(f"{BASE_ALBO}/api/pubblicazioni/{numero.replace('/', '-')}",
                     params={"ente": ENTE}, headers=INTESTAZIONI_API, timeout=30)
    if not r.ok or "json" not in (r.headers.get("content-type") or ""):
        return None
    dati = r.json()
    pub = dati.get("pubblicazioneAlbo") or {}
    annullata = ((dati.get("datiClient") or {}).get("annullamento") or {}).get("isAnnullata")
    if annullata:
        return []
    allegati = []
    for a in (dati.get("allegati") or {}).get("items") or []:
        nome = str(a.get("NOMEALLEGATO") or "").strip()
        if not nome or a.get("PROGRESSIVO") is None:
            continue
        codice = f"{pub.get('ANNO')}_{pub.get('PROGRESSIVO')}_{a.get('PROGRESSIVO')}_{quote(str(a.get('tipoAllegato') or 'ALLEG'))}"
        allegati.append({
            "nome": nome,
            "descrizione": str(a.get("DESCALLEGATO") or "").strip() or None,
            "url": f"{BASE_ALBO}/allegati/{codice}?ente={ENTE}",
        })
    return allegati


def leggi_allegati() -> int:
    da_fare = db.leggi("albo_atti", {
        "select": "numero",
        "allegati": "is.null",
        "order": "pubblicato_dal.desc",
        "limit": str(MAX_ALLEGATI),
    })
    sessione = requests.Session()
    letti = falliti = 0
    for a in da_fare:
        try:
            allegati = allegati_di(a["numero"], sessione)
        except (requests.RequestException, ValueError):
            allegati = None
        if allegati is None:
            falliti += 1
            if falliti >= 5 and letti == 0:
                print("::warning::API degli allegati dell'albo non disponibile, riprovo al prossimo giro")
                break
            continue
        db.aggiorna("albo_atti", {"numero": f"eq.{a['numero']}"}, {"allegati": allegati})
        letti += 1
        time.sleep(0.2)   # cortesia verso il sito
    return letti


def main() -> int:
    try:
        atti = leggi_albo()
    except Exception as ex:
        print(f"::warning::Albo pretorio non raggiungibile, riprovo al prossimo giro: {str(ex)[:200]}")
        return 0
    if not atti:
        print("::warning::Albo pretorio: nessun atto letto (la pagina è cambiata?)")
        return 0

    nuovi = db.inserisci_nuovi("albo_atti", atti, "numero")
    con_importo = sum(1 for a in atti if a["importo"])
    print(f"Albo pretorio: {len(atti)} atti in pubblicazione ({con_importo} con importo) · nuovi salvati: {len(nuovi)}")
    for a in sorted(nuovi, key=lambda a: -(a.get("importo") or 0))[:10]:
        cifra = f"{a['importo']:>12,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".") if a.get("importo") else " " * 14
        print(f"  {a['numero']}  {cifra}  {a['oggetto'][:100]}")

    scritte = descrivi()
    if scritte:
        print(f"  descrizioni in italiano semplice scritte: {scritte}")
    letti = leggi_allegati()
    if letti:
        print(f"  allegati letti per {letti} atti")
    try:
        avvisi.avvisa_spese()
    except Exception as ex:
        print(f"::warning::Notifiche delle spese non inviate: {str(ex)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
