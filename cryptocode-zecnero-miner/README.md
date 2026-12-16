# Zecnero Miner voor Umbrel

Mint Zecnero (ZMR, algoritme `rx/zecnero2`) op de processor van je Umbrel. De
miner is ondergeschikt aan alles wat er verder draait, en een winstbewaker zet
hem stil als het geld kost.

**Alle bedragen in de app zijn een schatting.** Geen belofte en geen advies.

## Eerlijk over de risico's

- **Nieuwe munt.** Zecnero bestaat pas sinds december 2026. Koers en
  moeilijkheid kunnen in dagen sterk veranderen. De munt kan waardeloos worden.
- **Eén anonieme ontwikkelaar, geen externe audit.** Niemand heeft de code
  onafhankelijk nagekeken. De officiële programma's zijn niet door anderen na
  te bouwen met exact hetzelfde resultaat.
- **Dunne markt.** Op 15 december 2026 was het dagvolume op NoirTrade ongeveer
  600 dollar, tegen ruim 12.000 dollar aan nieuwe munten per dag. Een prijs op
  het scherm betekent niet dat je voor die prijs kunt verkopen. De app
  waarschuwt als het volume onder 10% van de dagproductie ligt.
- **De miner is code van een derde.** Deze app behandelt hem als
  onbetrouwbaar (zie Afscherming). Dat beperkt de schade; het maakt de code
  niet betrouwbaar.

De app vraagt **nooit** om een seed of private key, bewaart ze niet, en kan
niets verkopen of verhandelen. Je vult alleen een ontvangstadres in.

## Wat de app doet

- **Na installatie staat de miner op GESTOPT.** Hij begint pas als je een
  geldig uitbetaaladres (unified, begint met `nu1`) hebt ingevuld én op Start
  klikt. Je keuze (gestart of gestopt) blijft bewaard na een herstart.
- **Eerste 3 minuten na het opstarten van de Umbrel doet hij niets**, zodat
  je andere apps eerst op gang komen.
- **Standaard 4 threads**, instelbaar van 1 tot 12.
- **Laagste prioriteit**: XMRig `cpu-priority 0`, `nice 19`, `SCHED_IDLE` en
  het laagste Docker-gewicht (`cpu_shares: 2`). Zodra iets anders de processor
  wil, krijgt dat voorrang.
- **Geheugengrens 6 GB**, zonder swap erbij.
- **Geen dev fee.** In de broncode staat de donatie op 0 (standaard en
  minimum); de bouw stopt als dat ooit anders is. De miner start bovendien met
  `--donate-level=0`.
- **Dashboard**: je hashrate met een grafiek van de laatste 24 uur (één punt
  per 5 minuten, bewaard in de eigen map van de app), per kern welke threads
  minen, de temperatuur, en de **moeilijkheid van het netwerk**: hoeveel
  pogingen (hashes) één blok nu gemiddeld kost, met een grafiek van de
  afgelopen week. Je beste share staat ernaast: komt een share boven de
  moeilijkheid uit, dan is het een blok.
- **Jouw apparaten**: mint je ook op een ander apparaat naar hetzelfde adres
  via de pool (bijvoorbeeld een Mac, met een eigen naam), dan zie je dat
  apparaat naast je Umbrel, met wat alles samen haalt. Deze Umbrel komt uit de
  eigen meting, ook in de solo-stand. De andere apparaten komen van
  pool.zecnero.org: de app vraagt daar elke 5 minuten welke apparaten op je
  adres minen. Je ziet de hashrate volgens de pool (gemiddeld over 1 uur) en
  wanneer de laatste share binnenkwam. Het saldo bij de pool hoort bij je
  adres, niet bij één apparaat. Apparaatnamen komen van buiten en worden
  streng gecontroleerd: alleen letters, cijfers, punt, streep en liggend
  streepje, hooguit 32 tekens en hooguit 20 apparaten.

### Threads en de processorgrens

Een Umbrel-app kan de Docker-grens `cpus` niet laten meebewegen met een
instelling in het dashboard. Daarom twee lagen:

1. `cpus: 12` in `docker-compose.yml` is het harde plafond (het maximum van de
   instelling).
2. De bewaker in de container start de miner met precies zoveel threads als
   jij instelt en pint hem vast op evenveel processorkernen, zo veel mogelijk
   op verschillende fysieke kernen. Met 4 threads gebruikt de miner dan 4 van
   de 12.

Eerlijk: laag 2 is een afspraak die de miner zelf zou kunnen verbreken, want
hij draait in dezelfde container als de bewaker. Wat Docker hard afdwingt is
laag 1 (hooguit 12), het laagste gewicht (`cpu_shares: 2`) en de geheugengrens.
Wil je een hard plafond van 4, zet dan `cpus: 4` in `docker-compose.yml` en
stel niet meer dan 4 threads in. Heeft een computer minder dan 12 threads, dan
weigert Docker `cpus: 12`; verlaag het getal daar naar het aantal dat hij heeft.

Meer threads is niet altijd sneller. Boven het aantal echte kernen (6 op een
Ryzen 5 7430U) delen threads een kern, het snelle geheugen en het vermogen.

### Stroom en Krakpot

Processor en ingebouwde GPU delen in deze mini-pc samen 15 tot 25 watt. Draait
Krakpot tegelijk op de GPU, dan gaan beide langzamer en klopt het ingevulde
extra vermogen (standaard 12 watt) minder goed. Meet het liefst zelf met een
stekkermeter en vul dat getal in.

## Warmtebeveiliging

Elke 5 seconden leest het dashboard de temperatuur van de processor (sensor
`k10temp`).

- 88 °C of meer, 30 seconden achter elkaar: de miner pauzeert. Bij 95 °C meteen.
- Onder 75 °C gaat hij vanzelf verder, op zijn vroegst na 5 minuten.
- Start zet deze pauze niet opzij; Stop werkt altijd.
- Is de sensor niet te lezen, dan werkt de beveiliging niet. Het dashboard zegt
  dat dan.

## Winstbewaker

Elk uur:

    eigen hashrate / netwerk-hashrate × 6,0625 × (86400 / werkelijke bloktijd) × (1 − poolfee) = ZMR per dag
    ZMR per dag × prijs = dollar per dag
    dollar per dag − stroomkosten = netto

- 6,0625 ZMR is de blokbeloning van 6,25 min 3% voor de oprichter.
- Netwerk-hashrate, werkelijke bloktijd en moeilijkheid: `explorer.zecnero.org`
  (valt die weg: het netwerkcijfer van de pool, met 75 seconden als bloktijd).
  Het dashboard haalt deze cijfers elke 10 minuten op, en de geschiedenis van
  de moeilijkheid hooguit één keer per uur.
- Prijs: de **laatste prijs** van ZMR/USDT op NoirTrade. Het bod staat ernaast.
  Valt NoirTrade weg, dan geldt de handmatige prijs die je zelf invult.
- Stroomkosten: extra watt × 24 uur × prijs per kWh, omgerekend met de koers
  EUR/USD die je invult.
- Staat het netto bedrag langer dan de drempel (standaard 6 uur) onder nul,
  dan **pauzeert** de miner. Het dashboard toont de reden; met een
  ntfy-onderwerp krijg je ook een melding.
- **Automatisch hervatten gebeurt alleen als je dat aanvinkt.** Anders druk je
  zelf op Start.
- Is er geen prijs of geen netwerkcijfer, dan rekent de bewaker niet en
  pauzeert hij ook niet: onbekend telt niet als verlies.

## Solo met eigen node (optioneel)

Standaard mint de app via de pool. In het dashboard kun je bij Instellingen de
stand op **Solo met eigen node** zetten. Wat er dan gebeurt:

1. De container `node` start `zecnerod`, een eigen Zecnero-node, en haalt de
   keten binnen. De node betaalt een gevonden blok rechtstreeks uit naar jouw
   adres. Daarvoor moet het adres een **Orchard-ontvanger** hebben; een gewoon
   `nu1…`-adres uit de Zecnero-wallet heeft dat. De app controleert dit.
2. Pas als de node bij is, genoeg verbindingen heeft, hetzelfde laatste blok
   ziet als explorer.zecnero.org (als die bereikbaar is) en de brug
   (`zecnero-bridge`) een proefblok kan samenstellen dat de node goedkeurt,
   start de brug. De miner mint dan via de brug op je eigen node.
3. Gaat er iets mis (node achter, te weinig verbindingen, ander blok dan de
   explorer, brug valt om), dan stopt de brug en mint de miner vanzelf via de
   pool verder. Zodra alles weer klopt, gaat hij terug naar de eigen node.

**Wat solo betekent:**

- **Geluk in plaats van een gemiddelde.** Vind je een blok, dan krijg je het
  hele blok (ongeveer 6 ZMR) zonder poolfee. Vind je niets, dan krijg je
  niets. Gemiddeld komt het op hetzelfde neer als de pool, min de poolfee, maar
  je kunt weken niets vinden. Het dashboard toont de kans per dag en hoe vaak
  je gemiddeld een blok vindt; dat is een schatting die meeloopt met de
  hashrate van het netwerk.
- **Reken pas op een gevonden blok na 100 bevestigingen** (ongeveer 2 uur).
  Tot dan kan een ander blok het nog verdringen. Het dashboard volgt elk
  gevonden blok: ingediend, in de keten, rijp (100 bevestigingen), of verweesd
  (een ander blok won). De uitbetaling is afgeschermd (Orchard): de
  explorer kan niet laten zien naar wie die gaat. Je ziet het in je wallet.
- **De eigen node is ook code van een derde.** zecnerod en zecnero-bridge komen
  van dezelfde anonieme ontwikkelaar, zonder audit. Ze worden net als de miner
  zelf gebouwd uit de broncode, op de commits die de ondertekende release
  `mainnet-v1.0.0` noemt, en draaien net zo afgeschermd.
- **Geheugen en processor.** De node mag maximaal 2 kernen en 3 GB geheugen
  gebruiken, met gewoon gewicht (hij moet op tijd nieuw werk maken), en draait
  met nice 10: onder je andere apps, boven de miner. Met de miner (6 GB) erbij
  kan de app samen tot 9 GB gebruiken.
- **Schijf.** De keten staat in `data/node` van de app. Hoe groot die wordt is
  niet gemeten; de keten is nog jong en dus klein, en groeit mee. Ze zit niet in
  de Umbrel-back-up: ze is altijd opnieuw op te halen.
- **De node blijft aan zolang de stand op solo staat**, ook als de miner
  gestopt of gepauzeerd is. Zo hoeft hij na een pauze niet in te halen. Zet de
  stand terug op pool om de node te stoppen.
- **Einde ondersteuning.** zecnerod 1.0.0 stopt vanzelf bij blok 120.960,
  ongeveer eind maart 2027 (de ontwikkelaar dwingt zo updates af). Het dashboard
  waarschuwt twee weken van tevoren. Daarvoor is een nieuwe versie van deze app
  nodig; tot dan mint de miner gewoon via de pool.
- **De brug heeft geen wachtwoord.** Hij is niet van buiten de Umbrel te
  bereiken, wel door andere apps op het interne Docker-netwerk. Wie daarop
  mint, mint voor jouw adres; de brug accepteert maximaal 4 verbindingen. De
  RPC van de node (met wachtwoord) luistert alleen binnen de eigen container.

**Bijwerken vanaf 1.0.x:** een update van Umbrel maakt de nieuwe map
`data/node` niet zelf aan. Dan maakt Docker hem aan als root en kan de node er
niet in schrijven; het dashboard meldt dat. Maak hem in dat geval één keer aan
(in een terminal op de Umbrel, vraagt je wachtwoord):

```bash
sudo mkdir -p ~/umbrel/app-data/cryptocode-zecnero-miner/data/node
```

```bash
sudo chown 1000:1000 ~/umbrel/app-data/cryptocode-zecnero-miner/data/node
```

Daarna de app stoppen en weer starten.

## Afscherming

| Maatregel | Hoe |
| --- | --- |
| Zelf gebouwd | Uit de openbare broncode op gitlab.com/zecnero, op één vaste commit. De bouwstraat controleert de handtekening van de officiële release en dat die dezelfde commit noemt. |
| Geen beheerrechten | Niet privileged, `cap_drop: ALL`, `no-new-privileges`, gebruiker 1000 (niet root). |
| Alleen-lezen | `read_only: true`; alleen `/tmp` (16 MB, bij de node 256 MB, in het geheugen) is beschrijfbaar. |
| Geen toegang tot de host | Geen host-netwerk, geen devices, geen docker-socket, geen host-mappen. Alleen de eigen app-data. |
| Miner gescheiden van het dashboard | Drie containers. De miner en de node kunnen de opdrachten alleen lezen en alleen hun eigen status schrijven. Je instellingen staan in een map die zij niet zien. |
| Eigen node (alleen solo) | Zelfde afscherming als de miner. Instellingen en RPC-wachtwoord staan alleen in het geheugen van de container en worden bij elke start opnieuw gemaakt; de ingebouwde miner van de node is uit en niet meegebouwd. |
| Geen MSR-aanpassing | Uitgezet bij het bouwen (`WITH_MSR=OFF`) en bij het starten (`--randomx-wrmsr=-1`). Geen host-sysctl's. |
| XMRig-API alleen intern | Luistert op 127.0.0.1 in de miner-container, met een willekeurige toegangscode. Geen poort gepubliceerd. |
| Knoppen alleen via je Umbrel-login | Start, Stop en instellingen werken alleen via de Umbrel-proxy, niet vanuit andere apps. |
| Poolverbinding | TLS, met de vingerafdruk van het officiële poolcertificaat vastgezet. |

**Wat overblijft:** de miner-container zit op hetzelfde Docker-netwerk als je
andere Umbrel-apps en heeft internet nodig voor de pool. Hij kan dus proberen
andere apps op het netwerk aan te spreken, net als elke andere Umbrel-app. Een
kernel-lek waarmee code uit een container breekt, houdt dit ook niet tegen.
De miner kan ook zijn eigen statusmap volschrijven en zo schijfruimte van je
Umbrel opmaken; daar zit geen grens op. Hetzelfde geldt voor de node en de map
`data/node`.

## Huge pages (optioneel, jouw keuze)

De app zet dit **niet** zelf aan. Huge pages maken RandomX meestal merkbaar
sneller, maar reserveren vast geheugen dat andere apps dan niet meer kunnen
gebruiken.

Aanzetten op de Umbrel (in een terminal, vraagt je wachtwoord):

```bash
sudo sysctl -w vm.nr_hugepages=1280
```

Dat reserveert 1280 × 2 MB = **ongeveer 2,5 GB** werkgeheugen, tot je het
terugzet of de Umbrel herstart. Op een machine met 16 GB is dat veel: kijk
eerst of je andere apps genoeg overhouden.

Terugzetten:

```bash
sudo sysctl -w vm.nr_hugepages=0
```

Of de miner in zijn afgeschermde container de huge pages ook echt gebruikt, is
niet vooraf getest. Je ziet het in het dashboard onder "Laatste regels van de
miner" (regel met `huge pages`). Zie je daar 0%, zet het dan weer terug.

## Installeren

1. **De winkel moet openbaar zijn.** Umbrel kan een privé-repository niet
   lezen. Daarom staat deze app in een eigen, openbare repository.
2. **GitHub: het image op Public.** Na de eerste geslaagde bouw staat het
   image bij https://github.com/cryptocodes-labs?tab=packages. Open
   `cryptocode-zecnero-miner` → Package settings → Change visibility → Public.
3. **Umbrel: winkel toevoegen.** App Store → de drie puntjes rechtsboven →
   Community App Stores → plak `https://github.com/cryptocodes-labs/umbrel-zecnero`
   → Add.
4. **Installeren.** Open de winkel Cryptocode → Zecnero Miner → Install.
5. **Adres invullen.** Open de app, vul bij Instellingen je `nu1…`-adres in en
   klik op Bewaren. Controleer het adres teken voor teken: een uitbetaling naar
   een verkeerd adres is niet terug te halen.
6. **Start.** Klik op Start. Na een herstart van de Umbrel wacht de miner
   eerst 3 minuten.

## Bijwerken

- Een geïnstalleerde app draait vanuit een **kopie** in
  `~/umbrel/app-data/cryptocode-zecnero-miner/`. Een wijziging op GitHub komt
  daar pas terecht via een update.
- Een update verschijnt in Umbrel alleen als het **versienummer** in
  `umbrel-app.yml` omhoog is gegaan. Daarna: App Store → Updates → Update.
- Images staan op `ghcr.io/cryptocodes-labs` en zijn in `docker-compose.yml`
  op vingerafdruk (digest) vastgezet. Een uitgebrachte versie wordt nooit
  overschreven.
- Verander je met de hand iets aan omgevingsvariabelen van een Umbrel-app, dan
  werkt **Herstarten niet**: je moet de app **stoppen en daarna starten**.
  Deze app heeft zelf geen omgevingsvariabelen; alles stel je in het dashboard
  in en dat werkt meteen.

## Hashrate meten per aantal threads

Zet de miner in het dashboard eerst op **Stop**. Daarna op de Umbrel:

```bash
sudo docker exec -it cryptocode-zecnero-miner_miner_1 python3 -I /app/meet.py
```

Dat meet 1 tot en met 12 threads, elk ongeveer 3 minuten, met het algoritme
van Zecnero (`rx/zecnero2`), op dezelfde laagste prioriteit en dezelfde kernen
als het echte minen. Er wordt niets ingestuurd
en er gaat geen verbinding naar buiten. Alleen een paar aantallen meten:

```bash
sudo docker exec -it cryptocode-zecnero-miner_miner_1 python3 -I /app/meet.py --threads 2,4,6
```

Meet met je andere apps gewoon aan: dan zie je wat er in de praktijk
overblijft.

## Wat getest is en wat niet

Getest in de bouwstraat (GitHub Actions), bij elke wijziging:

- de winstberekening met vaste getallen, de adrescontrole, pauzeren en
  hervatten, de 3 minuten wachttijd, het bewaren van instellingen en
  toestand, en het lezen van de bronnen met echte en kapotte antwoorden;
- de containers: het dashboard antwoordt, de miner start niet zonder adres en
  niet zonder Start, alles draait als gewone gebruiker met een alleen-lezen
  bestandssysteem en zonder beheerrechten;
- de eigen node: de node-bewaker met een nep-node (inhalen, controles, brug aan
  en uit, gevonden blokken volgen), de adrescontrole tegen de officiële
  testvectoren van Zcash, en in de container een proef op regtest: een eigen
  proefketen zonder verbinding met wie dan ook, waarop de brug één blok
  samenstelt dat naar een Orchard-adres uitbetaalt en de node dat goedkeurt.
  Dat blok wordt niet doorgerekend.

**De miner mint nooit in de bouwstraat** (GitHub verbiedt dat). Daar wordt
alleen het versienummer opgevraagd en een proefstart gedaan die stopt vóór het
rekenen. De eigen node wordt daar nooit op het hoofdnet gestart.

Niet getest of niet te bewijzen:

- of de code van de miner zelf te vertrouwen is;
- de werkelijke hashrate, het stroomverbruik en het geheugengebruik op jouw
  Umbrel (meet dat zelf met het commando hierboven);
- de eigen node op het echte netwerk: hoe lang inhalen duurt, hoeveel schijf en
  geheugen hij gebruikt, en of een echt gevonden blok goed doorkomt. Dat zie je
  pas op je Umbrel;
- of de pool, de explorer en NoirTrade hun gegevens in dezelfde vorm blijven
  aanbieden. Verandert die vorm, dan toont de app "niet bruikbaar" en rekent
  hij niet verder, in plaats van met verkeerde cijfers te rekenen.

## Broncode en licentie van de miner

Het image bevat `xmrig-zecnero`, een afsplitsing van XMRig onder de GPL
versie 3, ongewijzigd gebouwd uit:
https://gitlab.com/zecnero/xmrig-zecnero, commit
`c0c92364c96a261e087752a66787feb4445cf0e1`. Hoe het gebouwd wordt staat in
`zecnero-miner/Dockerfile`.

Voor de solo-stand bevat het image ook `zecnerod` (een afsplitsing van Zebra)
en `zecnero-bridge`, beide onder MIT of Apache 2.0, ongewijzigd gebouwd uit
https://gitlab.com/zecnero/zecnerod, commit
`e5301a84218ff293fc4a1b89056e58bb61963d7c`, en
https://gitlab.com/zecnero/zecnero-bridge, commit
`5d6a69a121c1e87a803c74cf307b69395f9a666a`. Hoe ze gebouwd worden staat in
`zecnero-node/Dockerfile`.
