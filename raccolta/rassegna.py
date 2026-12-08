"""TeraPress 2.0 · Rassegna stampa delle 5:30 · testo unico.

1. Prende gli articoli politici di IERI (ora italiana), tutti insieme, SENZA dividerli per storia:
   le storie a volte spezzano in due la stessa vicenda, ed era da lì che venivano i temi ripetuti.
   Lo stesso pezzo uscito su più testate (di solito un comunicato) diventa una voce sola.
2. gpt-oss scrive UN TESTO UNICO: un titolo e dei paragrafi, ognuno con gli id degli articoli che racconta.
3. qwen controlla ogni paragrafo sui SUOI articoli. Se trova errori, gpt-oss corregge quel paragrafo
   e qwen ricontrolla; se l'errore resta, al posto del paragrafo vanno i titoli delle testate tra virgolette.
4. Salva nella tabella "rassegne": il testo va in "apertura" (così si legge anche con l'app già installata),
   gli articoli raccontati in "fonti". Alle 5:30 manda la notifica.

Si può rilanciare a mano da GitHub (Actions → Rassegna delle 5:30 → Run workflow):
- "data": rifà la rassegna di un giorno preciso (AAAA-MM-GG);
- "forza": la riscrive anche se esiste già e rimanda la notifica;
- "prova": la scrive nella tabella "rassegne_prova", senza toccare l'app e senza notifica.
"""

import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as ora_del_giorno
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import supabase_db as db
from contesto import CONSIGLIO_COMUNALE, PRESIDENTE_CONSIGLIO, SINDACO, _cognome, _nome_flessibile
from groq_ai import chiedi_con_riserva, chiedi_json
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from notifiche import invia_tema
from prompt_rassegna import SISTEMA_CORREZIONE, SISTEMA_RASSEGNA
from prompt_storie import SISTEMA_VERIFICA

ROMA = ZoneInfo("Europe/Rome")
CARATTERI_SCRITTURA = 8500   # testo degli articoli mandato a gpt-oss (limite di token al minuto di Groq)
CARATTERI_RIPROVA = 5000     # se la prima scrittura non riesce, si riprova con testi più corti
CARATTERI_CONTROLLO = 6000   # testo degli articoli mandato a qwen per controllare un paragrafo
MAX_VOCI = 35                # oltre, le voci minori restano fuori (giornate eccezionali)
SOMIGLIANZA_DOPPIONI = 0.5   # parole in comune oltre cui due articoli sono lo stesso pezzo
MAX_CORREZIONI = 2           # tentativi di correzione di un paragrafo prima di usare i titoli
ORA_NOTIFICA = (5, 30)
PAROLE_AL_MINUTO = 170       # media tra lettura (~200) e ascolto (~150)

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def data_estesa(g: date) -> str:
    return f"{GIORNI[g.weekday()]} {g.day} {MESI[g.month - 1]}"


def _vero(nome: str) -> bool:
    return os.environ.get(nome, "").strip().lower() in ("true", "1", "si", "sì")


def forza() -> bool:
    return _vero("FORZA")


def prova() -> bool:
    return _vero("PROVA")


def giorno_da_raccontare() -> date:
    scelto = os.environ.get("DATA_RASSEGNA", "").strip()
    if scelto:
        return date.fromisoformat(scelto)
    return datetime.now(ROMA).date() - timedelta(days=1)


def elenco(nomi: list[str]) -> str:
    """["A", "B", "C"] → "A, B e C"."""
    nomi = list(nomi)
    if len(nomi) <= 1:
        return "".join(nomi)
    return ", ".join(nomi[:-1]) + " e " + nomi[-1]


# ---------- 1. articoli di ieri ----------

def articoli_del_giorno(g: date) -> list[dict]:
    inizio = datetime.combine(g, ora_del_giorno.min, ROMA).astimezone(timezone.utc)
    fine = inizio + timedelta(days=1)
    campi = "id,fonte,titolo,testo,url,pubblicato_il,raccolto_il"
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


def _parole(a: dict) -> set[str]:
    testo = f"{a['titolo']} {(a.get('testo') or '')[:600]}".lower()
    return set(re.findall(r"[a-zà-ÿ0-9]{4,}", testo))


RE_ETICHETTE = re.compile(r"^\s*(VIDEO|FOTO|AUDIO|INTERVISTA)\s*[|/:]\s*", re.I)


def _titolo_leggibile(articoli: list[dict]) -> str:
    """Preferisce un titolo non scritto tutto in maiuscolo e toglie "VIDEO |" e simili."""
    normali = [a["titolo"] for a in articoli if not a["titolo"].isupper()]
    t = RE_ETICHETTE.sub("", normali[0] if normali else articoli[0]["titolo"]).strip()
    if t.isupper():
        t = t[:1] + t[1:].lower()
    return t


def voci_da(articoli: list[dict]) -> list[dict]:
    """Unisce lo stesso pezzo uscito su più testate (stesso comunicato) in una voce sola."""
    parole = [_parole(a) for a in articoli]
    capo = list(range(len(articoli)))

    def radice(i: int) -> int:
        while capo[i] != i:
            capo[i] = capo[capo[i]]
            i = capo[i]
        return i

    for i in range(len(articoli)):
        for j in range(i + 1, len(articoli)):
            unione = parole[i] | parole[j]
            if unione and len(parole[i] & parole[j]) / len(unione) >= SOMIGLIANZA_DOPPIONI:
                capo[radice(j)] = radice(i)

    gruppi: dict[int, list[dict]] = {}
    for i, a in enumerate(articoli):
        gruppi.setdefault(radice(i), []).append(a)

    voci = []
    for membri in gruppi.values():
        principale = max(membri, key=lambda a: len(a.get("testo") or ""))
        voci.append({
            "id": principale["id"],
            "testate": sorted({a["fonte"] for a in membri}),
            "testo_di": principale["fonte"],
            "titolo": _titolo_leggibile(membri),
            "testo": principale.get("testo") or "",
            "articoli": membri,
            "quando": min((a.get("pubblicato_il") or a.get("raccolto_il") or "") for a in membri),
        })
    voci.sort(key=lambda v: v["quando"])
    if len(voci) > MAX_VOCI:
        # giornata eccezionale: restano fuori i pezzi ripresi da meno testate
        tenute = sorted(voci, key=lambda v: -len(v["testate"]))[:MAX_VOCI]
        voci = [v for v in voci if v in tenute]
    return voci


def per_ai(voci: list[dict], caratteri_totali: int, minimo: int, massimo: int) -> list[dict]:
    caratteri = max(minimo, min(massimo, caratteri_totali // max(1, len(voci))))
    return [{"id": v["id"], "testate": v["testate"], "titolo": v["titolo"],
             "testo_di": v["testo_di"], "testo": v["testo"][:caratteri]} for v in voci]


# ---------- 2. scrittura ----------

def scrivi_bozza(g: date, voci: list[dict], caratteri: int) -> tuple[str, list[dict]]:
    richiesta = json.dumps({
        "giorno": f"{data_estesa(g)} {g.year}",
        "articoli": per_ai(voci, caratteri, 250, 1500),
    }, ensure_ascii=False)
    bozza, modello = chiedi_con_riserva(SISTEMA_RASSEGNA, richiesta,
                                        principale=MODELLO_PRINCIPALE, riserva=MODELLO_CONTROLLO,
                                        max_tokens=3000)
    print(f"  bozza scritta con {modello}")

    ids = {v["id"] for v in voci}
    paragrafi = []
    for p in bozza.get("paragrafi") or []:
        if not isinstance(p, dict) or not str(p.get("testo") or "").strip():
            continue
        citati = []
        for x in p.get("articoli") or []:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i in ids and i not in citati:
                citati.append(i)
        paragrafi.append({"testo": correggi_nomi(str(p["testo"]).strip()), "articoli": citati})
    if not paragrafi:
        raise ValueError("la bozza non contiene paragrafi")
    return correggi_nomi(str(bozza.get("titolo") or "").strip()), paragrafi


# ---------- 3. controllo e correzione ----------

def controlla(fonti: list[dict], testo: dict) -> tuple[bool | None, list]:
    """qwen controlla il testo sugli articoli. ok = None se il controllo non si è potuto fare."""
    richiesta = json.dumps({"articoli_fonte": fonti, "testo_da_controllare": testo}, ensure_ascii=False)
    for modello in (MODELLO_CONTROLLO, MODELLO_PRINCIPALE):
        try:
            r = chiedi_json(modello, SISTEMA_VERIFICA, richiesta, max_tokens=1000)
        except Exception as ex:
            # risposta tagliata mentre stava segnalando un problema: vale come bocciatura
            if re.search(r'"ok"\s*:\s*false', str(ex)):
                return False, [f"controllo interrotto mentre segnalava un problema: {str(ex)[:200]}"]
            print(f"    controllo con {modello} non disponibile ({str(ex)[:120]})")
            continue
        ok = r.get("ok")
        ok = ok is True or str(ok).lower() == "true"
        return ok, [str(x) for x in (r.get("problemi") or [])]
    return None, ["controllo non eseguito"]


def paragrafo_di_riserva(voci_par: list[dict]) -> str:
    pezzi = [f"«{v['titolo'].rstrip('.')}», {'scrivono' if len(v['testate']) > 1 else 'scrive'} "
             f"{elenco(v['testate'])}." for v in voci_par]
    return "Dai titoli delle testate: " + " ".join(pezzi)


def controlla_paragrafo(i: int, par: dict, titolo: str | None, voci: list[dict],
                        non_citati: list[dict]) -> dict:
    """Restituisce il paragrafo definitivo con l'esito del controllo.
    Il controllo vede gli articoli del paragrafo più quelli che l'AI non ha citato da nessuna parte:
    a volte li usa dimenticando di indicarne l'id, e senza di loro il controllo boccerebbe frasi giuste."""
    per_id = {v["id"]: v for v in voci}
    voci_par = [per_id[x] for x in par["articoli"]] or voci   # senza id: controllo su tutti gli articoli
    voci_par = voci_par + [v for v in non_citati if v not in voci_par]
    fonti = per_ai(voci_par, CARATTERI_CONTROLLO, 300, 1500)
    testo = {"titolo": titolo, "testo": par["testo"]} if titolo is not None else {"testo": par["testo"]}

    ok, problemi = controlla(fonti, testo)
    if ok:
        print(f"  ✔ paragrafo {i + 1}")
        return {**par, "titolo": titolo, "esito": "ok", "problemi": []}
    if ok is None:
        print(f"  ? paragrafo {i + 1}: controllo non eseguito, resta da verificare")
        return {**par, "titolo": titolo, "esito": "non controllato", "problemi": problemi}

    print(f"  ⚠ paragrafo {i + 1}: {problemi}")
    tutti, attuale, da_correggere = list(problemi), testo, problemi
    for giro in range(MAX_CORREZIONI):
        try:
            corretto = chiedi_json(MODELLO_PRINCIPALE, SISTEMA_CORREZIONE, json.dumps({
                "articoli_fonte": fonti, "testo_da_correggere": attuale, "problemi": da_correggere,
            }, ensure_ascii=False), max_tokens=1500)
        except Exception as ex:
            print(f"    correzione non riuscita: {str(ex)[:150]}")
            break
        attuale = {"testo": correggi_nomi(str(corretto.get("testo") or "").strip()) or attuale["testo"]}
        if titolo is not None:
            attuale["titolo"] = correggi_nomi(str(corretto.get("titolo") or "").strip()) or titolo
        ok2, da_correggere = controlla(fonti, attuale)
        if ok2:
            print(f"  ✔ paragrafo {i + 1} corretto")
            return {**par, "testo": attuale["testo"], "titolo": attuale.get("titolo"),
                    "esito": "corretto", "problemi": tutti}
        if ok2 is None:
            print(f"  ? paragrafo {i + 1}: corretto ma non ricontrollato, resta da verificare")
            return {**par, "testo": attuale["testo"], "titolo": attuale.get("titolo"),
                    "esito": "non controllato", "problemi": tutti}
        tutti += da_correggere
        print(f"    dopo la correzione {giro + 1}: {da_correggere}")

    # meglio poco che sbagliato: al posto del paragrafo, i titoli delle testate
    print(f"  ✘ paragrafo {i + 1}: resta sbagliato, uso i titoli delle testate")
    return {**par, "testo": paragrafo_di_riserva([per_id[x] for x in par["articoli"]] or voci),
            "titolo": None, "esito": "sostituito", "problemi": tutti}


# ---------- nomi storpiati ----------

_PERSONE_NOTE = sorted(set(CONSIGLIO_COMUNALE + [SINDACO, PRESIDENTE_CONSIGLIO]))
_SCHEMI_NOMI = [
    (completo.split()[0],
     re.compile(r"\b([A-ZÀ-Ý][\wÀ-ÿ]+)(\s+)(" + _nome_flessibile(_cognome(completo)) + r")\b"))
    for completo in _PERSONE_NOTE
]


def correggi_nomi(testo: str) -> str:
    """Corregge i nomi propri storpiati dei consiglieri (es. "Gianguì D'Alberto" → "Gianguido D'Alberto").
    Solo nomi troncati o storpiati: "Marco Cozzi" o "Lucia Corona" restano come sono."""
    for nome, schema in _SCHEMI_NOMI:
        def sostituisci(m: re.Match) -> str:
            parola = m.group(1)
            a, b = parola.lower(), nome.lower()
            if parola == nome or len(a) > len(b):
                return m.group(0)
            if len(os.path.commonprefix([a, b])) < min(5, len(b) - 1):
                return m.group(0)
            if SequenceMatcher(None, a, b).ratio() < 0.6:
                return m.group(0)
            return nome + m.group(2) + m.group(3)
        testo = schema.sub(sostituisci, testo)
    return testo


# ---------- tutto insieme ----------

def scrivi_rassegna(g: date, voci: list[dict]) -> dict:
    per_id = {v["id"]: v for v in voci}
    try:
        try:
            titolo, bozza = scrivi_bozza(g, voci, CARATTERI_SCRITTURA)
        except Exception as ex:
            print(f"  prima scrittura non riuscita ({str(ex)[:150]}): riprovo con testi più corti")
            titolo, bozza = scrivi_bozza(g, voci, CARATTERI_RIPROVA)
    except Exception as ex:
        print(f"::warning::Rassegna non scritta dall'AI ({str(ex)[:200]}): pubblico i titoli delle testate")
        return {"titolo": f"Rassegna di {data_estesa(g)}",
                "paragrafi": [paragrafo_di_riserva(voci)],
                "fonti": fonti_di([v["id"] for v in voci], per_id),
                "da_verificare": True,
                "controlli": [{"esito": "non scritta", "problemi": [str(ex)[:300]]}]}

    citati = {x for p in bozza for x in p["articoli"]}
    fuori = [v for v in voci if v["id"] not in citati]
    if fuori:
        print(f"  (articoli non citati dall'AI: {', '.join(v['titolo'][:60] for v in fuori)})")

    definitivi = []
    for i, par in enumerate(bozza):
        definitivi.append(controlla_paragrafo(i, par, titolo if i == 0 else None, voci, fuori))

    titolo_finale = definitivi[0].get("titolo") or f"La politica di Teramo, {data_estesa(g)}"
    # le fonti nell'ordine del testo; in fondo gli articoli che l'AI non ha indicato
    ordine = [x for p in definitivi for x in p["articoli"]] + [v["id"] for v in fuori]
    return {
        "titolo": correggi_nomi(titolo_finale)[:300],
        "paragrafi": [correggi_nomi(p["testo"]) for p in definitivi],
        "fonti": fonti_di(ordine, per_id),
        "da_verificare": any(p["esito"] == "non controllato" for p in definitivi),
        "controlli": [{"paragrafo": i + 1, "esito": p["esito"], "problemi": p["problemi"]}
                      for i, p in enumerate(definitivi)],
    }


def fonti_di(ids: list[int], per_id: dict) -> list[dict]:
    """Gli articoli raccontati, nell'ordine del testo, senza doppioni."""
    fonti, visti = [], set()
    for i in ids:
        for a in per_id[i]["articoli"]:
            if a["url"] not in visti:
                visti.add(a["url"])
                fonti.append({"fonte": a["fonte"], "url": a["url"], "titolo": a["titolo"]})
    return fonti


def testo_intero(g: date, titolo: str, corpo: str) -> str:
    return f"Rassegna stampa politica di Teramo, {data_estesa(g)}.\n\n{titolo}.\n\n{corpo}"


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
    in_prova = prova()
    print(f"Rassegna di {data_estesa(g)} {g.year}" + ("  · MODALITÀ PROVA" if in_prova else ""))

    esistente = [] if in_prova else db.leggi(
        "rassegne", {"select": "id,titolo,minuti,notificata", "data": f"eq.{g.isoformat()}"})
    if esistente and esistente[0]["notificata"] and not forza():
        print("  già pubblicata e notificata: niente da fare")
        return 0

    if esistente and not forza():
        riga = esistente[0]
        print("  già scritta ma non ancora notificata")
    else:
        articoli = articoli_del_giorno(g)
        voci = voci_da(articoli)
        print(f"  {len(articoli)} articoli politici, {len(voci)} pezzi diversi")

        if not voci:
            r = {"titolo": "Nessuna notizia politica",
                 "paragrafi": ["Le testate locali non hanno pubblicato notizie sulla politica della città."],
                 "fonti": [], "da_verificare": False, "controlli": []}
        else:
            r = scrivi_rassegna(g, voci)

        corpo = "\n\n".join(r["paragrafi"])
        testo = testo_intero(g, r["titolo"], corpo)
        minuti = max(1, round(len(testo.split()) / PAROLE_AL_MINUTO))
        dati = {
            "data": g.isoformat(), "titolo": r["titolo"],
            "apertura": corpo,            # il testo unico (l'app già installata lo mostra sotto il titolo)
            "sezioni": [], "brevi": [],   # la rassegna non è più divisa per temi
            "fonti": r["fonti"], "testo": testo, "minuti": minuti,
            "n_articoli": len(articoli), "da_verificare": r["da_verificare"], "notificata": False,
        }
        print(f"\n«{r['titolo']}»\n\n{corpo}\n")
        print(f"  {len(testo.split())} parole, {minuti} min, {len(r['fonti'])} articoli citati"
              + ("  (da verificare)" if r["da_verificare"] else ""))

        if in_prova:
            db.crea("rassegne_prova", {"data": g.isoformat(),
                                       "contenuto": {**dati, "controlli": r["controlli"]}})
            print("  💾 salvata in rassegne_prova: nessuna notifica")
            return 0

        if esistente:
            db.aggiorna("rassegne", {"id": f"eq.{esistente[0]['id']}"}, dati)
            riga = {**esistente[0], **dati}
        else:
            riga = db.crea("rassegne", dati)[0]
        print("  💾 salvata")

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
