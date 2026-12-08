"""Esplorazione temporanea (da cancellare): com'è fatto l'albo pretorio e da dove prendere le sedute."""

import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"


def prendi(url, n=1500, **kw):
    try:
        r = S.get(url, timeout=30, **kw)
        print(f"\n### GET {url} → {r.status_code} {r.headers.get('content-type')} {len(r.content)} byte")
        return r
    except Exception as ex:
        print(f"\n### GET {url} → ERRORE {ex}")
        return None


def mostra(testo, n=1500):
    print(testo[:n].replace("\r", ""))


# ---------- ALBO ----------
BASE = "https://albo.tinnvision.cloud/?ente=00174750679"
r = prendi(BASE)
if r is not None and r.ok:
    soup = BeautifulSoup(r.text, "html.parser")
    print("titolo:", soup.title.get_text(strip=True) if soup.title else None)
    tabelle = soup.find_all("table")
    print("tabelle:", len(tabelle))
    for t in tabelle[:2]:
        righe = t.find_all("tr")
        print("righe:", len(righe))
        for tr in righe[:4]:
            celle = [c.get_text(" ", strip=True)[:160] for c in tr.find_all(["th", "td"])]
            print("  CELLE:", celle)
            for a in tr.find_all("a", href=True)[:3]:
                print("    LINK:", a["href"][:200], "| attr:", {k: v for k, v in a.attrs.items() if k != "href"})
            print("    TR attr:", dict(list(tr.attrs.items())[:6]))
    print("\nlink interessanti:")
    visti = set()
    for a in soup.find_all("a", href=True):
        h = a["href"]
        if any(k in h.lower() for k in ("export", "archivio", "dettaglio", "atto", "allegat", "download", "page", "pagina")) and h not in visti:
            visti.add(h)
            print("  ", h[:220], "|", a.get_text(" ", strip=True)[:60])
    print("\nscript:")
    for s in soup.find_all("script"):
        if s.get("src"):
            print("  src:", s["src"])
        elif s.string and len(s.string) > 30:
            for m in re.findall(r"(?:url|fetch|ajax|get|post)\s*[:(]\s*['\"]([^'\"]{3,200})", s.string, re.I)[:20]:
                print("  chiamata:", m)
    print("\nform:")
    for f in soup.find_all("form")[:5]:
        print("  ", f.get("action"), f.get("method"), [i.get("name") for i in f.find_all(["input", "select"])][:20])
    # esportazioni trovate nella pagina
    for h in list(visti):
        if "export" in h.lower():
            e = prendi(urljoin(BASE, h))
            if e is not None:
                try:
                    testo = e.content.decode("utf-8")
                except UnicodeDecodeError:
                    testo = e.content.decode("latin-1")
                mostra(testo, 2500)
    # dettaglio del primo atto
    primo = soup.select_one("table tr td a[href]")
    if primo:
        d = prendi(urljoin(BASE, primo["href"]))
        if d is not None:
            ds = BeautifulSoup(d.text, "html.parser")
            mostra(ds.get_text("\n", strip=True), 2500)
            for a in ds.find_all("a", href=True)[:30]:
                print("  link dettaglio:", a["href"][:200], "|", a.get_text(" ", strip=True)[:60])

# ---------- CONSIGLICLOUD ----------
for url in ["https://teramo.consiglicloud.it/", "https://teramo.consiglicloud.it/councilors"]:
    r = prendi(url)
    if r is None:
        continue
    soup = BeautifulSoup(r.text, "html.parser")
    print("titolo:", soup.title.get_text(strip=True) if soup.title else None)
    mostra(soup.get_text("\n", strip=True), 1200)
    for a in soup.find_all("a", href=True)[:60]:
        print("  link:", a["href"][:160], "|", a.get_text(" ", strip=True)[:50])
    bundle = [urljoin(url, s["src"]) for s in soup.find_all("script", src=True)]
    print("bundle:", bundle)
    api = set()
    for b in bundle[:8]:
        try:
            js = S.get(b, timeout=30).text
        except Exception:
            continue
        api |= set(re.findall(r"['\"`](/?api/[A-Za-z0-9_/\-{}$.:]{2,80})", js))
        api |= set(re.findall(r"['\"`](https?://[a-z0-9.\-]+/api[A-Za-z0-9_/\-]{0,80})", js))
    print("percorsi api nei bundle:", sorted(api)[:120])
    break

for p in ["/api/meetings", "/api/sedute", "/api/v1/meetings", "/api/sessions", "/meetings", "/sedute", "/calendar", "/api/councilors"]:
    r = prendi("https://teramo.consiglicloud.it" + p)
    if r is not None:
        mostra(r.text, 600)

# ---------- SITO DEL COMUNE (Municipium) ----------
for url in ["https://www.comune.teramo.it/it/events", "https://www.comune.teramo.it/it/news?search=consiglio+comunale",
            "https://www.comune.teramo.it/it/page/consiglio-comunale"]:
    r = prendi(url)
    if r is not None and r.ok:
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            t = a.get_text(" ", strip=True)
            if re.search(r"consiglio|commission|seduta|convoca", t, re.I):
                print("  ", a["href"][:160], "|", t[:120])
