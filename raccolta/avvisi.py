"""Notifiche sul telefono oltre alla rassegna delle 5:30.

- NOTIZIE URGENTI: l'AI valuta ogni novità delle storie. IN PROVA: per ora si registra
  soltanto la decisione nella tabella "urgenze", senza mandare nulla. Per accenderle: URGENZE_IN_PROVA = False.
- STORIE SEGUITE: chi segue una storia riceve una notifica quando ha un passaggio nuovo (tema "storia-ID").
- PROMEMORIA DELLE SEDUTE: la sera prima dalle 18 e poco prima dell'inizio (tema "sedute").
- SPESE DELL'ALBO: nuove spese sopra la soglia scelta nell'app (temi "spese-5000" ... "spese-500000").

Di notte (dalle 22 alle 7) non parte niente: le notifiche delle storie seguite e delle spese
aspettano il mattino, le urgenti notturne vengono solo registrate.
"""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import supabase_db as db
from groq_ai import chiedi_con_riserva
from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE
from notifiche import invia_tema
from prompt_avvisi import SISTEMA_URGENZA

ROMA = ZoneInfo("Europe/Rome")

URGENZE_IN_PROVA = True          # prova iniziata l'8 dicembre 2026: da rivedere con Riccardo il 15 dicembre
MAX_URGENTI_AL_GIORNO = 2
ORE_FRESCHEZZA = 3               # una novità più vecchia di così non è più "urgente"
MAX_NOVITA_PER_CHIAMATA = 10

SOGLIE_SPESE = [5000, 20000, 50000, 100000, 500000]   # le stesse dell'app (Impostazioni)
GIORNI_SPESE = 3                 # spese raccolte da più giorni non si notificano più


def adesso_roma() -> datetime:
    return datetime.now(ROMA)


def notte(ora: datetime | None = None) -> bool:
    h = (ora or adesso_roma()).hour
    return h >= 22 or h < 7


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


def _quando(testo: str | None) -> datetime | None:
    if not testo:
        return None
    try:
        d = datetime.fromisoformat(testo.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def euro(valore: float, decimali: bool = True) -> str:
    testo = f"{valore:,.2f}" if decimali else f"{valore:,.0f}"
    return testo.replace(",", "X").replace(".", ",").replace("X", ".") + " €"


def leggibile(testo: str) -> str:
    """Gli atti dell'albo sono scritti in maiuscolo: li rendiamo leggibili."""
    lettere = [c for c in testo if c.isalpha()]
    if not lettere or sum(c.isupper() for c in lettere) < len(lettere) * 0.7:
        return testo
    t = testo.lower()
    return t[:1].upper() + t[1:]


def _accorcia(testo: str, massimo: int) -> str:
    testo = " ".join(testo.split())
    if len(testo) <= massimo:
        return testo
    return testo[:massimo - 1].rsplit(" ", 1)[0] + "…"


# ---------- notizie urgenti ----------

def valuta_urgenze(novita: list[dict]) -> None:
    """novita: i fotogrammi appena creati, con la loro storia.
    Ogni elemento: storia_id, fotogramma_id, storia_titolo, sintesi, titolo, testo, quando (ISO)."""
    if not novita:
        return
    gia = db.leggi("storie", {
        "select": "id",
        "id": f"in.({','.join(str(n['storia_id']) for n in novita)})",
        "urgente_il": "not.is.null",
    })
    gia_notificate = {s["id"] for s in gia}
    novita = [n for n in novita if n["storia_id"] not in gia_notificate][:MAX_NOVITA_PER_CHIAMATA]
    if not novita:
        return

    richiesta = {"novita": [
        {"id": n["fotogramma_id"], "storia": n["storia_titolo"], "sintesi_storia": (n.get("sintesi") or "")[:400],
         "titolo": n["titolo"], "testo": (n.get("testo") or "")[:500]}
        for n in novita
    ]}
    try:
        risposta, modello = chiedi_con_riserva(
            SISTEMA_URGENZA, json.dumps(richiesta, ensure_ascii=False),
            principale=MODELLO_PRINCIPALE, riserva=MODELLO_CONTROLLO, max_tokens=1200,
        )
    except Exception as ex:
        print(f"::warning::Valutazione delle urgenze non disponibile: {str(ex)[:150]}")
        return

    per_id = {}
    for v in risposta.get("valutazioni") or []:
        try:
            per_id[int(v.get("id"))] = v
        except (TypeError, ValueError):
            pass

    ora = adesso_roma()
    inizio_giorno = ora.replace(hour=0, minute=0, second=0, microsecond=0)
    inviate_oggi = len(db.leggi("urgenze", {
        "select": "id", "esito": "eq.inviata", "valutata_il": f"gte.{_iso(inizio_giorno)}",
    }))

    for n in novita:
        v = per_id.get(n["fotogramma_id"])
        if not v:
            continue
        urgente = v.get("urgente") is True
        titolo = _accorcia(str(v.get("titolo") or n["titolo"]), 70) if urgente else None
        testo = _accorcia(str(v.get("testo") or ""), 160) if urgente else None
        quando = _quando(n.get("quando"))

        if not urgente:
            esito = "no"
        elif quando and quando < ora - timedelta(hours=ORE_FRESCHEZZA):
            esito = "vecchia"
        elif URGENZE_IN_PROVA:
            esito = "prova"
        elif notte(ora):
            esito = "notte"
        elif inviate_oggi >= MAX_URGENTI_AL_GIORNO:
            esito = "limite"
        else:
            ok = invia_tema("breaking", titolo, testo or n["storia_titolo"],
                            {"tipo": "storia", "storia": n["storia_id"]},
                            canale="breaking", tag=f"urgente-{n['storia_id']}")
            esito = "inviata" if ok else "errore"
            if ok:
                inviate_oggi += 1
                db.aggiorna("storie", {"id": f"eq.{n['storia_id']}"}, {"urgente_il": _iso(ora)})

        db.crea("urgenze", {
            "storia_id": n["storia_id"],
            "fotogramma_id": n["fotogramma_id"],
            "urgente": urgente,
            "motivo": str(v.get("motivo") or "")[:300] or None,
            "titolo": titolo,
            "testo": testo,
            "esito": esito,
        })
        segno = "🚨" if urgente else "·"
        print(f"  {segno} urgenza [{esito}] storia {n['storia_id']}: {n['titolo'][:70]}"
              + (f" — {v.get('motivo')}" if urgente else ""))


# ---------- storie seguite ----------

def invia_storie_seguite() -> None:
    """Manda le notifiche in attesa per chi segue una storia (una per storia, mai di notte)."""
    if notte():
        return
    storie = db.leggi("storie", {
        "select": "id,titolo,etichetta,notifica_in_attesa",
        "notifica_in_attesa": "not.is.null",
        "limit": "30",
    })
    for s in storie:
        nome = s.get("etichetta") or s["titolo"]
        invia_tema(f"storia-{s['id']}", f"Novità: {_accorcia(nome, 60)}", s["notifica_in_attesa"],
                   {"tipo": "storia", "storia": s["id"]}, canale="storie", tag=f"storia-{s['id']}")
        db.aggiorna("storie", {"id": f"eq.{s['id']}"}, {"notifica_in_attesa": None})


# ---------- promemoria delle sedute ----------

def _ora_seduta(s: dict) -> str | None:
    o = (s.get("ora") or "").strip()
    return o[:5] if len(o) >= 4 else None


def promemoria_sedute() -> None:
    ora = adesso_roma()
    oggi = ora.date()
    domani = oggi + timedelta(days=1)
    sedute = db.leggi("sedute", {
        "select": "id,organo,data,ora,luogo,argomenti,streaming,avviso_vigilia_il,avviso_inizio_il",
        "and": f"(data.gte.{oggi.isoformat()},data.lte.{domani.isoformat()})",
    })
    for s in sedute:
        organo = s.get("organo") or "Consiglio comunale"
        orario = _ora_seduta(s)
        punti = len(s.get("argomenti") or [])

        # la sera prima, dalle 18
        if s["data"] == domani.isoformat() and ora.hour >= 18 and not notte(ora) and not s.get("avviso_vigilia_il"):
            parti = [f"Ore {orario}" if orario else None, s.get("luogo"),
                     (f"{punti} punti all'ordine del giorno" if punti > 1 else
                      "1 punto all'ordine del giorno" if punti == 1 else None)]
            corpo = " · ".join(p for p in parti if p) or "Domani la seduta"
            if invia_tema("sedute", f"Domani: {organo}", corpo, {"tipo": "seduta"},
                          canale="sedute", tag=f"seduta-{s['id']}"):
                db.aggiorna("sedute", {"id": f"eq.{s['id']}"}, {"avviso_vigilia_il": _iso(ora)})

        # poco prima dell'inizio (entro 90 minuti)
        if s["data"] == oggi.isoformat() and orario and not s.get("avviso_inizio_il"):
            try:
                h, m = (int(x) for x in orario.split(":"))
            except ValueError:
                continue
            inizio = ora.replace(hour=h, minute=m, second=0, microsecond=0)
            minuti = (inizio - ora).total_seconds() / 60
            if 0 < minuti <= 90:
                corpo = f"Alle {orario}" + (" · diretta dall'app, nel Calendario" if s.get("streaming") else "")
                if invia_tema("sedute", f"Tra poco: {organo}", corpo, {"tipo": "seduta"},
                              canale="sedute", tag=f"seduta-{s['id']}"):
                    db.aggiorna("sedute", {"id": f"eq.{s['id']}"}, {"avviso_inizio_il": _iso(ora)})


# ---------- spese dell'albo ----------

def avvisa_spese() -> None:
    """Notifica le spese nuove dell'albo, una notifica per soglia (il telefono è iscritto a una sola)."""
    if notte():
        return
    limite = _iso(adesso_roma() - timedelta(days=GIORNI_SPESE))
    atti = db.leggi("albo_atti", {
        "select": "numero,importo,entrata,descrizione,oggetto,pubblicato_dal,raccolto_il,fase,doppione_di",
        "avvisata_il": "is.null",
        "limit": "300",
    })
    if not atti:
        return
    spese = []
    for a in atti:
        try:
            cifra = float(a.get("importo") or 0)
        except (TypeError, ValueError):
            cifra = 0
        recente = (a.get("raccolto_il") or "") >= limite
        # concessioni, delibere, rettifiche e doppioni non sono spese nuove: niente notifica
        contata = (a.get("fase") or "impegno") in ("impegno", "pagamento", "gara") and not a.get("doppione_di")
        if cifra >= SOGLIE_SPESE[0] and not a.get("entrata") and recente and contata:
            spese.append({**a, "importo": cifra})

    for soglia in SOGLIE_SPESE:
        sopra = sorted((a for a in spese if a["importo"] >= soglia), key=lambda a: -a["importo"])
        if not sopra:
            continue
        top = sopra[0]
        cosa = _accorcia(top.get("descrizione") or leggibile(top["oggetto"]), 150)
        if len(sopra) == 1:
            titolo, corpo = f"Nuova spesa: {euro(top['importo'])}", cosa
        else:
            titolo = f"{len(sopra)} nuove spese da {euro(soglia, decimali=False)} in su"
            corpo = f"La più alta: {euro(top['importo'])} · {cosa}"
        invia_tema(f"spese-{soglia}", titolo, corpo,
                   {"tipo": "albo", "giorno": top["pubblicato_dal"], "atto": top["numero"]},
                   canale="spese", tag="spese")

    # tutti gli atti letti (anche quelli sotto soglia o troppo vecchi) non vanno più considerati
    adesso = _iso(adesso_roma())
    for i in range(0, len(atti), 50):
        numeri = ",".join(f'"{a["numero"]}"' for a in atti[i:i + 50])
        db.aggiorna("albo_atti", {"numero": f"in.({numeri})"}, {"avvisata_il": adesso})
