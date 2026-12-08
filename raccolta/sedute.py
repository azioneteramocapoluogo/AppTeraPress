"""TeraPress 2.0 · Calendario delle sedute del Consiglio comunale.

Due fonti ufficiali, lette ogni ora:
1. l'albo pretorio: gli atti "CONVOCAZIONE CONSIGLIO COMUNALE" (data e ora, escono per primi);
2. le notizie del Comune sul Consiglio: ordine del giorno, luogo, seconda convocazione, diretta.
qwen legge ogni testo nuovo e ne estrae le sedute; il codice controlla che la data sia davvero
nel testo e unisce le informazioni della stessa seduta in una riga sola della tabella "sedute".
Ogni testo si legge una volta sola (tabella "calendario_fonti").
"""

import json
import re
import sys
from datetime import date, datetime, timedelta

import requests
import trafilatura
from bs4 import BeautifulSoup

import avvisi
import supabase_db as db
from groq_ai import chiedi_con_riserva
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from prompt_albo import SISTEMA_SEDUTE

URL_ALBO = "https://albo.tinnvision.cloud/?ente=00174750679"
URL_RICERCA = "https://www.comune.teramo.it/it/news?search=consiglio+comunale"
RE_NOTIZIA = re.compile(r"consiglio comunale|seduta|convoca|commission", re.I)
MAX_TESTI = 10                 # testi nuovi letti per giro
SESSIONE = requests.Session()
SESSIONE.headers["User-Agent"] = "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre"]


# ---------- testi da leggere ----------

def gia_letti(chiavi: list[str]) -> set[str]:
    if not chiavi:
        return set()
    lista = ",".join('"' + c.replace('"', "") + '"' for c in chiavi)
    return {r["chiave"] for r in db.leggi("calendario_fonti", {"select": "chiave", "chiave": f"in.({lista})"})}


def dall_albo() -> list[dict]:
    atti = db.leggi("albo_atti", {
        "select": "numero,oggetto,pubblicato_dal",
        "tipologia": "ilike.*CONVOCAZIONE*",
        "order": "pubblicato_dal.desc",
        "limit": "30",
    })
    return [{"chiave": f"albo:{a['numero']}", "testo": a["oggetto"], "pubblicato": a["pubblicato_dal"],
             "fonte": {"fonte": "Albo pretorio", "url": URL_ALBO, "titolo": a["oggetto"][:200]}}
            for a in atti]


def dal_sito_del_comune() -> list[dict]:
    r = SESSIONE.get(URL_RICERCA, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    trovate, visti = [], set()
    for a in soup.find_all("a", href=True):
        titolo = a.get_text(" ", strip=True)
        url = a["href"].split("#")[0]
        if "/it/news/" in url and RE_NOTIZIA.search(titolo) and url not in visti:
            visti.add(url)
            trovate.append({"chiave": url, "titolo": titolo, "url": url})
    return trovate


def testo_notizia(n: dict) -> dict | None:
    r = SESSIONE.get(n["url"], timeout=30)
    r.raise_for_status()
    testo = trafilatura.extract(r.text, include_comments=False) or ""
    meta = BeautifulSoup(r.text, "html.parser").find("meta", attrs={"property": "article:published_time"})
    pubblicato = (meta.get("content") or "")[:10] if meta else ""
    if not pubblicato:
        m = re.search(r"Data\s*:?\s*(\d{1,2}) (\w+) (\d{4})", BeautifulSoup(r.text, "html.parser").get_text(" "))
        if m and m.group(2).lower() in MESI:
            pubblicato = date(int(m.group(3)), MESI.index(m.group(2).lower()) + 1, int(m.group(1))).isoformat()
    return {"chiave": n["chiave"], "testo": f"{n['titolo']}\n\n{testo}"[:6000],
            "pubblicato": pubblicato or date.today().isoformat(),
            "fonte": {"fonte": "Comune di Teramo", "url": n["url"], "titolo": n["titolo"]}}


# ---------- estrazione e controlli ----------

def _data(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _ora(v) -> str | None:
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})", str(v or ""))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m and int(m.group(1)) < 24 else None


def data_nel_testo(d: date, testo: str) -> bool:
    """La data estratta deve comparire nel testo: "30 novembre" oppure "30/11"."""
    t = testo.lower()
    return (re.search(rf"\b0?{d.day}\s+{MESI[d.month - 1]}", t) is not None
            or re.search(rf"\b0?{d.day}[/.]0?{d.month}\b", t) is not None)


def organo(v) -> str:
    o = re.sub(r"\s+", " ", str(v or "")).strip()
    if not o or ("consiglio" in o.lower() and "commission" not in o.lower()):
        return "Consiglio comunale"
    return o[:1].upper() + o[1:]


def estrai(doc: dict) -> list[dict] | None:
    """Sedute annunciate nel testo (None se l'AI non ha risposto: si riprova al giro dopo)."""
    richiesta = json.dumps({"pubblicato_il": doc["pubblicato"], "testo": doc["testo"]}, ensure_ascii=False)
    try:
        risposta, _ = chiedi_con_riserva(SISTEMA_SEDUTE, richiesta, principale=MODELLO_CONTROLLO,
                                         riserva=MODELLO_PRINCIPALE, max_tokens=1500)
    except Exception as ex:
        print(f"::warning::Calendario: lettura non riuscita, riprovo al prossimo giro: {str(ex)[:150]}")
        return None
    pubblicato = _data(doc["pubblicato"]) or date.today()
    sedute = []
    for s in risposta.get("sedute") or []:
        if not isinstance(s, dict):
            continue
        d = _data(s.get("data"))
        # la data deve essere scritta nel testo e cadere vicino alla pubblicazione
        if not d or not data_nel_testo(d, doc["testo"]) or not (
                pubblicato - timedelta(days=3) <= d <= pubblicato + timedelta(days=120)):
            print(f"    scartata (data non trovata nel testo o fuori periodo): {s.get('data')}")
            continue
        d2 = _data(s.get("seconda_data"))
        if d2 and not data_nel_testo(d2, doc["testo"]):
            d2 = None
        argomenti = [re.sub(r"\s+", " ", str(x)).strip() for x in (s.get("argomenti") or []) if str(x).strip()]
        streaming = str(s.get("streaming") or "").strip()
        sedute.append({
            "organo": organo(s.get("organo")),
            "data": d.isoformat(),
            "ora": _ora(s.get("ora")),
            "seconda_data": d2.isoformat() if d2 else None,
            "seconda_ora": _ora(s.get("seconda_ora")) if d2 else None,
            "luogo": (str(s.get("luogo") or "").strip() or None),
            "tipo": s.get("tipo") if s.get("tipo") in ("straordinaria", "interrogazioni") else None,
            "argomenti": argomenti[:30],
            "streaming": streaming if streaming.startswith("http") and streaming in doc["testo"] else None,
        })
    return sedute


def unisci(seduta: dict, fonte: dict) -> None:
    """Crea la seduta o completa quella che c'è già (stesso organo, stesso giorno)."""
    esistente = db.leggi("sedute", {"select": "*", "organo": f"eq.{seduta['organo']}",
                                    "data": f"eq.{seduta['data']}"})
    if not esistente:
        db.crea("sedute", {**seduta, "fonti": [fonte]})
        print(f"  ✚ {seduta['organo']} del {seduta['data']} {seduta['ora'] or ''} · {len(seduta['argomenti'])} argomenti")
        return
    vecchia = esistente[0]
    dati = {}
    for campo in ("ora", "seconda_data", "seconda_ora", "luogo", "tipo", "streaming"):
        if seduta.get(campo) and not vecchia.get(campo):
            dati[campo] = seduta[campo]
    # argomenti: si aggiungono quelli nuovi (es. "integrazione dell'ordine del giorno")
    noti = {a.lower() for a in vecchia.get("argomenti") or []}
    aggiunti = [a for a in seduta["argomenti"] if a.lower() not in noti]
    if aggiunti:
        dati["argomenti"] = (vecchia.get("argomenti") or []) + aggiunti
    if fonte["url"] not in {f.get("url") for f in vecchia.get("fonti") or []} or fonte["fonte"] == "Albo pretorio":
        dati["fonti"] = (vecchia.get("fonti") or []) + [fonte]
    if dati:
        dati["aggiornata_il"] = datetime.now().astimezone().isoformat()
        db.aggiorna("sedute", {"id": f"eq.{vecchia['id']}"}, dati)
        print(f"  ✎ {seduta['organo']} del {seduta['data']}: aggiornati {', '.join(k for k in dati if k != 'aggiornata_il')}")


def main() -> int:
    # promemoria delle sedute già in calendario (la sera prima e poco prima dell'inizio)
    try:
        avvisi.promemoria_sedute()
    except Exception as ex:
        print(f"::warning::Promemoria delle sedute non inviati: {str(ex)[:200]}")

    documenti = dall_albo()
    try:
        notizie = dal_sito_del_comune()
    except Exception as ex:
        print(f"::warning::Sito del Comune non raggiungibile per il calendario: {str(ex)[:150]}")
        notizie = []
    letti = gia_letti([d["chiave"] for d in documenti] + [n["chiave"] for n in notizie])
    documenti = [d for d in documenti if d["chiave"] not in letti]
    notizie = [n for n in notizie if n["chiave"] not in letti]
    print(f"Calendario: {len(documenti)} convocazioni nuove dall'albo, {len(notizie)} notizie nuove dal Comune")

    elaborati = 0
    for d in documenti + notizie:
        if elaborati >= MAX_TESTI:
            break
        if "url" in d:   # notizia del Comune: si scarica il testo
            try:
                d = testo_notizia(d)
            except Exception as ex:
                print(f"::warning::Notizia del Comune non leggibile: {d['url']} ({str(ex)[:100]})")
                continue
        sedute = estrai(d)
        elaborati += 1
        if sedute is None:
            continue
        print(f"  {d['fonte']['titolo'][:90]} → {len(sedute)} sedute")
        for s in sedute:
            unisci(s, d["fonte"])
        db.crea("calendario_fonti", {"chiave": d["chiave"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
