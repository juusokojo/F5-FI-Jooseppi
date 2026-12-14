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

## Automaattinen valinta (11.12.2026)

`speak.py`, `read_text.py` ja `kohtausaanet.py` noudattavat linjausta itse moduulin `scripts/palvelu.py` avulla. Komennot ovat samat kuin ennen:

1. Skripti ottaa SSH-yhteyden Lehmukseen (`lehmus-login1.oulu.fi`, muun osoitteen voi antaa ympäristömuuttujalla `F5_LEHMUS`). Yhteys toimii ilman salasanaa, kun Macin julkinen SSH-avain on Lehmuksen tiedostossa `~/.ssh/authorized_keys`.
2. Jos palvelua ei ole käynnissä eikä jonossa, skripti käynnistää sen GPU-varaukseen ja odottaa enintään 20 minuuttia, että se on valmis. Käynnissä olevaa palvelua se ei koskaan sammuta eikä käynnistä toista rinnalle.
3. Skripti avaa tunnelin palvelun solmuun ja lukee erä-avaimen muistiin. Avain ei näy ruudulla, komentorivillä eikä tiedostoissa.
4. Viite valitaan nimen perusteella: paikallinen viite `data/viite/v3/viite_selitys_2.wav` vastaa palvelun viitettä `viite_selitys_2`. Jos palvelussa ei ole samannimistä viitettä, puhe tuotetaan paikallisesti.
   Palvelun rekisterissä (Lehmuksessa `slurm/voices.json`, ei repossa) ovat kaikkien äänten tunnetilaviitteet (`data/viite/<ääni>/tunne_*`) ja 14.12.2026 alkaen myös suositusviite `viite_selitys_2` (Jooseppi). Jos sama viite on usealla äänellä, viitteen kansion nimi ratkaisee äänen. Rekisterissä tunnetilaviitteiden nopeus on 1,1 (Rooliharjoittelua varten), joten palvelun puhe on niillä hieman nopeampaa kuin paikallisesti. Suositusviitteellä nopeus on 1,0 kuten paikallisesti. Uusi viite lisätään kopioimalla `.wav` ja `.txt` kansioon `~/F5-FI-Jooseppi/data/viite/palvelu/<ääni>/`, lisäämällä rivi rekisteriin ja käynnistämällä palvelu uudelleen, kun Rooliharjoittelu ei käytä sitä.
5. Ehdokasvalinta (`--candidates 3`) toimii kuten ennenkin: palvelu tekee otot siemenillä 1, 2 ja 3, ja Macin Whisper valitsee niistä parhaan. Taukojen lyhennys (`--max-pause`, `--longest-pause`) tehdään Macilla valmiille äänelle.
6. Jos yhteyttä ei saada, skripti tuottaa puheen paikallisesti ja kertoo syyn rivillä `[puhepalvelu] …`. Jos yhteys katkeaa kesken, loput lauseet tuotetaan paikallisesti.

Paikallisen synteesin voi pakottaa valitsimella `--paikallinen` tai ympäristömuuttujalla `F5_PAIKALLINEN=1`. Skripti käyttää paikallista synteesiä myös silloin, kun pyydetään asetusta, jota palvelu ei tue (taulukko alla), ja kertoo sen. `read_text.py` kirjaa käytetyn taustan tiedostoon `asetukset.json` ja `kohtausaanet.py` tiedostoon `ajoitus.json` (kenttä `tausta`). Yhteyden voi kokeilla komennolla `.venv/bin/python -I scripts/palvelu.py`.

Alla olevat käsin tehtävät tavat ovat tarpeen vain skripteille, joissa automaattista valintaa ei vielä ole (`dialogue.py`).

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
| Siemenvalinta (`--seeds 4-11`) ja kuuntelusivu | Paikallisesti | `speak.py --seeds` tekee otot Macilla. Palvelusta ottoja voisi pyytää eri siemenillä, mutta kuuntelusivua ei vielä tehdä |
| Ehdokasvalinta Whisperillä (`--candidates 3`) | Kyllä, automaattisesti | Palvelu tekee otot, Macin Whisper (`mlx-whisper`) valitsee |
| Pitkä teksti (`read_text.py`) | Kyllä, automaattisesti | Skripti pyytää lauseet yksi kerrallaan ja tekee kappaletauot, lausekohtaiset tiedostot, `asetukset.json`-tiedoston ja kuuntelusivun Macilla kuten ennenkin |
| Oma viite (`--ref`) tai `f5fi.DEFAULT_REF` | Jos samanniminen viite on palvelussa | Muuten paikallisesti. Uusi viite lisätään rekisteriin (`slurm/voices.json`) Lehmuksessa. `--ref-text` ohjaa aina paikalliseen synteesiin |
| Taukojen lyhennys (`--max-pause`, `--longest-pause`) | Kyllä, automaattisesti | Tehdään Macilla valmiille äänelle. Kaksoispisteen kohdalla tulos voi poiketa paikallisesta, koska palvelu liittää osat itse |
| Raakateksti ilman korjauksia (`--raw`), `--speed`, `--tail`, `--ref-pad-ms` | **Ei** | Paikallisesti |
| Askelmäärä (`--nfe`) | Ei `/synthesize`-rajapinnassa | Laajempi `/speak`-rajapinta ottaa `nfe`:n erä-avaimella (testattu vain valetaustalla) |
| Videoiden kohtausäänet (`kohtausaanet.py`) | Kyllä, automaattisesti | Äänenvoimakkuus ja ajoitus Whisperillä tehdään Macilla kuten ennenkin |
| Vuoropuhelut (`dialogue.py`) | **Ei vielä** | Skripti on toisen istunnon työn alla. Liitetään, kun se on commitoitu |
| `speak.py` | Kyllä, automaattisesti | |
| Pythonista (`f5fi.synthesize`) | `palvelu.valitse_tausta(ref).synthesize(...)` | Katso `scripts/palvelu.py`:n alku |
| Tuloste | Sama | Mono-WAV, 24 kHz, 16 bit |

## Avoimet kohdat

Näitä ei ole toteutettu. Ne toteutetaan vasta, kun omistaja on hyväksynyt ne.

1. **Palveluvalinta `dialogue.py`:hin,** kun skripti on commitoitu.
2. **Erä-avain asiakkaaseen:** `puhepalvelu_client.py` käyttää vain Rooliharjoittelun avainta (`avain`). Erä-avaimen valinta puuttuu.
3. **Siemenvalinta (`--seeds`) ja raakateksti (`--raw`)** palvelun kautta.
4. **Viitteiden oletussiemenet** kuunnellaan uudelleen palvelimella, koska siemenet eivät siirry Macilta.

## Käyttöehdot

- Julkaistussa tai muille esitetyssä puheessa mainitaan, että puhe on tekoälyn tuottamaa ([AANI-JA-MALLI.md](../AANI-JA-MALLI.md)).
- Valdemarin mallia ja viitteitä ei viedä julkisiin repositorioihin tai dokumentteihin, eikä minkään äänen puhujan henkilöllisyyttä kirjoiteta mihinkään.
