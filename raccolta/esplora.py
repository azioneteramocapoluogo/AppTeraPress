"""Esplorazione temporanea (da cancellare): dettaglio degli atti dell'albo e convocazioni."""

import re

import requests
from bs4 import BeautifulSoup

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (compatible; TeraPressBot/0.1; rassegna stampa personale)"
BASE = "https://albo.tinnvision.cloud"

import json
for p in ["/api/pubblicazioni/2026-4415?ente=00174750679", "/api/pubblicazioni/2026-4414?ente=00174750679",
          "/api/pubblicazioni?ente=00174750679"]:
    d = S.get(BASE + p, timeout=30)
    print(f"\n### {p} → {d.status_code} {d.headers.get('content-type')} {len(d.content)}")
    print(d.text[:2500])

r = S.get(f"{BASE}/?ente=00174750679", timeout=30)
soup = BeautifulSoup(r.text, "html.parser")
righe = soup.find_all("table")[0].find_all("tr")[1:]
date, tipi = {}, {}
print("\n### ATTI SU SEDUTE E CONVOCAZIONI")
for tr in righe:
    c = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
    if len(c) < 9:
        continue
    inizio = c[8].split(" - ")[0]
    date[inizio] = date.get(inizio, 0) + 1
    tipo = re.sub(r"\s+NR\..*", "", c[3])
    tipi[tipo] = tipi.get(tipo, 0) + 1
    if re.search(r"convoca|consiglio comunale|commission|seduta", c[4], re.I):
        print("  ", c[1], "|", c[3][:60], "|", c[8], "|", c[4][:300])
print("atti per giorno:", date)
print("tipologie:", tipi)
importi = [c for c in (tr.find_all("td") for tr in righe)]
print("\n### OGGETTI CON CIFRE (campione di 40)")
n = 0
for tr in righe:
    c = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
    if len(c) >= 9 and re.search(r"\d{1,3}(\.\d{3})+,\d{2}|\beuro\b|€", c[4], re.I):
        print("  ", c[4][-220:])
        n += 1
        if n >= 40:
            break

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
