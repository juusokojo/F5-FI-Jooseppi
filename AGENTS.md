# AGENTS.md: F5-fi

- Kieli: Python 3 (Mac: `/Users/jkojo22/Koodausprojektit/Kielimallit/f5-fi/.venv/bin/python`). Ei kehystä.
- Rakenne: `scripts/` (komentoriviskriptit ja moduulit `f5fi.py`, `palvelu.py`), `tests/` (unittest), `docs/`.
- Testit: `.venv/bin/python -W ignore -m unittest tests.<moduuli>` (koko sarja: `-m unittest discover tests`).
  Seitsemän `test_serve`-testiä kaatuu Macilla aina (koneen nimi ei ratkea); ne eivät kuulu tehtäviin.
- Koodityyli: koodi, kommentit ja docstringit englanniksi; käyttäjälle tulostettavat viestit suomeksi. Rivin pituus enintään 120.
  Pidä muutokset pieninä ja olemassa olevan tyylin mukaisina.
- Kiellot: ei uusia riippuvuuksia, ei git-komentoja (ei commit, stash, checkout, reset), ei testien muokkausta,
  ei tiedostoja tehtävän sallittujen tiedostojen ulkopuolelle. Älä aja mallia, Whisperiä tai SSH:ta: testit
  käyttävät valetaustaa.
- Puhepalvelun avainta ei koskaan tulosteta eikä kirjoiteta mihinkään.
