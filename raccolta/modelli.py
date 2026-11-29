"""Modelli AI usati da TeraPress (tutti su Groq, piano gratuito).
Se Groq rinomina o ritira un modello, cambia solo il nome qui.
Elenco aggiornato dei nomi: https://console.groq.com/docs/models"""

MODELLO_PRINCIPALE = "openai/gpt-oss-120b"   # filtro, sintesi, rassegna, breaking (1° voto)
MODELLO_CONTROLLO = "qwen/qwen3.8-27b"       # stesso fatto, verifica, breaking (2° voto), calendario

# Pausa tra una chiamata e l'altra allo stesso modello (secondi):
# il piano gratuito concede 8.000 token al minuto.
PAUSA_TRA_CHIAMATE = 25
