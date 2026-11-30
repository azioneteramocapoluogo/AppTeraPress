"""Modelli AI usati da TeraPress (tutti su Groq, piano gratuito).
Se Groq rinomina o ritira un modello, cambia solo il nome qui.
Elenco aggiornato dei nomi: https://console.groq.com/docs/models"""

MODELLO_PRINCIPALE = "openai/gpt-oss-120b"   # filtro, raggruppamento, sintesi, rassegna, breaking (1° voto)
MODELLO_CONTROLLO = "qwen/qwen3.8-27b"       # verifica, breaking (2° voto), calendario

# Piano gratuito di Groq: 8.000 token al minuto per modello.
# Il codice tiene il conto e aspetta da solo quando serve.
LIMITE_TOKEN_MINUTO = 8000
PAUSA_MINIMA = 2   # secondi minimi tra due chiamate allo stesso modello

# Quanto "ragionare" prima di rispondere. Qwen con ragionamento lungo esauriva i token
# e restituiva risposte vuote o tagliate: per la verifica gli chiediamo di rispondere diretto.
RAGIONAMENTO = {
    "openai/gpt-oss-120b": "low",
    "qwen/qwen3.8-27b": "none",
}
