"""TeraPress 2.0 · Tappa 4 · Rassegna stampa delle 5:30.

1. Prende gli articoli politici di IERI (ora italiana), raggruppati per storia.
2. gpt-oss scrive la rassegna: titolo, apertura, sezioni, brevi (~5 minuti).
3. qwen la controlla; se trova errori, gpt-oss corregge solo quei punti e qwen ricontrolla.
4. La salva nella tabella "rassegne" (archivio) e alle 5:30 manda la notifica.

Si può rilanciare a mano da GitHub (Actions → Rassegna delle 5:30 → Run workflow):
- "data": rifà la rassegna di un giorno preciso (AAAA-MM-GG);
- "forza": la riscrive anche se esiste già e rimanda la notifica.
"""

import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as ora_del_giorno
from zoneinfo import ZoneInfo

import supabase_db as db
from groq_ai import chiedi_con_riserva, chiedi_json
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from notifiche import invia_tema
from prompt_rassegna import SISTEMA_CORREZIONE, SISTEMA_RASSEGNA
from storie import verifica

ROMA = ZoneInfo("Europe/Rome")
CARATTERI_FONTI = 9000       # testo degli articoli mandato all'AI (per stare nel limite di token di Groq)
MAX_ARTICOLI_VICENDA = 4     # per vicenda bastano 4 articoli (testate diverse)
ORA_NOTIFICA = (5, 30)
PAROLE_AL_MINUTO = 170       # media tra lettura (~200) e ascolto (~150)

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def data_estesa(g: date) -> str:
    return f"{GIORNI[g.weekday()]} {g.day} {MESI[g.month - 1]}"


def forza() -> bool:
    return os.environ.get("FORZA", "").strip().lower() in ("true", "1", "si", "sì")


def giorno_da_raccontare() -> date:
    scelto = os.environ.get("DATA_RASSEGNA", "").strip()
    if scelto:
        return date.fromisoformat(scelto)
    return datetime.now(ROMA).date() - timedelta(days=1)


# ---------- 1. articoli di ieri ----------

def articoli_del_giorno(g: date) -> list[dict]:
    inizio = datetime.combine(g, ora_del_giorno.min, ROMA).astimezone(timezone.utc)
    fine = inizio + timedelta(days=1)
    campi = "id,fonte,titolo,testo,url,storia_id,pubblicato_il,raccolto_il"
    con_data = db.leggi("articoli", {
        "select": campi,
        "stato": "eq.politica_teramo",
        "and": f"(pubblicato_il.gte.{inizio.isoformat()},pubblicato_il.lt.{fine.isoformat()})",
        "order": "pubblicato_il.asc",
        "limit": "300",
    })
    # articoli senza data di pubblicazione: vale il momento in cui li abbiamo raccolti
    senza_data = db.leggi("articoli", {
        "select": campi,
        "stato": "eq.politica_teramo",
        "pubblicato_il": "is.null",
        "and": f"(raccolto_il.gte.{inizio.isoformat()},raccolto_il.lt.{fine.isoformat()})",
        "limit": "300",
    })
    return con_data + senza_data


def vicende_da(articoli: list[dict]) -> list[dict]:
    """Raggruppa gli articoli per storia, dalla più rilevante."""
    gruppi: dict[str, list[dict]] = {}
    for a in articoli:
        chiave = f"S{a['storia_id']}" if a.get("storia_id") else f"A{a['id']}"
        gruppi.setdefault(chiave, []).append(a)

    ids_storie = [int(k[1:]) for k in gruppi if k.startswith("S")]
    rilevanza = {}
    if ids_storie:
        for s in db.leggi("storie", {"select": "id,rilevanza,etichetta",
                                     "id": f"in.({','.join(map(str, ids_storie))})"}):
            rilevanza[f"S{s['id']}"] = (s["rilevanza"], s.get("etichetta"))

    vicende = []
    for chiave, lista in gruppi.items():
        # una testata per volta: prima un articolo per ogni testata, poi gli altri
        visti, scelti = set(), []
        for a in lista:
            if a["fonte"] not in visti:
                visti.add(a["fonte"])
                scelti.append(a)
        scelti += [a for a in lista if a not in scelti]
        ril, etichetta = rilevanza.get(chiave, (4, None))
        vicende.append({"id": chiave, "rilevanza": ril, "etichetta": etichetta,
                        "articoli": lista, "per_ai": scelti[:MAX_ARTICOLI_VICENDA]})
    vicende.sort(key=lambda v: (-v["rilevanza"], -len(v["articoli"])))
    return vicende


def richiesta_ai(g: date, vicende: list[dict]) -> tuple[str, list[dict]]:
    n = sum(len(v["per_ai"]) for v in vicende) or 1
    caratteri = max(150, min(600, CARATTERI_FONTI // n))
    fonti = []
    blocchi = []
    for v in vicende:
        articoli = [{"fonte": a["fonte"], "titolo": a["titolo"],
                     "testo": (a.get("testo") or "")[:caratteri]} for a in v["per_ai"]]
        fonti += articoli
        blocchi.append({"id": v["id"], "rilevanza": v["rilevanza"], "articoli": articoli})
    testo = json.dumps({"giorno": f"{data_estesa(g)} {g.year}", "vicende": blocchi}, ensure_ascii=False)
    return testo, fonti


# ---------- 2-3. scrittura, verifica, correzione ----------

def da_controllare(r: dict) -> dict:
    return {
        "titolo": r.get("titolo"),
        "apertura": r.get("apertura"),
        "sezioni": [{"titolo": s.get("titolo"), "testo": s.get("testo")} for s in r.get("sezioni") or []],
        "brevi": [b.get("testo") for b in r.get("brevi") or []],
    }


def scrivi_rassegna(g: date, vicende: list[dict]) -> tuple[dict, bool]:
    richiesta, fonti = richiesta_ai(g, vicende)
    bozza, modello = chiedi_con_riserva(SISTEMA_RASSEGNA, richiesta,
                                        principale=MODELLO_PRINCIPALE, riserva=MODELLO_CONTROLLO,
                                        max_tokens=3000)
    print(f"  bozza scritta con {modello}: {bozza.get('titolo')}")

    ok, problemi = verifica(fonti, da_controllare(bozza))
    if ok:
        print("  ✔ verifica superata")
        return bozza, False

    print(f"  ⚠ la verifica segnala: {problemi}")
    if problemi == ["verifica non eseguita"]:
        return bozza, True
    try:
        corretta = chiedi_json(MODELLO_PRINCIPALE, SISTEMA_CORREZIONE, json.dumps({
            "articoli_fonte": fonti, "rassegna": bozza, "problemi": problemi,
        }, ensure_ascii=False), max_tokens=3000)
    except Exception as ex:
        print(f"  correzione non riuscita ({ex}): pubblico la bozza come da verificare")
        return bozza, True
    if not corretta.get("sezioni") and bozza.get("sezioni"):
        corretta = {**bozza, **{k: v for k, v in corretta.items() if v}}

    ok, problemi = verifica(fonti, da_controllare(corretta))
    if ok:
        print("  ✔ verifica superata dopo la correzione")
        return corretta, False
    print(f"  ⚠ restano problemi, pubblico come da verificare: {problemi}")
    return corretta, True


def collega(r: dict, vicende: list[dict]) -> tuple[list, list]:
    """Aggiunge a ogni sezione e breve le testate e i link degli articoli della sua vicenda."""
    per_id = {v["id"]: v for v in vicende}

    def fonti_e_link(id_vicenda) -> tuple[list, list]:
        v = per_id.get(str(id_vicenda or "").strip())
        if not v:
            return [], []
        return (sorted({a["fonte"] for a in v["articoli"]}),
                [{"fonte": a["fonte"], "url": a["url"], "titolo": a["titolo"]} for a in v["articoli"]])

    sezioni, brevi, usate = [], [], set()
    for s in r.get("sezioni") or []:
        if not isinstance(s, dict) or not s.get("testo"):
            continue
        f, l = fonti_e_link(s.get("storia"))
        usate.add(str(s.get("storia")))
        sezioni.append({"titolo": (s.get("titolo") or "").strip(),
                        "etichetta": (s.get("etichetta") or "").strip() or None,
                        "testo": s["testo"].strip(), "fonti": f, "link": l})
    for b in r.get("brevi") or []:
        if not isinstance(b, dict) or not b.get("testo"):
            continue
        f, l = fonti_e_link(b.get("storia"))
        usate.add(str(b.get("storia")))
        brevi.append({"testo": b["testo"].strip(), "fonti": f, "link": l})

    mancanti = [v["id"] for v in vicende if v["id"] not in usate]
    if mancanti:
        print(f"  (vicende non citate dall'AI: {', '.join(mancanti)})")
    return sezioni, brevi


def testo_intero(g: date, titolo: str, apertura: str, sezioni: list, brevi: list) -> str:
    parti = [f"Rassegna stampa politica di Teramo, {data_estesa(g)}.", titolo + ".", apertura]
    for s in sezioni:
        parti.append(f"{s['titolo']}.\n{s['testo']}")
    if brevi:
        parti.append("In breve.\n" + "\n".join(b["testo"] for b in brevi))
    return "\n\n".join(p.strip() for p in parti if p and p.strip())


# ---------- 4. salvataggio e notifica ----------

def attendi_le_cinque_e_mezza() -> None:
    adesso = datetime.now(ROMA)
    obiettivo = adesso.replace(hour=ORA_NOTIFICA[0], minute=ORA_NOTIFICA[1], second=0, microsecond=0)
    attesa = (obiettivo - adesso).total_seconds()
    if 0 < attesa <= 45 * 60:
        print(f"  attendo le {ORA_NOTIFICA[0]}:{ORA_NOTIFICA[1]:02d} per la notifica ({attesa / 60:.0f} min)")
        time.sleep(attesa)


def main() -> int:
    g = giorno_da_raccontare()
    print(f"Rassegna di {data_estesa(g)} {g.year}")

    esistente = db.leggi("rassegne", {"select": "id,titolo,minuti,notificata", "data": f"eq.{g.isoformat()}"})
    if esistente and esistente[0]["notificata"] and not forza():
        print("  già pubblicata e notificata: niente da fare")
        return 0

    if esistente and not forza():
        riga = esistente[0]
        print("  già scritta ma non ancora notificata")
    else:
        articoli = articoli_del_giorno(g)
        vicende = vicende_da(articoli)
        print(f"  {len(articoli)} articoli politici in {len(vicende)} vicende")

        if not vicende:
            titolo = "Nessuna notizia politica"
            apertura = "Ieri le testate locali non hanno pubblicato notizie sulla politica della città."
            sezioni, brevi, da_verificare = [], [], False
        else:
            r, da_verificare = scrivi_rassegna(g, vicende)
            titolo = (r.get("titolo") or f"Rassegna di {data_estesa(g)}").strip()
            apertura = (r.get("apertura") or "").strip()
            sezioni, brevi = collega(r, vicende)

        testo = testo_intero(g, titolo, apertura, sezioni, brevi)
        minuti = max(1, round(len(testo.split()) / PAROLE_AL_MINUTO))
        dati = {
            "data": g.isoformat(), "titolo": titolo[:300], "apertura": apertura,
            "sezioni": sezioni, "brevi": brevi, "testo": testo, "minuti": minuti,
            "n_articoli": len(articoli), "da_verificare": da_verificare, "notificata": False,
        }
        if esistente:
            db.aggiorna("rassegne", {"id": f"eq.{esistente[0]['id']}"}, dati)
            riga = {**esistente[0], **dati}
        else:
            riga = db.crea("rassegne", dati)[0]
        print(f"  💾 salvata: «{titolo}» · {len(sezioni)} sezioni, {len(brevi)} brevi, "
              f"{len(testo.split())} parole, {minuti} min" + ("  (da verificare)" if da_verificare else ""))

    attendi_le_cinque_e_mezza()
    inviata = invia_tema(
        "rassegna",
        f"Rassegna di {data_estesa(g)}",
        f"{riga['titolo']} · {riga['minuti']} min",
        {"tipo": "rassegna", "data": g.isoformat()},
        canale="rassegna",
    )
    if inviata:
        db.aggiorna("rassegne", {"data": f"eq.{g.isoformat()}"}, {"notificata": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
