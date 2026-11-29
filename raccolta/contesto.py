"""Contesto locale per l'AI e per le regole del filtro.
Puoi modificare liberamente questi elenchi da GitHub (matita)."""

import re

# Frazioni e località del Comune di Teramo (una notizia lì È Teramo città)
FRAZIONI_TERAMO = [
    "San Nicolò a Tordino", "Cavuccio", "Frondarola", "Scapriano",
    "Valle San Giovanni", "Piano della Lenta", "Putignano", "Colleminuccio",
    "Colle Santa Maria", "Varano", "Monticelli", "Ponzano", "Nepezzano",
    "Caprafico", "Colle Caruno", "Rapino", "Rocciano", "Sant'Atto",
    "Castagneto", "Colleatterrato", "Colleparco", "Villa Mosca", "Villa Cona",
    "Viola", "Cannelli", "Piano d'Accio", "Villa Pavone", "Piano Solare",
    "Gammarana", "Villa Vomano", "Miano", "Forcella", "Poggio Cono",
    "Villa Ripa", "Spiano",
]

# Sindaco e consiglieri comunali (fonte: comune.teramo.it, pagina "Consiglio comunale").
# Nessuna appartenenza politica di proposito: l'AI non deve dedurne.
SINDACO = "Gianguido D'Alberto"
PRESIDENTE_CONSIGLIO = "Alberto Melarangelo"
CONSIGLIO_COMUNALE = [
    "Gianguido D'Alberto", "Flavio Bartolini", "Emiliano Carginari",
    "Antonio Di Ovidio", "Ianfranco Lancione", "Luca Pilotti",
    "Gianni Calandrini", "Andrea Core", "Fiorenzo Falasca", "Sara Falini",
    "Debora Fantozzi", "Luca Malavolta", "Simone Mistichelli",
    "Valentina Papa", "Michele Raiola", "Massimo Varani", "Luca Corona",
    "Mario Cozzi", "Franco Fracassa", "Pasquale Tiberii", "Laura Angeloni",
    "Carlo Antonetti", "Niki Bartolini", "Alessandro Di Berardino",
    "Maria Cristina Marroni", "Caterina Provvisiero", "Berardo Rabbuffo",
    "Alessio D'Egidio", "Alberto Melarangelo", "Lorenza Contrisciani",
    "Martina Maranella", "Valeria Di Giandomenico", "Giorgia Carnessale",
]

# Comuni vicini: una notizia che riguarda solo loro NON è Teramo città
COMUNI_VICINI = [
    "Atri", "Giulianova", "Roseto degli Abruzzi", "Mosciano Sant'Angelo",
    "Campli", "Bellante", "Castellalto", "Canzano", "Montorio al Vomano",
    "Torricella Sicura", "Basciano", "Cermignano", "Penna Sant'Andrea",
    "Cortino", "Civitella del Tronto", "Notaresco", "Morro d'Oro", "Pineto",
    "Silvi", "Tortoreto", "Alba Adriatica", "Martinsicuro", "Nereto",
    "Sant'Omero", "Sant'Egidio alla Vibrata", "Castel Castagna",
    "Cellino Attanasio", "Isola del Gran Sasso", "Castelli", "Crognaleto",
    "Valle Castellana", "Rocca Santa Maria", "L'Aquila", "Pescara",
]

# Regola 1: almeno uno di questi termini (senza, l'articolo non va all'AI)
_TERMINI_POLITICI = [
    r"consiglio comunale", r"consiglier[ei]", r"\bsindac[oa]\b", r"vicesindac[oa]",
    r"\bgiunta\b", r"assessor[ei]", r"assessora", r"maggioranza", r"opposizion[ei]",
    r"\bdelibera", r"mozion[ei]", r"interrogazion[ei]", r"ordine del giorno",
    r"bilancio comunale", r"bilancio di previsione", r"rendiconto",
    r"variazione di bilancio", r"capogruppo", r"commissione consiliare",
    r"dimission[ei]", r"sfiducia", r"rimpasto", r"elezioni comunali",
    r"\bpartit[oi]\b", r"coalizione", r"centrodestra", r"centrosinistra",
    r"lista civica", r"fratelli d.italia", r"\bfdi\b", r"\bpd\b",
    r"partito democratico", r"forza italia", r"\blega\b(?! pro)",
    r"movimento 5 stelle", r"\bm5s\b", r"italia viva", r"\bavs\b",
    r"noi moderati", r"\bazione\b", r"palazzo di citt[àa]", r"d.alberto",
    r"\bnomin[ae]\b", r"\bdup\b", r"regolamento comunale", r"question time",
]
RE_POLITICA = re.compile("|".join(_TERMINI_POLITICI), re.I)

# Regola 2: deve esserci un riferimento a Teramo città
def _nome_flessibile(nome: str) -> str:
    """Accetta apostrofi diversi (' o ’) e spazi multipli."""
    return re.escape(nome).replace("'", "[’']").replace(r"\ ", r"\s+")


def _cognome(nome: str) -> str:
    parti = nome.split()
    # cognomi composti: "Di Ovidio", "Di Berardino", "Di Giandomenico", "D'Egidio"
    if len(parti) >= 3 and parti[-2].lower() in ("di", "de", "del", "della"):
        return " ".join(parti[-2:])
    return parti[-1]


_TERMINI_TERAMO = (
    [r"\bteram[oa]\b", r"palazzo di citt[àa]", r"d.alberto"]
    + [re.escape(f) for f in FRAZIONI_TERAMO]
    # nome e cognome dei consiglieri, in entrambi gli ordini
    + [_nome_flessibile(n) for n in CONSIGLIO_COMUNALE]
    + [_nome_flessibile(f"{_cognome(n)} {n.replace(_cognome(n), '').strip()}") for n in CONSIGLIO_COMUNALE]
    # "consigliera Papa", "assessore Core", "capogruppo Corona"...
    + [rf"(consiglier[ea]|assessor[ea]|capogruppo|presidente)\s+(comunale\s+)?{_nome_flessibile(_cognome(n))}\b"
       for n in CONSIGLIO_COMUNALE]
)
RE_TERAMO = re.compile("|".join(_TERMINI_TERAMO), re.I)


SISTEMA_FILTRO = f"""Sei il filtro di una rassegna stampa sulla POLITICA DELLA CITTÀ DI TERAMO (il Comune capoluogo, Abruzzo):
l'attività del Comune e tutte le prese di posizione politiche che riguardano la città.
Per ogni articolo decidi se va nella rassegna.

INCLUDI ("politica_teramo") solo se l'articolo riguarda l'attività politica e amministrativa del Comune di Teramo:
- sindaco, giunta, assessori, consiglio comunale, consiglieri, gruppi consiliari, commissioni;
- partiti, liste e movimenti quando parlano di questioni del Comune di Teramo;
- delibere, bilancio, nomine, regolamenti, opere e servizi decisi o contestati a livello comunale;
- crisi, dimissioni, polemiche, repliche, conferenze stampa politiche sulla città;
- comunicati ufficiali del Comune di Teramo con contenuto politico o amministrativo;
- politici di qualsiasi livello (comunale, provinciale, regionale, parlamentare) che prendono posizione
  su un problema, un'opera, un servizio o un'istituzione della città di Teramo o delle sue frazioni,
  anche quando chiedono conto alla Regione, alla Provincia, alla ASL o allo Stato;
- decisioni di Regione, Provincia o Stato che riguardano specificamente la città di Teramo, con un risvolto politico.
Una notizia nelle frazioni del Comune di Teramo conta come Teramo città: {", ".join(FRAZIONI_TERAMO)}.
Il sindaco di Teramo è {SINDACO}; il presidente del consiglio comunale è {PRESIDENTE_CONSIGLIO}.
Componenti del consiglio comunale di Teramo: {", ".join(CONSIGLIO_COMUNALE)}.
Se un articolo parla di uno di loro nel suo ruolo comunale, riguarda Teramo città.
Questo elenco non dice a quale partito appartengono: non dedurlo mai.

ESCLUDI ("scartato"):
- cronaca nera, incidenti, sport, cultura, eventi, meteo, guasti, salvo che ci sia una presa di posizione politica sul Comune di Teramo;
- politica di altri comuni, anche vicini: {", ".join(COMUNI_VICINI)};
- politica di Provincia, Regione, Parlamento e Stato che non riguarda specificamente la città di Teramo;
- articoli dove "Teramo" indica solo la provincia nel suo insieme;
- segnalazioni di cittadini, degrado, multe, disservizi, lavori e guasti, SE nell'articolo non c'è
  la presa di posizione di un politico né un atto di sindaco, giunta o consiglio.

ESEMPI
- "Scuole di Fontanelle, il sindaco replica alle polemiche": Fontanelle è una frazione di Atri e il sindaco è quello di Atri → scartato.
- "Corona di FdI attacca D'Alberto sulle dimissioni ritirate" → politica_teramo.
- "Eccellenza, vincono Avezzano e Mosciano" → scartato.
- "Viadotto di Sant'Atto chiuso da cinque mesi, Pepe: «La Regione chiarisca»": un politico prende posizione su un'opera in una frazione di Teramo → politica_teramo.
- "San Nicolò, anziani cacciati dal giardino pubblico" (solo la segnalazione dei cittadini) → scartato.
- "Disabile multato in ZTL nonostante il contrassegno" (caso di burocrazia, nessun politico) → scartato.

REGOLE
- Decidi solo da quello che c'è scritto. Nel dubbio vero, includi e scrivilo nel motivo.
- Non attribuire mai appartenenze politiche che l'articolo non scrive.
- "motivo": una frase breve in italiano che cita l'elemento decisivo.

Rispondi solo con JSON in questo formato:
{{"risultati": [{{"id": 123, "decisione": "politica_teramo", "motivo": "..."}}]}}"""
