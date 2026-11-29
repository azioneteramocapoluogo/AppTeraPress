"""TeraPress 2.0 · Tappa 1 · Raccolta oraria.

Legge tutte le fonti, salva in Supabase solo gli articoli nuovi
e segnala le fonti che non pubblicano da troppo tempo.
Nessuna AI in questa tappa: solo raccolta.
"""

import html
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser
import requests
import trafilatura
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import warnings

import supabase_db as db

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
from fonti import FONTI

SESSIONE = requests.Session()
SESSIONE.headers["User-Agent"] = (
    "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"
)
TIMEOUT = 20
MAX_TESTO = 20000          # caratteri di testo conservati per articolo
MAX_DUEPUNTI = 15          # articoli de I Due Punti aperti per ogni giro
MAX_IMMAGINI = 30          # pagine aperte per giro per cercare l'immagine mancante

RE_DUEPUNTI = re.compile(
    r"^(?:https?://(?:www\.)?iduepunti\.it)?/(\d{2})-(\d{2})-(\d{4})/[^/?#]+/?$"
)


# ---------- utilità ----------

def pulisci(frammento_html: str) -> str:
    """Da HTML a testo semplice, spazi compattati."""
    if not frammento_html:
        return ""
    testo = BeautifulSoup(frammento_html, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", html.unescape(testo)).strip()


def data_da_struct(t) -> str | None:
    if not t:
        return None
    return datetime(*t[:6], tzinfo=timezone.utc).isoformat()


def prima_immagine(frammento_html: str) -> str | None:
    if not frammento_html:
        return None
    img = BeautifulSoup(frammento_html, "html.parser").find("img", src=True)
    return img["src"] if img else None


RE_CODE_FEED = [
    # "L'articolo ... proviene da Piazza Martiri News ." (firma automatica di WordPress)
    re.compile(r"\s*L[’']articolo .{0,400}? proviene da .{0,80}?\s*\.?\s*$", re.S),
    re.compile(r"\s*The post .{0,400}? appeared first on .{0,80}?\.?\s*$", re.S),
    re.compile(r"\s*\(Immagine di repertorio\)\s*", re.I),
]


def togli_code_feed(testo: str) -> str:
    for r in RE_CODE_FEED:
        testo = r.sub(" ", testo)
    return testo.strip()


def immagine_da_pagina(url: str) -> str | None:
    """Per i feed senza immagini: legge og:image dalla pagina dell'articolo."""
    try:
        r = SESSIONE.get(url, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException:
        return None
    p = BeautifulSoup(r.text, "html.parser")
    for attr, nome in (("property", "og:image"), ("name", "twitter:image")):
        tag = p.find("meta", attrs={attr: nome})
        if tag and tag.get("content"):
            return urljoin(url, tag["content"])
    return None


def articolo(url, fonte, titolo, testo, immagine=None, categorie=None,
             autore=None, pubblicato=None) -> dict:
    """Tutte le righe devono avere le stesse chiavi (lo richiede Supabase)."""
    testo = togli_code_feed(testo or "")[:MAX_TESTO]
    return {
        "url": url.strip(),
        "fonte": fonte,
        "titolo": (titolo or "").strip()[:500] or "(senza titolo)",
        "sommario": testo[:400],
        "testo": testo,
        "immagine_url": immagine,
        "categorie": categorie or [],
        "autore": autore,
        "pubblicato_il": pubblicato,
    }


# ---------- lettori ----------

def leggi_rss(fonte: dict) -> list[dict]:
    r = SESSIONE.get(fonte["url"], timeout=TIMEOUT)
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    risultati = []
    for e in feed.entries:
        link = e.get("link")
        if not link:
            continue
        contenuto = e.content[0].value if e.get("content") else e.get("summary", "")
        immagine = None
        for m in e.get("media_content", []) + e.get("media_thumbnail", []):
            if m.get("url"):
                immagine = m["url"]
                break
        if not immagine:
            for l in e.get("links", []):
                if l.get("rel") == "enclosure" and l.get("type", "").startswith("image"):
                    immagine = l.get("href")
                    break
        if not immagine:
            immagine = prima_immagine(contenuto)
        risultati.append(articolo(
            url=link,
            fonte=fonte["nome"],
            titolo=html.unescape(e.get("title", "")),
            testo=pulisci(contenuto),
            immagine=immagine,
            categorie=[t.get("term") for t in e.get("tags", []) if t.get("term")],
            autore=e.get("author"),
            pubblicato=data_da_struct(e.get("published_parsed") or e.get("updated_parsed")),
        ))
    return risultati


def leggi_wordpress(fonte: dict) -> list[dict]:
    r = SESSIONE.get(fonte["riserva_wp"], timeout=TIMEOUT)
    r.raise_for_status()
    risultati = []
    for p in r.json():
        immagine = None
        try:
            immagine = p["_embedded"]["wp:featuredmedia"][0]["source_url"]
        except (KeyError, IndexError, TypeError):
            pass
        data = p.get("date_gmt")
        risultati.append(articolo(
            url=p["link"],
            fonte=fonte["nome"],
            titolo=pulisci(p.get("title", {}).get("rendered", "")),
            testo=pulisci(p.get("content", {}).get("rendered", "")),
            immagine=immagine,
            pubblicato=f"{data}+00:00" if data else None,
        ))
    return risultati


def leggi_duepunti(fonte: dict) -> list[dict]:
    """I Due Punti non ha RSS: si prendono dalla homepage i link con la data
    nell'indirizzo (/gg-mm-aaaa/titolo) e si apre ogni articolo nuovo."""
    r = SESSIONE.get(fonte["url"], timeout=TIMEOUT)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    trovati = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if RE_DUEPUNTI.match(href):
            completo = urljoin(fonte["url"], href)
            if completo not in trovati:
                trovati.append(completo)

    gia_salvati = db.url_esistenti(trovati)
    nuovi = [u for u in trovati if u not in gia_salvati][:MAX_DUEPUNTI]

    risultati = []
    for url in nuovi:
        time.sleep(1)  # cortesia verso il sito
        try:
            pagina = SESSIONE.get(url, timeout=TIMEOUT)
            pagina.raise_for_status()
        except requests.RequestException as ex:
            print(f"  I Due Punti: non riesco ad aprire {url}: {ex}")
            continue

        testo = trafilatura.extract(pagina.text, include_comments=False) or ""
        meta = trafilatura.extract_metadata(pagina.text)
        p = BeautifulSoup(pagina.text, "html.parser")

        titolo = getattr(meta, "title", None)
        if not titolo:
            og = p.find("meta", property="og:title")
            titolo = og["content"] if og and og.get("content") else url

        og_img = p.find("meta", property="og:image")
        immagine = og_img["content"] if og_img and og_img.get("content") else None

        pubblicato = None
        art_time = p.find("meta", property="article:published_time")
        if art_time and art_time.get("content"):
            pubblicato = art_time["content"]
        else:
            g, m, a = RE_DUEPUNTI.match(url).groups()
            pubblicato = f"{a}-{m}-{g}T12:00:00+01:00"

        risultati.append(articolo(
            url=url,
            fonte=fonte["nome"],
            titolo=titolo,
            testo=testo,
            immagine=immagine,
            autore=getattr(meta, "author", None),
            pubblicato=pubblicato,
        ))
    return risultati


# ---------- programma principale ----------

def raccogli_fonte(fonte: dict) -> list[dict]:
    if fonte["tipo"] == "html":
        return leggi_duepunti(fonte)
    try:
        articoli = leggi_rss(fonte)
        if articoli or "riserva_wp" not in fonte:
            return articoli
        print(f"  {fonte['nome']}: feed vuoto, provo l'API WordPress")
    except Exception as ex:
        if "riserva_wp" not in fonte:
            raise
        print(f"  {fonte['nome']}: feed non disponibile ({ex}), provo l'API WordPress")
    return leggi_wordpress(fonte)


def main() -> int:
    print(f"Raccolta del {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    tutti: dict[str, dict] = {}
    fonti_fallite = []

    for fonte in FONTI:
        try:
            articoli = raccogli_fonte(fonte)
            for a in articoli:
                tutti.setdefault(a["url"], a)   # se un url compare due volte vince il primo
            print(f"  {fonte['nome']} ({fonte['url']}): {len(articoli)} articoli letti")
        except Exception as ex:
            fonti_fallite.append(fonte["nome"])
            print(f"::warning::{fonte['nome']} non raggiungibile: {ex}")

    # immagini mancanti (es. Piazza Martiri News): solo per gli articoli nuovi
    senza_img = [a for a in tutti.values() if not a["immagine_url"]]
    if senza_img:
        gia = db.url_esistenti([a["url"] for a in senza_img])
        da_cercare = [a for a in senza_img if a["url"] not in gia][:MAX_IMMAGINI]
        trovate = 0
        for a in da_cercare:
            time.sleep(0.5)
            a["immagine_url"] = immagine_da_pagina(a["url"])
            trovate += bool(a["immagine_url"])
        if da_cercare:
            print(f"  Immagini cercate nelle pagine: {len(da_cercare)} · trovate: {trovate}")

    nuovi = db.inserisci(list(tutti.values()))
    print(f"Articoli letti: {len(tutti)} · nuovi salvati: {nuovi}")

    # allarme per le fonti mute
    adesso = datetime.now(timezone.utc)
    controllate = set()
    for fonte in FONTI:
        if fonte["nome"] in controllate:
            continue
        controllate.add(fonte["nome"])
        ultimo = db.ultimo_raccolto(fonte["nome"])
        limite = timedelta(hours=fonte.get("allarme_ore", 24))
        if ultimo is None:
            print(f"::notice::{fonte['nome']}: ancora nessun articolo nel database")
        elif adesso - ultimo > limite:
            ore = int((adesso - ultimo).total_seconds() // 3600)
            print(f"::warning::{fonte['nome']}: nessun articolo nuovo da {ore} ore")

    # il workflow risulta fallito solo se non ha funzionato nessuna fonte
    if len(set(fonti_fallite)) == len({f['nome'] for f in FONTI}):
        print("::error::Nessuna fonte raggiungibile")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
