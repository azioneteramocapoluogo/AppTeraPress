"""Chiamate a Groq con: risposta JSON, rispetto del limite di token al minuto,
attesa sui 429, modello di riserva se il principale non risponde."""

import json
import os
import re
import time

import requests

from modelli import (LIMITE_TOKEN_MINUTO, MODELLO_CONTROLLO, MODELLO_PRINCIPALE,
                     PAUSA_MINIMA, RAGIONAMENTO)

URL_GROQ = "https://api.groq.com/openai/v1/chat/completions"
CHIAVE = os.environ["GROQ_API_KEY"]

# token usati negli ultimi 60 secondi, per modello: [(istante, token stimati)]
_uso: dict[str, list[tuple[float, int]]] = {}


PROMEMORIA_OGGETTO = ("\n\nATTENZIONE: rispondi con UN SOLO oggetto JSON tra parentesi graffe { }, "
                      "con i campi richiesti. Non rispondere con un elenco [ ].")


class ErroreGroq(Exception):
    pass


def _estrai_json(testo: str) -> dict:
    # alcuni modelli (es. qwen) scrivono il ragionamento tra <think> e </think>
    testo = re.sub(r"<think>.*?</think>", "", testo or "", flags=re.S).strip()
    try:
        return json.loads(testo)
    except json.JSONDecodeError:
        pass
    inizio, fine = testo.find("{"), testo.rfind("}")
    if inizio != -1 and fine > inizio:
        return json.loads(testo[inizio:fine + 1])
    raise ErroreGroq(f"risposta non in JSON: {testo[:200]}")


def _stima_token(sistema: str, utente: str, max_tokens: int) -> int:
    # in italiano ~3,5 caratteri per token; contiamo anche la risposta massima
    return int((len(sistema) + len(utente)) / 3.5) + max_tokens


def _attendi_turno(modello: str, stima: int) -> None:
    """Aspetta finché nella finestra degli ultimi 60 secondi c'è spazio per questa chiamata."""
    margine = int(LIMITE_TOKEN_MINUTO * 0.9)
    while True:
        ora = time.time()
        finestra = [(t, k) for t, k in _uso.get(modello, []) if ora - t < 60]
        _uso[modello] = finestra
        if not finestra:
            return
        usati = sum(k for _, k in finestra)
        trascorso = ora - finestra[-1][0]
        if usati + stima <= margine and trascorso >= PAUSA_MINIMA:
            return
        if usati + stima > margine:
            attesa = 60 - (ora - finestra[0][0]) + 1
        else:
            attesa = PAUSA_MINIMA - trascorso
        time.sleep(max(1, attesa))


def chiedi_json(modello: str, sistema: str, utente: str, max_tokens: int = 2000) -> dict:
    payload = {
        "model": modello,
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": utente},
        ],
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "reasoning_effort": RAGIONAMENTO.get(modello, "low"),
    }
    stima = _stima_token(sistema, utente, max_tokens)
    non_oggetto = 0
    for _ in range(6):
        _attendi_turno(modello, stima)
        r = requests.post(
            URL_GROQ,
            headers={"Authorization": f"Bearer {CHIAVE}"},
            json=payload,
            timeout=90,
        )
        _uso.setdefault(modello, []).append((time.time(), stima))

        if r.status_code == 429:
            attesa = float(r.headers.get("retry-after", 30))
            print(f"    limite Groq raggiunto su {modello}, attendo {attesa:.0f}s")
            if attesa > 120:
                raise ErroreGroq(f"quota esaurita su {modello} (attesa {attesa:.0f}s)")
            time.sleep(attesa + 1)
            continue
        if r.status_code == 400:
            tolto = False
            # il modello non è riuscito a produrre JSON valido in modalità JSON:
            # riproviamo senza modalità JSON e lo estraiamo noi dal testo
            if "json_validate_failed" in r.text and "response_format" in payload:
                payload.pop("response_format")
                tolto = True
            # parametri non supportati da questo modello
            for parametro in ("reasoning_effort", "response_format"):
                if parametro in payload and parametro in r.text:
                    payload.pop(parametro)
                    tolto = True
            if tolto:
                continue
        if r.status_code >= 500:
            time.sleep(10)
            continue
        if not r.ok:
            raise ErroreGroq(f"{modello} {r.status_code}: {r.text[:300]}")

        contenuto = r.json()["choices"][0]["message"].get("content") or ""
        risultato = _estrai_json(contenuto)
        # a volte il modello risponde con un elenco [ ... ] invece che con un oggetto { ... }
        if isinstance(risultato, list) and len(risultato) == 1 and isinstance(risultato[0], dict):
            risultato = risultato[0]
        if isinstance(risultato, dict):
            return risultato
        non_oggetto += 1
        if non_oggetto > 2:
            raise ErroreGroq(f"{modello} risponde con un elenco invece che con un oggetto JSON")
        print(f"    {modello} ha risposto con un elenco invece che con un oggetto JSON: riprovo")
        payload["messages"][1]["content"] = utente + PROMEMORIA_OGGETTO
    raise ErroreGroq(f"{modello}: troppi tentativi falliti")


def chiedi_con_riserva(sistema: str, utente: str, principale: str = MODELLO_PRINCIPALE,
                       riserva: str = MODELLO_CONTROLLO, **kw) -> tuple[dict, str]:
    """Prova il modello principale; se non risponde usa quello di riserva.
    Restituisce (risposta, modello usato)."""
    try:
        return chiedi_json(principale, sistema, utente, **kw), principale
    except (ErroreGroq, requests.RequestException, ValueError) as ex:
        print(f"    {principale} non disponibile ({str(ex)[:150]}); passo a {riserva}")
        return chiedi_json(riserva, sistema, utente, **kw), riserva
