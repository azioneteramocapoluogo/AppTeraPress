"""Esplorazione temporanea (da cancellare): come si scaricano gli allegati degli atti dell'albo."""

import requests

BASE = "https://albo.tinnvision.cloud"
PAGINA = f"{BASE}/?ente=00174750679"
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"

r = S.get(PAGINA, timeout=30)
print("pagina", r.status_code, "cookie:", list(S.cookies.keys()))

XHR = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*; q=0.01", "Referer": PAGINA}
trovato = None
for numero in ["2026-4100", "2026-3900", "2026-3500"]:
    for intest in (XHR,):
        for url in [f"{BASE}/api/pubblicazioni/{numero}?ente=00174750679"]:
            d = S.get(url, headers=intest, timeout=30)
            print(f"\n### {url} xhr={bool(intest)} → {d.status_code} {d.headers.get('content-type')} {len(d.content)}")
            print(d.text[:1500])
            if d.ok and "json" in (d.headers.get("content-type") or ""):
                trovato = d.json()
                p = trovato.get("pubblicazioneAlbo", {})
                for a in ((trovato.get("allegati") or {}).get("items") or [])[:1]:
                    u = f"{BASE}/allegati/{p.get('ANNO')}_{p.get('PROGRESSIVO')}_{a.get('PROGRESSIVO')}_{a.get('tipoAllegato')}?ente=00174750679"
                    g = requests.get(u, timeout=60, stream=True)
                    print("   allegato scaduto?", u, g.status_code, g.headers.get("content-type"), g.headers.get("content-length"))

