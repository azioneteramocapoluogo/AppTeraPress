"""TeraPress 2.0 · Tappa 2a · Filtro "politica del Comune di Teramo".

1. Regole (gratis, senza AI): servono un termine politico E un riferimento
   a Teramo città. Chi non li ha viene scartato subito.
2. AI (gpt-oss-120b su Groq, riserva qwen): decide sugli articoli rimasti,
   a gruppi di 8, e scrive il motivo di ogni decisione.
Il log stampa ogni decisione, così puoi controllare il filtro.
"""

import json
import sys

import supabase_db as db
from contesto import RE_POLITICA, RE_TERAMO, SISTEMA_FILTRO
from groq_ai import ErroreGroq, chiedi_con_riserva

GRUPPO = 8               # articoli per chiamata
CARATTERI = 700          # testo inviato per articolo (titolo a parte)
MAX_GRUPPI = 10          # al massimo 80 articoli all'AI per giro
STATI_VALIDI = {"politica_teramo", "scartato"}


def regole(art: dict) -> str | None:
    """Restituisce il motivo dello scarto, oppure None se va all'AI."""
    testo = f"{art['titolo']} {(art.get('testo') or '')[:3000]}"
    if not RE_POLITICA.search(testo):
        return "regola: nessun termine politico"
    if art["fonte"] != "Comune di Teramo" and not RE_TERAMO.search(testo):
        return "regola: nessun riferimento a Teramo città"
    return None


def main() -> int:
    articoli = db.da_filtrare()
    print(f"Articoli da filtrare: {len(articoli)}")
    if not articoli:
        return 0

    candidati = []
    scartati_regola = 0
    for a in articoli:
        motivo = regole(a)
        if motivo:
            db.segna_filtrato(a["id"], "scartato", motivo)
            scartati_regola += 1
        else:
            candidati.append(a)
    print(f"Scartati dalle regole: {scartati_regola} · inviati all'AI: {len(candidati)}")

    inclusi = esclusi = rimandati = 0
    gruppi = [candidati[i:i + GRUPPO] for i in range(0, len(candidati), GRUPPO)]
    for gruppo in gruppi[:MAX_GRUPPI]:
        voci = [
            {
                "id": a["id"],
                "fonte": a["fonte"],
                "titolo": a["titolo"],
                "testo": (a.get("testo") or "")[:CARATTERI],
            }
            for a in gruppo
        ]
        try:
            risposta, modello = chiedi_con_riserva(
                SISTEMA_FILTRO, "Articoli:\n" + json.dumps(voci, ensure_ascii=False)
            )
        except (ErroreGroq, Exception) as ex:
            print(f"::warning::Filtro AI non disponibile, riprovo al prossimo giro: {ex}")
            rimandati += len(gruppo)
            continue

        per_id = {}
        for r in risposta.get("risultati", []):
            try:
                per_id[int(r.get("id"))] = r
            except (TypeError, ValueError):
                pass

        for a in gruppo:
            r = per_id.get(a["id"])
            decisione = (r or {}).get("decisione")
            if decisione not in STATI_VALIDI:
                rimandati += 1          # resta "da_filtrare", riprova al prossimo giro
                continue
            motivo = f"{modello.split('/')[-1]}: {r.get('motivo', '')}"
            db.segna_filtrato(a["id"], decisione, motivo)
            if decisione == "politica_teramo":
                inclusi += 1
                print(f"  ✔ [{a['fonte']}] {a['titolo'][:90]}  →  {r.get('motivo', '')}")
            else:
                esclusi += 1
                print(f"  ✘ [{a['fonte']}] {a['titolo'][:90]}  →  {r.get('motivo', '')}")

    print(f"Politica Teramo: {inclusi} · scartati dall'AI: {esclusi} · rimandati: {rimandati}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
