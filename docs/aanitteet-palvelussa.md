# Äänitteet tuotetaan puhepalvelussa

Tämä ohje koskee kaikkia, jotka tuottavat F5-fi-äänillä äänitteitä: tämän projektin istuntoja ja muita projekteja, esimerkiksi videoiden puhetta. Linjaus on päivätty 11.12.2026.

## Linjaus

**Kun Lehmuksen F5-puhepalveluun saadaan yhteys, kaikki äänitteet tuotetaan siellä eikä paikallisesti Macilla.** Tämä koskee esimerkiksi videoiden kohtausääniä ja vuoropuheluja (`scripts/kohtausaanet.py`, `scripts/dialogue.py`), pitkän tekstin lukua (`read_text.py`) ja yksittäisiä lauseita (`speak.py`), myös silloin, kun niitä käytetään muista projekteista. Paikallinen synteesi on Macilla liian hidasta: lyhyt lause vie 10–25 sekuntia ja minuutin luenta noin 10 minuuttia.

**Paikallinen synteesi on varalla.** Käytä sitä vain, kun

- palveluun ei saada yhteyttä (SSH ei toimi, tunneli ei aukea tai pyynnöt eivät mene perille), tai
- tarvitset ominaisuutta, jota palvelu ei vielä tue (katso [Mitä palvelu tukee](#mitä-palvelu-tukee)). Kerro silloin käyttäjälle, miksi tuotit äänitteen paikallisesti.

**Jos palvelu ei ole käynnissä, sen saa käynnistää äänitteitä varten (omistajan päätös 11.12.2026).** Tarkista ensin, ettei palvelua ole käynnissä tai jonossa (`squeue -u $USER --name=f5fi-puhe`). Jos ei ole, käynnistä se Lehmuksessa samalla komennolla kuin Rooliharjoittelun käynnistyspainike:

```bash
cd ~/F5-FI-Jooseppi && sbatch --reservation=rooliharjoittelu-sovellus --partition=normal --time=08:00:00 --cpus-per-task=2 --mem=16G slurm/serve.sbatch
```

Odota, että `~/.f5-palvelu/osoite.json` ilmestyy (mallien lataus kestää muutaman minuutin). Palvelu sammuu itsestään, kun puhetta ei ole tuotettu 30 minuuttiin, joten sitä ei tarvitse sammuttaa jälkikäteen. Rooliharjoittelu voi käyttää samaa palvelua sillä välin.

Palvelu on kuvattu tiedostossa [palvelin-lehmus.md](palvelin-lehmus.md) (Slurm-työ `slurm/serve.sbatch`, asiakas `scripts/puhepalvelu_client.py`).

## Älä sammuta palvelua äänitteiden takia

Äänitteet tehdään **samalla palvelulla, jota Rooliharjoittelu-sovellus käyttää** (GPU-varaus `rooliharjoittelu-sovellus`). Siksi:

- **Älä aja `slurm/stop.sh`:ta äläkä `scancel`-komentoa äänitteiden takia,** et ennen etkä jälkeen. `stop.sh` sammuttaa kaikki käyttäjän `f5fi-puhe`-työt, myös Rooliharjoittelun käynnissä olevan palvelun, ja käynnissä oleva harjoitus menettää äänensä.
- Palvelua ei tarvitse sammuttaa äänitteiden jälkeen. Se sammuu itsestään, kun puhetta ei ole tuotettu 30 minuuttiin.
- Älä käynnistä toista palvelua, jos yksi on jo käynnissä tai jonossa. Uusi työ ottaisi osoitteen ja vaihtaisi avaimen Rooliharjoittelulta kesken käytön.
- **Käytä erä-avainta** (Lehmuksessa `~/.f5-palvelu/avaimet.json`, kenttä `batch`), jos se on olemassa. Erä-avaimen lauseet jonottavat Rooliharjoittelun lauseiden takana, joten äänitteet eivät hidasta harjoitusta. Erä-avaimella jono on pidempi (64 lausetta) ja yksi pyyntö saa olla 5 000 merkkiä. Rooliharjoittelun avaimella (`avain`) pyyntö saa olla enintään 600 merkkiä ja neljä lausetta, ja äänitteet kilpailisivat samasta lyhyestä jonosta harjoituksen kanssa.

## Avain

Avain on salasana. **Älä tulosta sitä, älä kirjoita sitä lokiin, komentoriville, tiedostoon, repoon tai viestiin, äläkä kopioi sitä Macille tiedostona.** Lue se aina suoraan Lehmuksen tiedostosta silloin, kun tarvitset sitä. Avain vaihtuu jokaisella palvelun käynnistyksellä, samoin solmu ja portti, joten lue osoite ja avain uudelleen, kun yhteys katkeaa.

## Yhteys Macilta

Palvelu on klusterin sisäverkossa (HTTP ilman salausta, osoite muotoa `http://<solmu>:<portti>`). Macilta siihen ei pääse suoraan. Tapoja on kaksi. Alla `<lehmus>` tarkoittaa Lehmuksen kirjautumissolmua muodossa `käyttäjä@palvelin` tai SSH-asetusten nimeä.

### Tapa A: tuota Lehmuksessa ja kopioi WAV-tiedostot takaisin (suositus)

Avain ei tässä tavassa poistu Lehmuksesta. Sopii erityisesti, kun äänitteitä on paljon.

1. Kopioi tekstit Lehmukseen: `scp tekstit.json <lehmus>:aanitteet/`
2. Tuota äänitteet Lehmuksessa curlilla tai `puhepalvelu_client.py`:llä (asiakas lukee osoitteen ja avaimen itse tiedostoista `~/.f5-palvelu/osoite.json` ja `avain`, eikä tulosta avainta). Erä-avaimella curl-esimerkki:

   ```bash
   D=~/.f5-palvelu
   URL=$(python3 -c "import json;print(json.load(open('$D/osoite.json'))['url'])")
   curl -s $URL/health
   python3 -c "import json;print('Authorization: Bearer '+json.load(open('$D/avaimet.json'))['batch'])" \
     | curl -sS -H @- --data-binary @pyynto.json $URL/synthesize -o puhe.wav
   ```

   `-H @-` lukee otsakkeen putkesta, joten avain ei näy komentorivillä eikä prosessilistassa. `pyynto.json` on muotoa `{"voice": "jooseppi", "clip": "<viite>", "text": "...", "seed": 1}`.
3. Kopioi tulokset Macille: `scp '<lehmus>:aanitteet/*.wav' /polku/kansio/`

### Tapa B: SSH-tunneli kirjautumissolmun kautta

Kirjautumissolmulta pääsee palvelun solmun porttiin (kokeiltu `probe.sbatch`:lla), joten tunneli toimii. Avain on tässä tavassa Macilla vain muistissa, ei tiedostossa.

```bash
ssh <lehmus> cat .f5-palvelu/osoite.json                 # {"url": "http://<solmu>:<portti>", ...}; osoite ei ole salainen
ssh -N -L 8765:<solmu>:<portti> <lehmus> &               # tunneli: Macin portti 8765 -> palvelu
curl -s http://localhost:8765/health
KEY=$(ssh <lehmus> "python3 -c \"import json,os;print(json.load(open(os.path.expanduser('~/.f5-palvelu/avaimet.json')))['batch'])\"")
printf 'Authorization: Bearer %s\n' "$KEY" \
  | curl -sS -H @- --data-binary @pyynto.json http://localhost:8765/synthesize -o puhe.wav
```

- `printf` on komentotulkin sisäinen komento, joten avain ei näy prosessilistassa. Älä kirjoita `echo $KEY` tai `curl -H "Authorization: Bearer $KEY"`.
- Älä käytä Macilla `puhepalvelu_client.py`:tä: se lukee avaimen tiedostosta, ja avain pitäisi silloin kirjoittaa Macin levylle.
- Tee pyynnön JSON Pythonilla, jotta lainausmerkit ja ääkköset menevät oikein, esimerkiksi `python3 -c 'import json,sys;print(json.dumps({"voice":"jooseppi","clip":sys.argv[1],"text":sys.argv[2],"seed":1}, ensure_ascii=False))' <viite> "Teksti." > pyynto.json`.
- Kun palvelu käynnistyy uudelleen, solmu, portti ja avain vaihtuvat. Avaa tunneli uudelleen ja lue avain uudelleen. Sulje tunneli lopuksi (`kill %1`).

Palvelun viitteet saa selville rajapinnasta `GET /voices` (avain vaaditaan) tai 400-virheilmoituksesta, joka luettelee ne.

## Mitä palvelu tukee

| Paikallinen ominaisuus | Palvelussa | Huomioita |
|---|---|---|
| Äänet Jooseppi, Justiina, Justiina2 ja Valdemar, suositeltu malli | Kyllä | Palvelu valitsee mallin äänen mukaan |
| Tekstin korjaukset (`f5fi.py`: pieni alkukirjain, rajageminaatio Voikolla, kaksoispisteen jako) | Kyllä | Palvelu tekee ne itse. Lähetä tavallista kirjoitettua suomea, luvut sanoina. Käsin tehdyt kirjoitusasukorjaukset toimivat kuten paikallisesti |
| Lauseiksi jako ja 0,3 s tauko lauseiden välissä | Kyllä | Yksi pyyntö palauttaa yhden WAV-tiedoston |
| Siemen (`--seed`) | Kyllä, kenttä `seed` | Macilla hyväksytty siemen antaa palvelimella todennäköisesti eri oton (MPS vs. CUDA). Kuuntele uudelleen |
| Siemenvalinta (`--seeds 4-11`) ja kuuntelusivu | Osittain | Ottoja voi tehdä pyytämällä samaa tekstiä eri siemenillä, mutta kuuntelusivua ja `siemenet.json`-tiedostoa ei tehdä |
| Ehdokasvalinta Whisperillä (`--candidates 3`) | **Ei** | `mlx-whisper` toimii vain Macilla. Palvelu tekee yhden oton |
| Pitkä teksti (`read_text.py`) | Osittain | Erä-avaimella enintään 5 000 merkkiä pyyntöä kohden. Kappaletaukoa (0,7 s), `--until-s`- ja `--paragraphs`-valintoja, lausekohtaisia tiedostoja, `asetukset.json`-tiedostoa Whisper-litterointeineen ja kuuntelusivua ei ole. Kappaleet voi pyytää erikseen ja liittää yhteen |
| Oma viite (`--ref`, `--ref-text`) tai `f5fi.DEFAULT_REF` | **Ei** | Vain palvelun rekisterissä olevat viitteet (`clip`). Uusi viite lisätään rekisteriin (`slurm/voices.json`) Lehmuksessa |
| Taukojen lyhennys (`--max-pause`, `--longest-pause`) | **Ei** | |
| Raakateksti ilman korjauksia (`--raw`) | **Ei** | |
| Askelmäärä (`--nfe`) | Ei `/synthesize`-rajapinnassa | Laajempi `/speak`-rajapinta ottaa `nfe`:n erä-avaimella (testattu vain valetaustalla) |
| Videoiden kohtausäänet ja vuoropuhelut (`kohtausaanet.py`, `dialogue.py`) | **Ei suoraan** | Skriptit tuottavat puheen paikallisesti. Palveluvalintaa niissä ei ole |
| `speak.py`, `read_text.py` ja `f5fi.synthesize` palvelun kautta | **Ei suoraan** | Skripteissä ei ole palveluvalintaa. Käytä toistaiseksi curlia tai `puhepalvelu_client.py`:tä |
| Tuloste | Sama | Mono-WAV, 24 kHz, 16 bit |

## Avoimet kohdat

Näitä ei ole toteutettu. Ne toteutetaan vasta, kun omistaja on hyväksynyt ne.

1. **Palveluvalinta paikallisiin skripteihin** (`speak.py`, `read_text.py`, `kohtausaanet.py`, `dialogue.py`): skripti käyttäisi palvelua, kun siihen saadaan yhteys, ja siirtyisi muuten paikalliseen synteesiin. Ilman tätä linjausta noudatetaan käsin.
2. **Erä-avain asiakkaaseen:** `puhepalvelu_client.py` käyttää vain Rooliharjoittelun avainta (`avain`). Erä-avaimen valinta puuttuu.
3. **Ehdokasvalinta palvelussa:** Whisper GPU:lla palvelimessa, tai Whisper-valinta Macilla palvelun tuottamista otoista.
4. **Pitkän tekstin luku palvelussa:** kappaletauot, lausekohtaiset tiedostot, litteroinnit ja kuuntelusivu kuten `read_text.py`:ssä.
5. **Taukojen lyhennys, raakateksti ja omat viitteet** palvelun kautta.
6. **Viitteiden oletussiemenet** kuunnellaan uudelleen palvelimella, koska siemenet eivät siirry Macilta.

## Käyttöehdot

- Julkaistussa tai muille esitetyssä puheessa mainitaan, että puhe on tekoälyn tuottamaa ([AANI-JA-MALLI.md](../AANI-JA-MALLI.md)).
- Valdemarin mallia ja viitteitä ei viedä julkisiin repositorioihin tai dokumentteihin, eikä minkään äänen puhujan henkilöllisyyttä kirjoiteta mihinkään.
