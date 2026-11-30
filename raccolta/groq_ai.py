"""Chiamate a Groq con: risposta JSON, attesa sui limiti (429),
modello di riserva se il principale non risponde."""

import json
import os
import re
import time

import requests

from modelli import MODELLO_CONTROLLO, MODELLO_PRINCIPALE, PAUSA_TRA_CHIAMATE

URL_GROQ = "https://api.groq.com/openai/v1/chat/completions"
CHIAVE = os.environ["GROQ_API_KEY"]

_ultima_chiamata: dict[str, float] = {}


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


def _attendi_turno(modello: str) -> None:
    trascorso = time.time() - _ultima_chiamata.get(modello, 0)
    if trascorso < PAUSA_TRA_CHIAMATE:
        time.sleep(PAUSA_TRA_CHIAMATE - trascorso)


def chiedi_json(modello: str, sistema: str, utente: str, max_tokens: int = 3000) -> dict:
    payload = {
        "model": modello,
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": utente},
        ],
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "reasoning_effort": "low",
    }
    for _ in range(5):
        _attendi_turno(modello)
        r = requests.post(
            URL_GROQ,
            headers={"Authorization": f"Bearer {CHIAVE}"},
            json=payload,
            timeout=90,
        )
        _ultima_chiamata[modello] = time.time()

        if r.status_code == 429:
            attesa = float(r.headers.get("retry-after", 30))
            print(f"    limite Groq raggiunto su {modello}, attendo {attesa:.0f}s")
            if attesa > 120:
                raise ErroreGroq(f"quota esaurita su {modello} (attesa {attesa:.0f}s)")
            time.sleep(attesa + 1)
            continue
        if r.status_code == 400:
            # se un parametro non è supportato da questo modello, lo togliamo e riproviamo
            tolto = False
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
        return _estrai_json(contenuto)
    raise ErroreGroq(f"{modello}: troppi tentativi falliti")


def chiedi_con_riserva(sistema: str, utente: str, principale: str = MODELLO_PRINCIPALE,
                       riserva: str = MODELLO_CONTROLLO, **kw) -> tuple[dict, str]:
    """Prova il modello principale; se non risponde usa quello di riserva.
    Restituisce (risposta, modello usato)."""
    try:
        return chiedi_json(principale, sistema, utente, **kw), principale
    except (ErroreGroq, requests.RequestException, ValueError) as ex:
        print(f"    {principale} non disponibile ({ex}); passo a {riserva}")
        return chiedi_json(riserva, sistema, utente, **kw), riserva
