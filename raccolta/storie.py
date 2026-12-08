"""TeraPress 2.0 · Tappa 2b · Storie.

1. RAGGRUPPA (gpt-oss): ogni articolo politico nuovo va in una storia aperta
   (stesso fatto o sviluppo) oppure apre una storia nuova.
2. SCRIVE (gpt-oss): titolo, etichetta, sintesi, rilevanza e, se ci sono
   sviluppi, un nuovo fotogramma (una nuova schermata nel cerchio).
3. VERIFICA (qwen): controlla nomi, cifre, date e attribuzioni.
   Se il controllo fallisce, esce solo il titolo originale con i link.
4. PULIZIA: i fotogrammi più vecchi di 24 ore vengono cancellati.
"""

import json
import re
import sys
from datetime import datetime, timedelta, timezone

import avvisi
import supabase_db as db
from groq_ai import ErroreGroq, chiedi_con_riserva, chiedi_json
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from prompt_storie import SISTEMA_RAGGRUPPA, SISTEMA_SINTESI, SISTEMA_VERIFICA

GRUPPO_RAGGRUPPA = 20       # articoli nuovi per chiamata: tanti insieme, così l'AI vede il quadro intero
CARATTERI_RAGGRUPPA = 150   # per raggruppare bastano titolo e attacco
GIORNI_STORIE_APERTE = 3    # una storia può ricevere sviluppi per 3 giorni
MAX_STORIE_PER_GIRO = 12    # storie (ri)scritte per giro; le altre al giro dopo
CARATTERI = 600
MAX_ARTICOLI_SINTESI = 10   # articoli mandati all'AI per scrivere una storia
DECISIONI = {"stesso_fatto", "sviluppo", "nuova"}


def adesso() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    return d.isoformat()


# ---------- 1. raggruppamento ----------

def raggruppa() -> int:
    nuovi = db.leggi("articoli", {
        "select": "id,fonte,titolo,testo",
        "stato": "eq.politica_teramo",
        "storia_id": "is.null",
        "order": "pubblicato_il.asc.nullslast",
        "limit": "36",
    })
    if not nuovi:
        return 0
    aperte = db.leggi("storie", {
        "select": "id,titolo,sintesi",
        "aggiornata_il": f"gte.{iso(adesso() - timedelta(days=GIORNI_STORIE_APERTE))}",
        "order": "aggiornata_il.desc",
        "limit": "25",
    })
    print(f"Articoli politici da raggruppare: {len(nuovi)} · storie aperte: {len(aperte)}")

    assegnati = 0
    for i in range(0, len(nuovi), GRUPPO_RAGGRUPPA):
        gruppo = nuovi[i:i + GRUPPO_RAGGRUPPA]
        richiesta = {
            "storie_aperte": [
                {"id": s["id"], "titolo": s["titolo"], "sintesi": (s.get("sintesi") or "")[:150]}
                for s in aperte
            ],
            "articoli_nuovi": [
                {"id": a["id"], "fonte": a["fonte"], "titolo": a["titolo"],
                 "attacco": (a.get("testo") or "")[:CARATTERI_RAGGRUPPA]}
                for a in gruppo
            ],
        }
        try:
            risposta, _ = chiedi_con_riserva(
                SISTEMA_RAGGRUPPA, json.dumps(richiesta, ensure_ascii=False),
                principale=MODELLO_PRINCIPALE, riserva=MODELLO_CONTROLLO, max_tokens=1800,
            )
        except Exception as ex:
            print(f"::warning::Raggruppamento non disponibile, riprovo al prossimo giro: {ex}")
            continue

        id_aperte = {s["id"] for s in aperte}
        chiavi_nuove: dict[str, int] = {}
        per_articolo = {}
        for r in risposta.get("assegnazioni", []):
            try:
                per_articolo[int(r.get("articolo"))] = r
            except (TypeError, ValueError):
                pass

        for a in gruppo:
            r = per_articolo.get(a["id"])
            if not r or r.get("decisione") not in DECISIONI:
                continue  # riprova al prossimo giro
            decisione = r["decisione"]
            storia_id = None
            if decisione in ("stesso_fatto", "sviluppo"):
                try:
                    storia_id = int(r.get("storia"))
                except (TypeError, ValueError):
                    storia_id = None
                if storia_id not in id_aperte:
                    decisione = "nuova"   # storia inesistente: la trattiamo come nuova
            if decisione == "nuova":
                chiave = str(r.get("chiave") or f"solo-{a['id']}")
                if chiave in chiavi_nuove:
                    storia_id, ruolo = chiavi_nuove[chiave], "sviluppo"
                else:
                    creata = db.crea("storie", {"titolo": a["titolo"][:300]})[0]
                    storia_id, ruolo = creata["id"], "apertura"
                    chiavi_nuove[chiave] = storia_id
                    aperte.append({"id": storia_id, "titolo": a["titolo"], "sintesi": ""})
                    id_aperte.add(storia_id)
            else:
                ruolo = decisione
            db.aggiorna("articoli", {"id": f"eq.{a['id']}"},
                        {"storia_id": storia_id, "ruolo_storia": ruolo})
            db.aggiorna("storie", {"id": f"eq.{storia_id}"},
                        {"da_aggiornare": True, "aggiornata_il": iso(adesso())})
            assegnati += 1
            print(f"  [{ruolo:12}] storia {storia_id}: {a['titolo'][:85]}")
    return assegnati


# ---------- 2-3. scrittura e verifica ----------

def verifica(fonti: list[dict], testo: dict) -> tuple[bool, list]:
    """Controllo con un modello DIVERSO da quello che ha scritto.
    Se qwen non risponde si usa gpt-oss come riserva; ma se qwen aveva già
    iniziato a segnalare un problema (risposta tagliata con "ok": false),
    il testo viene considerato bocciato."""
    richiesta = json.dumps({"articoli_fonte": fonti, "testo_da_controllare": testo}, ensure_ascii=False)
    try:
        r = chiedi_json(MODELLO_CONTROLLO, SISTEMA_VERIFICA, richiesta, max_tokens=2000)
    except Exception as ex:
        if re.search(r'"ok"\s*:\s*false', str(ex)):
            return False, [f"verifica interrotta mentre segnalava un problema: {str(ex)[:200]}"]
        print(f"    verifica con {MODELLO_CONTROLLO} non disponibile, uso {MODELLO_PRINCIPALE}")
        try:
            r = chiedi_json(MODELLO_PRINCIPALE, SISTEMA_VERIFICA, richiesta, max_tokens=2000)
        except Exception as ex2:
            print(f"    verifica non disponibile ({ex2}): segno da verificare")
            return False, ["verifica non eseguita"]
    ok = r.get("ok")
    ok = ok is True or str(ok).lower() == "true"
    return ok, r.get("problemi") or []


MAX_FOTOGRAMMI_PER_STORIA = 4


def _link(a: dict) -> dict:
    return {"fonte": a["fonte"], "url": a["url"], "titolo": a["titolo"]}


def prepara_fotogrammi(proposti: list, sviluppi: list, in_attesa: list) -> list[dict]:
    """Un fotogramma per passaggio nuovo. La foto è SEMPRE quella di un articolo
    raccontato dal fotogramma stesso: se nessuno dei suoi articoli ha la foto, niente foto."""
    per_id = {a["id"]: a for a in in_attesa}
    usati: set = set()
    pronti = []
    for f in proposti:
        if not isinstance(f, dict) or not f.get("titolo"):
            continue
        ids = []
        for x in f.get("articoli") or []:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i in per_id and i not in usati and i not in ids:
                ids.append(i)
        if not ids:
            continue
        usati.update(ids)
        pronti.append((ids, f["titolo"], f.get("testo"), False))

    # articoli nuovi che l'AI non ha messo in nessun fotogramma (o verifica fallita):
    # ognuno diventa un fotogramma col suo titolo originale, da verificare
    for a in sviluppi:
        if a["id"] not in usati:
            usati.add(a["id"])
            pronti.append(([a["id"]], a["titolo"], None, True))

    risultato = []
    for ids, titolo, testo_f, da_verificare in pronti:
        articoli_f = sorted((per_id[i] for i in ids), key=lambda a: a.get("pubblicato_il") or "")
        con_foto = [a for a in articoli_f if a.get("immagine_url")]
        risultato.append({
            "titolo": titolo[:300],
            "testo": testo_f,
            "immagine_url": con_foto[-1]["immagine_url"] if con_foto else None,
            "fonti": sorted({a["fonte"] for a in articoli_f}),
            "link": [_link(a) for a in articoli_f],
            "da_verificare": da_verificare,
            "_quando": articoli_f[-1].get("pubblicato_il") or "",
        })

    # le testate "stesso fatto" arrivate insieme finiscono nel fotogramma più recente (la foto la danno solo se il fotogramma non ne ha)
    restanti = [a for a in in_attesa if a["id"] not in usati]
    risultato.sort(key=lambda f: f["_quando"])
    if risultato and restanti:
        ultimo = risultato[-1]
        ultimo["fonti"] = sorted(set(ultimo["fonti"]) | {a["fonte"] for a in restanti})
        ultimo["link"] += [_link(a) for a in restanti]
        if not ultimo["immagine_url"]:
            foto = [a["immagine_url"] for a in restanti if a.get("immagine_url")]
            ultimo["immagine_url"] = foto[-1] if foto else None
    # "_quando" (data dell'articolo più recente) resta: serve per le notizie urgenti, si toglie prima di salvare
    return risultato[-MAX_FOTOGRAMMI_PER_STORIA:]


def scrivi_storia(storia: dict) -> list[dict]:
    """Scrive o aggiorna una storia. Restituisce le novità (fotogrammi nuovi) per le notifiche."""
    sid = storia["id"]
    novita: list[dict] = []
    articoli = db.leggi("articoli", {
        "select": "id,fonte,titolo,testo,url,immagine_url,pubblicato_il,ruolo_storia,in_fotogramma",
        "storia_id": f"eq.{sid}",
        "order": "pubblicato_il.asc.nullslast",
    })
    if not articoli:
        db.aggiorna("storie", {"id": f"eq.{sid}"}, {"da_aggiornare": False})
        return novita

    in_attesa = [a for a in articoli if not a["in_fotogramma"]]
    sviluppi = [a for a in in_attesa if a["ruolo_storia"] in ("apertura", "sviluppo")]
    # al massimo 10 articoli: prima gli sviluppi nuovi (i più recenti), poi il contesto
    ids_nuovi = {a["id"] for a in sviluppi}
    scelti = sviluppi[-MAX_ARTICOLI_SINTESI:]
    for a in reversed(articoli):
        if len(scelti) >= MAX_ARTICOLI_SINTESI:
            break
        if a not in scelti:
            scelti.append(a)
    da_mandare = sorted(scelti, key=lambda a: a.get("pubblicato_il") or "")
    caratteri = CARATTERI if len(da_mandare) <= 6 else 400
    fonti_ai = [
        {"id": a["id"], "fonte": a["fonte"], "titolo": a["titolo"],
         "testo": (a.get("testo") or "")[:caratteri], "nuovo": a["id"] in ids_nuovi}
        for a in da_mandare
    ]

    try:
        testo, modello = chiedi_con_riserva(
            SISTEMA_SINTESI, json.dumps({"articoli": fonti_ai}, ensure_ascii=False),
            principale=MODELLO_PRINCIPALE, riserva=MODELLO_CONTROLLO, max_tokens=2000,
        )
    except Exception as ex:
        print(f"::warning::Sintesi storia {sid} non disponibile, riprovo al prossimo giro: {ex}")
        return novita

    proposti = testo.get("fotogrammi") if sviluppi else None
    if not isinstance(proposti, list):
        proposti = []
    da_controllare = {k: testo.get(k) for k in ("titolo", "sintesi")}
    if proposti:
        da_controllare["fotogrammi"] = [{"titolo": f.get("titolo"), "testo": f.get("testo")}
                                        for f in proposti if isinstance(f, dict)]
    ok, problemi = verifica(fonti_ai, da_controllare)

    ultimo = articoli[-1]
    con_immagine = [a for a in reversed(sviluppi or articoli) if a.get("immagine_url")] \
        or [a for a in reversed(articoli) if a.get("immagine_url")]
    immagine = con_immagine[0]["immagine_url"] if con_immagine else None
    fonti = sorted({a["fonte"] for a in articoli})
    link = [{"fonte": a["fonte"], "url": a["url"], "titolo": a["titolo"]} for a in articoli]

    try:
        rilevanza = max(1, min(10, int(testo.get("rilevanza", 5))))
    except (TypeError, ValueError):
        rilevanza = 5

    if ok:
        dati_storia = {
            "titolo": (testo.get("titolo") or ultimo["titolo"])[:300],
            "etichetta": (testo.get("etichetta") or "")[:40] or None,
            "sintesi": testo.get("sintesi"),
            "da_verificare": False,
        }
    else:
        print(f"    ⚠ verifica fallita per storia {sid}: {problemi}")
        dati_storia = {"titolo": ultimo["titolo"][:300], "sintesi": None, "da_verificare": True}

    db.aggiorna("storie", {"id": f"eq.{sid}"}, {
        **dati_storia,
        "rilevanza": rilevanza,
        "immagine_url": immagine,
        "fonti": fonti,
        "link": link,
        "n_articoli": len(articoli),
        "da_aggiornare": False,
        "aggiornata_il": iso(adesso()),
    })

    if sviluppi:
        storia_nuova = any(a["ruolo_storia"] == "apertura" for a in sviluppi)
        for f in prepara_fotogrammi(proposti if ok else [], sviluppi, in_attesa):
            quando = f.pop("_quando", "")
            creato = db.crea("fotogrammi", {"storia_id": sid, **f})
            print(f"  ✚ storia {sid} [{rilevanza}/10] nuovo fotogramma: {f['titolo'][:80]}"
                  + ("  (da verificare)" if f["da_verificare"] else "")
                  + ("" if f["immagine_url"] else "  (senza foto)"))
            if creato:
                novita.append({
                    "storia_id": sid,
                    "fotogramma_id": creato[0]["id"],
                    "storia_titolo": dati_storia["titolo"],
                    "sintesi": dati_storia.get("sintesi"),
                    "titolo": f["titolo"],
                    "testo": f.get("testo"),
                    "quando": quando,
                })
        # chi segue la storia riceve una notifica (le storie appena nate non le segue ancora nessuno)
        if novita and not storia_nuova:
            ultima = novita[-1]["titolo"]
            altre = len(novita) - 1
            testo_notifica = ultima if altre == 0 else f"{ultima} (e altre {altre} novità)"
            db.aggiorna("storie", {"id": f"eq.{sid}"}, {"notifica_in_attesa": testo_notifica[:300]})
    elif in_attesa:
        # solo "stesso fatto": aggiungo le testate all'ultimo fotogramma, senza riaccendere il pallino
        ultimi = db.leggi("fotogrammi", {
            "select": "id,fonti,link", "storia_id": f"eq.{sid}",
            "order": "creato_il.desc", "limit": "1",
        })
        if ultimi:
            f = ultimi[0]
            nuove_fonti = sorted(set(f["fonti"]) | {a["fonte"] for a in in_attesa})
            nuovi_link = f["link"] + [{"fonte": a["fonte"], "url": a["url"], "titolo": a["titolo"]}
                                      for a in in_attesa]
            db.aggiorna("fotogrammi", {"id": f"eq.{f['id']}"},
                        {"fonti": nuove_fonti, "link": nuovi_link})
        print(f"  ↺ storia {sid} [{rilevanza}/10] aggiunte testate: {', '.join(a['fonte'] for a in in_attesa)}")

    for a in in_attesa:
        db.aggiorna("articoli", {"id": f"eq.{a['id']}"}, {"in_fotogramma": True})
    return novita


def scrivi() -> list[dict]:
    storie = db.leggi("storie", {
        "select": "id",
        "da_aggiornare": "is.true",
        "order": "aggiornata_il.asc",
        "limit": str(MAX_STORIE_PER_GIRO),
    })
    print(f"Storie da scrivere o aggiornare: {len(storie)}")
    novita = []
    for s in storie:
        novita += scrivi_storia(s)
    return novita


# ---------- 4. pulizia ----------

def pulizia() -> None:
    limite = iso(adesso() - timedelta(hours=24))
    db.elimina("fotogrammi", {"creato_il": f"lt.{limite}"})


def main() -> int:
    raggruppa()
    novita = scrivi()
    pulizia()
    # notifiche: notizie urgenti (in prova) e storie seguite
    try:
        avvisi.valuta_urgenze(novita)
    except Exception as ex:
        print(f"::warning::Urgenze non valutate: {str(ex)[:200]}")
    try:
        avvisi.invia_storie_seguite()
    except Exception as ex:
        print(f"::warning::Notifiche delle storie seguite non inviate: {str(ex)[:200]}")
    attive = db.leggi("storie_attive", {"select": "id,titolo,rilevanza"})
    print(f"Storie visibili nell'app adesso: {len(attive)}")
    for s in attive:
        print(f"  ◉ [{s['rilevanza']}/10] {s['titolo']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
