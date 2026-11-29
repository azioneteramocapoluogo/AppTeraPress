"""Elenco delle fonti di TeraPress.

tipo "rss"  → feed RSS/Atom
tipo "html" → nessun feed: si leggono i link della homepage
riserva_wp  → API WordPress da usare se il feed RSS non risponde o è vuoto
allarme_ore → dopo quante ore senza articoli nuovi compare un avviso nei log
"""

FONTI = [
    {
        "nome": "Ekuonews",
        "tipo": "rss",
        "url": "https://www.ekuonews.it/feed/",
        "allarme_ore": 24,
    },
    {
        "nome": "Certastampa",
        "tipo": "rss",
        # Joomla: il formato /feed/ non funziona, serve questo
        "url": "https://www.certastampa.it/?format=feed&type=rss",
        "allarme_ore": 24,
    },
    {
        "nome": "Piazza Martiri News",
        "tipo": "rss",
        # prima il feed della categoria Teramo, poi quello generale
        # (la politica comunale a volte esce in altre categorie)
        "url": "https://www.piazzamartirinews.com/category/teramo/feed/",
        "allarme_ore": 24,
    },
    {
        "nome": "Piazza Martiri News",
        "tipo": "rss",
        "url": "https://www.piazzamartirinews.com/feed/",
        "allarme_ore": 24,
    },
    {
        "nome": "Il Trafiletto",
        "tipo": "rss",
        "url": "https://www.iltrafiletto.it/feed/",
        "riserva_wp": "https://www.iltrafiletto.it/wp-json/wp/v2/posts?per_page=20&_embed=1",
        "allarme_ore": 24,
    },
    {
        "nome": "I Due Punti",
        "tipo": "html",
        "url": "https://www.iduepunti.it/",
        "allarme_ore": 24,
    },
    {
        "nome": "Comune di Teramo",
        "tipo": "rss",
        # comunicati ufficiali: servono al calendario e a confermare le notizie
        "url": "https://www.comune.teramo.it/it/news/feed",
        "allarme_ore": 96,
    },
]
