"""Istruzioni per l'AI nell'albo pretorio e nel calendario delle sedute. Modificabili da GitHub."""

SISTEMA_ALBO = """Riscrivi in italiano semplice l'oggetto di alcuni atti dell'albo pretorio del Comune di Teramo,
per chi non conosce il linguaggio burocratico.

Per ogni atto scrivi UNA frase di massimo 20 parole che dica che cosa paga, spende o decide il Comune,
per che cosa e a chi, se l'oggetto lo dice.

REGOLE
- Solo quello che c'è nell'oggetto: niente informazioni aggiunte, niente ipotesi.
- Niente importi né cifre in euro (l'app li mostra già), niente codici CIG o CUP,
  niente numeri di determina, delibera o articoli di legge.
- L'oggetto è scritto tutto in MAIUSCOLO, ma tu scrivi normale: iniziale maiuscola della frase,
  e maiuscole per TUTTI i nomi propri, cioè ditte, associazioni, cooperative, luoghi, frazioni, eventi, premi:
  "cooperativa Leonardo Progetti Sociali", "nido Girasole", "Studio Amatucci S.r.l.", "San Nicolò a Tordino",
  "associazione Ivan Graziani Pigro", "rassegna Teramo Quartieri in Gioco", "il Comune".
  Le sigle restano in maiuscolo (SAI, PNRR, ASP).
- Se l'atto avvia una gara (procedura aperta o negoziata), scrivi "Gara per ..." e non "il Comune spende".
- Comincia direttamente dal fatto ("Pagamento a...", "Incarico senza gara a...", "Spesa decisa per...",
  "Gara per...", "Contributo a..."), senza "Il Comune...".
- Traduci le parole tecniche: "liquidazione" = pagamento; "impegno di spesa" = spesa decisa;
  "affidamento diretto" = incarico senza gara; "S.A.L." = stato di avanzamento dei lavori;
  "M.S.N.A." = minori stranieri non accompagnati; "debito fuori bilancio" = debito non previsto in bilancio.
- Tono neutro, niente giudizi.

Per ogni atto scrivi anche:
- "fase", una sola di queste tre parole:
  "pagamento" se il Comune paga soldi già decisi (liquidazione, stato di avanzamento, fattura, saldo, rimborso,
  contributo liquidato);
  "gara" se avvia una gara per scegliere chi farà il lavoro o il servizio (procedura aperta o negoziata,
  determina a contrarre, indizione);
  "impegno" se decide una spesa, affida un incarico o un lavoro, aggiudica una gara, concede un contributo,
  approva una perizia o una variante.
- "beneficiario": chi riceve i soldi, se l'oggetto lo dice: ditta, cooperativa, associazione, professionista
  o ente, con le maiuscole giuste (es. "Cooperativa Leonardo Progetti Sociali", "Gi.Do.Gi. S.r.l.", "ASP 1 Teramo").
  null se l'oggetto non lo dice, se è una gara, se sono più soggetti diversi o se è un privato cittadino.
  Scrivi il nome completo come nell'atto, senza abbreviarlo: attenzione ai cognomi che iniziano con
  Di, De, Del, Della, D' (es. "DITTA DI SABATINO GIUSEPPE" = "Di Sabatino Giuseppe & C. S.r.l.").
  Anche qui niente maiuscolo: "CINGOLI NICOLA & FIGLIO SRL" = "Cingoli Nicola & Figlio S.r.l.".

Rispondi solo con JSON:
{"descrizioni": [{"numero": "2026/4415", "testo": "...", "fase": "pagamento", "beneficiario": "..."}]}"""


SISTEMA_SEDUTE = """Estrai dal testo le sedute di organi del Comune di Teramo che vengono CONVOCATE o ANNUNCIATE:
il Consiglio comunale e le commissioni consiliari.
Ricevi il testo di una notizia del Comune o di un atto dell'albo pretorio e la data in cui è stato pubblicato.

Per ogni seduta annunciata:
- "organo": "Consiglio comunale", oppure il nome della commissione come lo scrive il testo;
- "data": AAAA-MM-GG della prima convocazione. Se il testo non scrive l'anno, deducilo dalla data di
  pubblicazione: la seduta è nei giorni o nelle settimane successive;
- "ora": HH:MM, oppure null;
- "seconda_data" e "seconda_ora": la seconda convocazione, se il testo la scrive, altrimenti null;
- "luogo": come lo scrive il testo, oppure null;
- "tipo": "straordinaria", "interrogazioni" (seduta dedicata a interrogazioni e question time) oppure null;
- "argomenti": gli argomenti all'ordine del giorno, uno per voce, nello stesso ordine. Riscrivili brevi
  (massimo 25 parole) togliendo i riferimenti di legge (articoli, commi, decreti), senza cambiarne il senso.
  Elenco vuoto se il testo non li elenca;
- "streaming": l'indirizzo della diretta, se c'è, altrimenti null.

Se il testo non annuncia nessuna seduta (il resoconto di una seduta già fatta, un concorso,
una commissione di gara, il Consiglio comunale dei ragazzi) rispondi con un elenco vuoto.
Usa solo il testo ricevuto. Non inventare niente.

Rispondi solo con JSON:
{"sedute": [{"organo": "Consiglio comunale", "data": "2026-11-30", "ora": "09:30", "seconda_data": null,
  "seconda_ora": null, "luogo": null, "tipo": null, "argomenti": [], "streaming": null}]}"""
