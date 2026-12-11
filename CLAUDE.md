# F5-fi: ohjeet tämän projektin istunnoille

- **Äänitteet tuotetaan Lehmuksen puhepalvelussa aina, kun siihen saadaan yhteys (omistajan linjaus 11.12.2026).** Jos palvelu ei ole käynnissä, sen saa käynnistää. Paikallinen synteesi Macilla on varalla, kun palveluun ei saada yhteyttä tai tarvittavaa ominaisuutta ei ole palvelussa. Ohje: [docs/aanitteet-palvelussa.md](docs/aanitteet-palvelussa.md).
- Palvelu on yhteinen Rooliharjoittelu-sovelluksen kanssa (GPU-varaus `rooliharjoittelu-sovellus`). Älä sammuta sitä (`slurm/stop.sh`, `scancel`) äänitteiden takia, äläkä käynnistä toista, jos yksi on jo käynnissä tai jonossa.
- Palvelun avainta ei tulosteta eikä kirjoiteta lokiin, tiedostoihin, repoon tai viesteihin.
- Valdemarin mallia ja viitteitä ei viedä julkisiin repositorioihin tai dokumentteihin, eikä minkään äänen puhujan henkilöllisyyttä kirjoiteta mihinkään.
- Julkaistussa tai esitetyssä puheessa mainitaan, että se on tekoälyn tuottamaa ([AANI-JA-MALLI.md](AANI-JA-MALLI.md)).
- Muiden projektien ohje: [docs/kaytto-muissa-projekteissa.md](docs/kaytto-muissa-projekteissa.md). Palvelimen ohje: [docs/palvelin-lehmus.md](docs/palvelin-lehmus.md).
- **Lehmus-delegointi on käytössä (päätös 11.12.2026, vaihtoehto C):** kaavamaiset skriptien liitokset delegoidaan aliagentille `tyonjohtaja` (`.tasks/T-xxx.md`, ohjeet `AGENTS.md`). Ytimet (esim. `scripts/palvelu.py`) ja testit tekee Claude.
