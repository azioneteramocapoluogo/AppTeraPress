"""Esplorazione temporanea (da cancellare): dettaglio degli atti dell'albo e convocazioni."""

import re
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"
BASE = "https://albo.tinnvision.cloud"

r = S.get(f"{BASE}/?ente=00174750679", timeout=30)
soup = BeautifulSoup(r.text, "html.parser")
righe = soup.find_all("table")[0].find_all("tr")
print("### RIGA HTML COMPLETA (2a riga)")
print(str(righe[1])[:3000])
print("\n### SCRIPT IN LINEA")
for s in soup.find_all("script"):
    if not s.get("src") and s.string and len(s.string.strip()) > 20:
        print("----- script di", len(s.string), "caratteri")
        print(s.string[:4000])
print("\n### MODALE")
m = soup.find(id="modalDettaglio")
print(str(m)[:3000] if m else "nessuna modale")

# possibili endpoint del dettaglio
for p in ["/dettaglio?id=2026-4415&ente=00174750679", "/dettaglio?ente=00174750679&id=2026-4415",
          "/pubblicazione?id=2026-4415&ente=00174750679", "/getDettaglio?id=2026-4415&ente=00174750679",
          "/allegati?id=2026-4415&ente=00174750679"]:
    try:
        d = S.get(BASE + p, timeout=20)
        print(f"\n### {p} → {d.status_code} {d.headers.get('content-type')} {len(d.content)}")
        print(d.text[:600])
    except Exception as ex:
        print(p, ex)

print("\n### XML: tipologie e convocazioni")
x = S.get(f"{BASE}/export/xml?wich=&ente=00174750679", timeout=30)
radice = ET.fromstring(x.content)
ns = {"a": "http://it.tinn.albo/albo-schema"}
tipi = {}
for p in radice.findall("a:pubblicazione", ns):
    t = (p.findtext("a:tipologia", "", ns) or "").strip()
    tipi[t] = tipi.get(t, 0) + 1
    ogg = (p.findtext("a:oggetto", "", ns) or "").strip()
    if re.search(r"convoca|consiglio comunale|commission|seduta", ogg, re.I):
        print("  ", p.findtext("a:progressivo", "", ns), "|", t, "|", p.findtext("a:periodo-pubblicazione", "", ns), "|", ogg[:260])
print("tipologie:", tipi)
date = {}
for p in radice.findall("a:pubblicazione", ns):
    inizio = (p.findtext("a:periodo-pubblicazione", "", ns) or "").split(" - ")[0]
    date[inizio] = date.get(inizio, 0) + 1
print("atti per giorno di inizio pubblicazione:", date)

print("\n### NOTIZIE DEL COMUNE SULLE SEDUTE")
for u in ["https://www.comune.teramo.it/it/news/lunedi-30-novembre-seduta-del-consiglio-comunale",
          "https://www.comune.teramo.it/it/news/lunedi-23-novembre-consiglio-comunale-straordinario-sulla-situazione-dell-asp-1"]:
    p = S.get(u, timeout=30)
    t = BeautifulSoup(p.text, "html.parser")
    corpo = t.find("article") or t.find("main") or t
    testo = corpo.get_text("\n", strip=True)
    i = testo.find("Presidente")
    print("-----", u, p.status_code)
    print(testo[max(0, i - 300): i + 2500])
