<p align="center"><img src="icon.png" width="128" alt="Slimme Warmtepomp"></p>

# SmartHeatpump voor Home Assistant

🇬🇧 **English version: [README.en.md](README.en.md)**

Zelflerende regeling voor warmtepompen met vloerverwarming. Ontwikkeld voor een Alsavo-pomp via Tuya Local, maar bruikbaar voor elke pomp waarvan je de doeltemperatuur als `number` kunt instellen.

## Wat doet het

- **Leert je huis kennen.** Uit de sensoren leert de integratie hoe snel je huis afkoelt, hoe traag de vloer opwarmt en afkoelt en hoeveel de zon bijdraagt. Daaruit rolt vanzelf een eigen stooklijn. Tot het model genoeg data heeft (ca. 2-3 dagen) gebruikt de integratie je handmatige stooklijn en wordt die geleidelijk vervangen.
- **Vloer warm bij bedtijd.** De planner kijkt vooruit (weer, zon, dag/nacht-setpoints) en verwarmt de vloer *voor* je bedtijd extra voor, zodat de kamer na bedtijd niet onder het setpoint zakt en de pomp 's nachts niet hard hoeft te herstellen. Een avondcorrectie leert bij: was de kamer één uur na bedtijd te koud, dan wordt de vloer de volgende dag iets verder opgeladen.
- **Stille uren.** Van bedtijd tot einde van de nacht is de maximale opslag beperkt (`Max Opslag Stille Uren`) en weegt energiegebruik zwaarder (`Voorkeur Stille Uren`).
- **Stroomprijs (optioneel).** Met een prijssensor met voorspelling (Nordpool, EPEX Spot, Frank Energie, ENTSO-E of vergelijkbaar: een lijst met start + prijs in de attributen) wordt warmte verschoven naar goedkopere uren, binnen de comforttolerantie. Zonder voorspelling wordt de huidige prijs vergeleken met de afgelopen 48 uur. De eenheid van de sensor wordt gelezen en omgerekend naar €/kWh: een prijs in ct/kWh of in €/MWh werkt dus ook (voor de voorspelling in de attributen wordt dezelfde eenheid aangenomen). Heeft de sensor geen eenheid, dan wordt de waarde genomen zoals hij is.
- **Zonnepanelen (optioneel).** Bij overschot telt stroom minder zwaar en kan `Zonnepanelen Boost` extra warmte in de vloer opslaan.
- **Warm tapwater (optioneel).** Vul een vattemperatuursensor en een schakelaar in en je krijgt: minimumtemperatuur, bijladen op goedkope/zonne-uren, een legionellacyclus (standaard wekelijks, 60 °C) en een maximale looptijd als beveiliging. Haalt de boiler zijn doel niet binnen die looptijd (veel pompen halen zonder element maar ongeveer 55 °C), dan wacht de regeling 24 uur (legionella) of 6 uur (gewoon verwarmen) voor ze het opnieuw probeert, verwarmt het huis intussen gewoon en stuurt een melding. Zonder prijssensor start de legionellacyclus 's middags (12:00 tot 17:00), niet midden in de nacht. De warmtepomp zelf moet het omschakelen van het ventiel regelen.
- **Compressorbescherming.** Minimale draaitijd en stilstandtijd, geen pendelen door afrondingsfouten (setpoints worden over de tijd gemiddeld), ontdooi-detectie, zomermodus op het 24-uursgemiddelde met hysterese, en een minimale kamertemperatuur als vorstbeveiliging.

## Installatie

HACS > Custom repository > `https://github.com/SvLogchem/SmartHeatpump` > installeren > herstarten > Instellingen > Apparaten & diensten > Integratie toevoegen > *Slimme Warmtepomp*.

Verplicht: kamer- en buitentemperatuur. Voor het leren heb je daarnaast de **retourtemperatuur** (of een vloersensor) en de **aanvoertemperatuur** nodig; de compressorfrequentie maakt het nauwkeuriger. Alles is later aan te passen via *Herconfigureren*.

### Instelwizard (v2.18.0)

Je vult niet alles in één scherm in, maar loopt in vijf korte stappen door de installatie. Bij *Herconfigureren* start dezelfde wizard met je huidige keuzes.

1. **Installatie:** sturen op retour of aanvoer, stapgrootte, het **type warmtepomp** (*Alsavo/Tuya* of *Algemeen*, dat voorzichtiger start) en de **integratie van de pomp** (bijvoorbeeld `localtuya`). Met dat laatste worden de pompvelden gefilterd en worden de juiste sensoren voorgesteld; schakel het filter uit als je sensoren uit verschillende integraties haalt.
2. **Ruimte en buiten:** hoofdruimte, eventueel **extra ruimtes** (zoveel als je wilt), buiten-, aanvoer-, retour- en vloersensor.
3. **Warmtepomp:** frequentie, vermogen (of spanning en stroom), **zoveel doorstromingssensoren als je hebt**, coil en de eigen buitensensor van de pomp.
4. **Aansturing:** de `number` voor de doeltemperatuur en de aan/uit-schakelaar. Laat je ze leeg, dan meet en leert de integratie alleen (schaduwmodus).
5. **Extra's:** vink aan wat je wilt koppelen (weer en stroomprijs, zonnepanelen en net, ramen en deuren, aanwezigheid, warm tapwater, meldingen). Per aangevinkte keuze volgt één kort scherm; niet aangevinkt wordt overgeslagen. Ontvink je iets bij *Herconfigureren*, dan worden de bijbehorende koppelingen verwijderd.

De velden zijn vooraf ingevuld als er een goede kandidaat is gevonden (op eenheid, apparaatklasse en naam: °C, Hz, W, l/min, …). Controleer ze even, het blijft een voorstel. Bestaande installaties worden automatisch omgezet (`flow_rate_sensor_1/2` worden één lijst `flow_rate_sensors`).

### Meerdere ruimtes

Alle ruimtes delen één waterkring, dus per ruimte stoken kan niet. Wat wel kan, is kiezen hoe de ruimtes meetellen (*Ruimte en buiten* → *Hoe worden meerdere ruimtes gebruikt?*):

- **Hoofdruimte stuurt, extra ruimtes bewaken** (standaard): de regeling stuurt op de hoofdruimte. Wordt een extra ruimte kouder dan `Minimum Extra Ruimtes` (standaard 17 °C), dan komt er een extra warmtevraag van gelijke grootte bij (maximaal 3 K), zodat er langer wordt gestookt tot ook die ruimte weer boven het minimum is. Het geleerde huismodel, de avondcorrectie en de stooklijncorrectie blijven op de echte temperatuur van de hoofdruimte leren: een koude slaapkamer maakt de woonkamer niet "te koud" voor het model.
- **Gemiddelde:** het gemiddelde van alle ruimtes.
- **Koudste:** de koudste ruimte bepaalt.

Valt een extra ruimte uit, dan wordt die genegeerd. Valt de **hoofdsensor** uit, dan houdt de regeling haar laatste stand vast (zoals bij elke ontbrekende kamersensor, met vorstbeveiliging): de andere ruimtes nemen de plaats van de woonkamer niet over, want het doel is een doel voor de hoofdruimte. Het dashboard toont de ruimtes en wat de regeling ervan maakt (attribuut `kamers` op *Berekend Setpoint*).

### Sensorcontrole (Reparaties)

De integratie bewaakt de sensoren die ze gebruikt en meldt een probleem onder *Instellingen → Systeem → Reparaties* (en als melding, als je die hebt ingesteld):

- een sensor die al 30 minuten geen waarde heeft;
- een sensor die al 6 uur niet is bijgewerkt (niet bij de compressorfrequentie, die uren op dezelfde waarde kan staan, en niet bij aanvoer, retour, vloer en vermogen zolang de pomp stilstaat);
- een onwaarschijnlijke waarde (bijvoorbeeld 85 °C als kamertemperatuur) langer dan 10 minuten;
- een buitentemperatuur die 2 uur lang 8 K of meer afwijkt van de buitensensor van de pomp zelf (zon op de sensor?).

De extra kamersensoren worden meegecontroleerd. Een probleem verdwijnt vanzelf als de sensor weer klopt. De waakhond (`binary_sensor.slimme_wp_sensorprobleem`) bestaat daarnaast nog steeds.

### Meldingen op je telefoon

Kies bij *Extra's → Meldingen naar je telefoon* één of meer `notify`-diensten (bijvoorbeeld de Home Assistant-app). Je krijgt dan een bericht bij:

- vorstbeveiliging die de pomp moest inschakelen;
- ijsvorming (met de reden, in gewone taal);
- **een kamer die te lang te koud blijft** (`Melding Kamer Te Koud Na`, standaard 3 uur, en `Melding Kamer Te Koud Marge`, standaard 1,5 °C onder het doel; niet in zomermodus of tijdens ontdooien, en bij afwezigheid geldt het afwezig-setpoint als doel);
- sensorproblemen (hoogstens eens per dag per probleem);
- het weekrapport (zie hieronder).

De berichten volgen de taal van Home Assistant (Nederlands of Engels). Zonder gekozen dienst blijven de meldingen in Home Assistant zelf zoals voorheen.

### Weekrapport

Elke maandagochtend (vanaf 08:00) maakt de integratie een overzicht van de laatste 7 dagen: verbruik, kosten, COP, kWh per graaddag, draaitijd, ontdooicycli en het percentage van de tijd dat de kamer binnen de comfortband bleef. Het staat in `sensor.slimme_wp_weekrapport` (waarde: kWh, tekst in het attribuut `rapport`), op het dashboard onder *Kosten & analyse*, en wordt als melding gestuurd als je een dienst hebt gekozen. Het versturen zet je uit met `switch.slimme_wp_weekrapport_actief` (die bestaat zodra je een meldingsdienst hebt gekozen).

### Exporteren en importeren

Voor een nieuwe installatie, een reservekopie of om je instellingen te delen:

- `slimme_warmtepomp.exporteer` schrijft alle instellingen, schakelaars en (optioneel) wat de regeling geleerd heeft naar `slimme_warmtepomp_export.json` in je configuratiemap, en geeft ze ook als antwoord terug. Je kiest apart:
  - `pompkennis` (standaard aan): de frequentietabel en het ontdooigedrag. Dat hoort bij de pomp en is bruikbaar voor iemand met dezelfde pomp.
  - `huiskennis` (standaard uit): het huismodel (afkoeltijd, vloer), de avondcorrectie, de stooklijn en de statistieken. Dat hoort bij jouw huis; in een ander huis zou het weken verkeerd regelen tot het is afgeleerd. Zet dit alleen aan voor een back-up van je eigen installatie.
- `slimme_warmtepomp.importeer` leest dat bestand (of de meegegeven `data`) en past alles toe, met dezelfde twee keuzes. Waarden worden binnen de toegestane grenzen gehouden; wat niet kon, staat in het antwoord. Wat niet in de export zit, wordt niet aangeraakt: een export met alleen pompkennis laat je eigen huismodel dus staan.

De acties `reset_model`, `exporteer` en `importeer` mogen alleen worden aangeroepen door beheerders (en door automatiseringen en scripts zonder gebruiker). Een gebruiker zonder beheerdersrechten, bijvoorbeeld op een gedeelde tablet, kan het geleerde model dus niet wissen.

Je sensor-koppelingen zitten er bewust niet in: die horen bij jouw installatie.

### Talen

Het is volledig tweetalig: Nederlands en Engels (voor elke andere taal van Home Assistant). Dat geldt voor de wizard, de Reparaties, de meldingen, de diensten, het dashboard en de **weergavenamen** van de entiteiten (*Slimme WP Setpoint Dag* of *Smart HP Setpoint Day*). De entiteit-ID's blijven in alle talen gelijk (`number.slimme_wp_setpoint_dag`), dus automatiseringen en dashboards werken hetzelfde. Een naam die je zelf in Home Assistant hebt aangepast blijft zoals jij hem gezet hebt.

## Aanbevolen instelling voor "vloer warm om 21:00"

| Instelling | Waarde |
|---|---|
| Bedtijd | 21:00 |
| Setpoint Dag / Nacht | bijv. 21,0 / 20,4 (nacht vanaf 23:00) |
| Tolerantie Te Koud | 0,2-0,3 °C (lager = strikter, maar duurder) |
| Voorkeur Stille Uren | 1-2 |
| Max Opslag Stille Uren | 1,5 °C |

Controleer na een paar dagen de sensoren *Modelvertrouwen*, *Voorspelde Kamer 1u Na Bedtijd* en *Avond Correctie*, en de attributen van *Berekend Setpoint* (o.a. `plan_reden`, geleerde tijdconstanten).

## Optionele extra functies (v2.1)

Alles hieronder is optioneel: koppel je de sensor niet, dan bestaan de bijbehorende entiteiten niet.

- **Raam/deur open** (`open_sensors`): na `raam_vertraging` minuten (standaard 5) stopt de verwarming (uitlopen, reden `raam_open`). Tijdens open ramen leert het model niet, zodat de huismeting niet vervuild raakt. Bij echte nood (kamer onder minimum) wordt toch verwarmd. Entiteit: `binary_sensor.slimme_wp_raam_open`.
- **Aanwezigheid / vakantie** (`presence_entities`, `holiday_entity`, `return_time_entity`): is iedereen weg (of staat vakantie aan) langer dan `afwezig_vertraging`, dan geldt `afwezig_setpoint`. Met een terugkomsttijd (input_datetime) verwarmt de planner op tijd voor; een handmatige keuze wint altijd. Entiteit: `binary_sensor.slimme_wp_afwezig`.
- **Netimport-limiet** (`grid_power_sensor`, `netimport_limiet` in W, 0 = uit): blijft de import 5 minuten boven de limiet, dan wordt de warmtepomp tijdelijk niet extra belast (max. 45 min, daarna 15 min pauze, vrijgave onder 80 % van de limiet). Piekjes zoals koken worden genegeerd. Entiteit: `binary_sensor.slimme_wp_netlimiet`.
- **COP en starts per dag**: `sensor.slimme_wp_cop_vandaag`, `..._cop_gisteren`, `..._starts_vandaag`, `..._starts_gisteren`. Veel starts per dag betekent korte-cycli; dat kun je met minimale draaitijd verbeteren.
- **Geleerde stooklijn**: attribuut `geleerde_stooklijn` (aanvoertemperatuur bij -5/0/5/10/15 °C buiten), alleen zichtbaar als het model betrouwbaar is.

## Zacht draaien (laag compressortoerental)

De frequentie van de pomp kan niet worden aangestuurd, maar de integratie leert per verschil tussen setpoint en retour welke frequentie de pomp draait (`frequentie_tabel`). De tabel loopt van de **minimale** tot de **maximale** frequentie van jouw pomp (instellingen *Pomp Minimale/Maximale Frequentie*; staan ze op 0, dan leert de integratie het bereik zelf). Zodra de maximale frequentie bereikt is, stopt de tabel: bij +5 K = 70 Hz komt er geen +6 K, +9 K meer bij, want een groter verschil geeft toch niet meer Hz. Tussenliggende verschillen worden ingevuld (`frequentie_tabel_bron`: *gemeten*, *interpolatie* of, zolang het maximum nog niet gezien is, *schatting*); `verschil_voor_max_frequentie` zegt vanaf welk verschil de pomp op vol vermogen draait. Met `max_freq_dag` en `max_freq_stil` (Hz, 0 = uit) bepaal je hoe hard de pomp mag gaan. Daaruit volgt een maximaal verschil; het setpoint komt dan nooit hoger dan retour + dat verschil. Daarmee kan de pomp overdag kort hard draaien om de retour op te laden (bijvoorbeeld naar 28-29 °C) en daarna met het kleine verschil rustig laag blijven draaien (zie *Zacht draaien*), terwijl hij in de stille uren onder zijn lagere grens blijft.

## Frequentiegrens (dag en stille uren)

De frequentie van de pomp kan niet worden aangestuurd, maar de integratie leert per verschil tussen setpoint en retour welke frequentie de pomp draait (`frequentie_tabel`, bijvoorbeeld +1 K = 30 Hz, +3 K = 50 Hz, +5 K = 80 Hz). Met `max_freq_dag` en `max_freq_stil` (Hz, 0 = uit) bepaal je hoe hard de pomp mag gaan. Daaruit volgt een maximaal verschil; het setpoint komt dan nooit hoger dan retour + dat verschil. Daarmee kan de pomp overdag kort hard draaien om de retour op te laden (bijvoorbeeld naar 28-29 °C) en daarna met het kleine verschil rustig laag blijven draaien (zie *Zacht draaien*), terwijl hij in de stille uren onder zijn lagere grens blijft.

- De grens verhoogt of verlaagt de instelling in de pomp zelf niet. Staat daar een harde grens (bijvoorbeeld 50 Hz), dan leert de integratie ook niets boven die frequentie. Verhoog hem in het bedienpaneel stapsgewijs.
- De grens beperkt alleen het extra opwarmen: het setpoint dat het huismodel nodig heeft om de temperatuur vast te houden blijft behouden. Bij nood (kamer ruim onder setpoint of onder het minimum) wordt de grens genegeerd.
- Zolang er te weinig gegevens zijn, doet de grens niets. De planner houdt rekening met de grens bij het kiezen van het voorverwarmmoment.
- Zichtbaar via `binary_sensor.slimme_wp_frequentiegrens_actief`.

## Ontdooien leren en buitentemperatuur

- De regeling leert uit de ontdooicycli hoe lang ontdooien duurt, hoe vaak het gebeurt en hoe lang het water daarna nodig heeft om weer stabiel te worden (verschil aanvoer-retour terug binnen 25 % van daarvoor). Na minimaal 3 metingen vervangt de geleerde wachttijd (1,25 x herstel + 0,5 min, tussen 1 en 10 min) de instelling `ontdooi_wachttijd` (standaard 3 min). Tijdens die wachttijd wordt geen COP berekend en leert het huismodel niet. Zichtbaar als attributen `ontdooien` (aantal, duur, interval, herstel) en `ontdooi_wachttijd_min` van `sensor.slimme_wp_setpoint`.
- **Buitentemperatuur:** de verplichte buitensensor stuurt stooklijn, zomermodus en het huismodel. Gebruik daar een echte buitentemperatuur (weerstation, Buienradar of een sensor in de schaduw), niet de sensor op het rooster van de warmtepomp: die bevriest en koelt af door de verdamper. Is de gekozen buitensensor niet beschikbaar, dan gebruikt de integratie de huidige temperatuur van de weerentiteit. De sensor van de pomp zelf kun je optioneel koppelen bij *Buitentemperatuur van de warmtepomp zelf*; die wordt alleen getoond en gebruikt om te leren bij welke temperatuur de pomp ontdooit (`buiten_verschil_unit` en `unit_buiten_temp`).

### Vloersensor controleren

`sensor.slimme_wp_vloer_bron` toont waar de regeling de vloertemperatuur vandaan haalt (`vloersensor` of `retour`), `sensor.slimme_wp_vloer_gemeten` de ruwe gemeten waarde. `sensor.slimme_wp_vloer_geschat` volgt die waarde, maar zakt langzaam weg als de pomp uit staat of tapwater maakt, omdat de leiding dan niet de vloer meet.

## Verbruik, kosten en graaddagen

De integratie houdt zelf per dag, week, maand en jaar bij wat de pomp verbruikt en kost, zonder helpers of YAML-packages:

- **Graaddagen** (`sensor.slimme_wp_graaddagen_dag/week/maand`): hoeveel kouder het was dan de referentietemperatuur (`number.slimme_wp_graaddag_basis`, standaard 18 °C), gebaseerd op de buitentemperatuur van de integratie (niet de sensor van de pomp).
- **kWh per graaddag** (`sensor.slimme_wp_kwh_per_graaddag` en `…_week`): verbruik gedeeld door graaddagen, vergelijkbaar tussen koude en milde dagen. Pas vanaf 0,5 graaddag per dag en 1 per week. De lopende waarde van vandaag verandert de hele dag; `sensor.slimme_wp_kwh_per_graaddag_gisteren` (en `sensor.slimme_wp_cop_gisteren`) is de vaste eindwaarde van gisteren en heeft `state_class: measurement`, dus daar kun je een statistiekgrafiek per dag van maken (elke balk loopt dan één dag achter).
- **Verbruik en kosten** (`sensor.slimme_wp_verbruik_vandaag/week/maand`, `sensor.slimme_wp_kosten_vandaag/week/maand/jaar`): standaard met de vaste prijs `number.slimme_wp_vaste_stroomprijs` (0,23 €/kWh). Zet `switch.slimme_wp_kosten_vaste_prijs` uit om met de prijs van de gekoppelde stroomprijssensor op dat moment te rekenen (dynamisch contract).
- **Draaitijd** vandaag en per start, en het aantal **ontdooicycli** vandaag en in 7 dagen.
- **Slimme regeling aan tegenover uit:** `sensor.slimme_wp_kwh_graaddag_regeling` en `…_schaduw` zijn het gemiddelde kWh per graaddag van de laatste 28 dagen waarop de regeling meer dan de helft van de tijd aan stond, tegenover de dagen waarop hij uit stond. Het aantal dagen zit in de attributen van de sensor `sensor.slimme_wp_setpoint` (`dagen_regeling`, `dagen_schaduw`). Pas bruikbaar na een aantal dagen van elk.

Alles wordt bewaard na een herstart. Het verbruik komt uit dezelfde meting als de energiesensoren (compressor en ventilator, niet de circulatiepomp).

## Vloer als maatstaf (met vloersensor)

Met een echte vloersensor weet de regeling hoeveel warmte de vloer heeft ten opzichte van wat nodig is om de woonkamer op het doel te houden (`sensor.slimme_wp_vloer_warmtetekort`). Is de vloer te koud, dan start de tekort-boost; is de vloer vol, dan stopt de boost en blijft de pomp op laag toerental, ook als de kamer nog even achterloopt. Het doel is steeds de woonkamertemperatuur; de vloer bepaalt hoe hard er gestookt moet worden. "Vol" wordt alleen geloofd als de kamer ook echt reageert (het doel binnen ongeveer 3 uur haalt); klopt het geleerde model niet, dan blijft de boost doorgaan.

## Gedeeltelijk opnieuw aanleren

Zitten er fouten in wat de regeling geleerd heeft (bijvoorbeeld na een nieuwe sensor of veel wijzigingen), dan hoef je niet alles weg te gooien. Stel met `Opnieuw Aanleren Percentage` in hoeveel opnieuw geleerd moet worden (standaard 50%) en druk op `Opnieuw Aanleren Starten`. Dat percentage van het huis- en vloermodel, de avondcorrectie, de stooklijncorrectie en de bijsturing wordt vergeten; de rest blijft. Het model vertrouwt daarna minder op oude gegevens en past zich sneller aan. 100% is een volledige reset, net als de actie `slimme_warmtepomp.reset_model` (met optioneel `percentage`). De frequentietabel, ontdooi- en prijsleren blijven altijd behouden.

## De stooklijn leert zelf bij

Blijft de kamer structureel te koud (of te warm) buiten de tolerantie, gemiddeld over enkele uren, dan schuift de regeling de geleerde stooklijn zelf op voor die buitentemperatuur, in blokken van 3 °C met vloeiende overgang. Geplande dips (prijssturing, uitlopen) binnen de tolerantie tellen niet mee. Zo begint de regeling elke dag op het juiste niveau en zijn er geen extra correcties nodig. Zichtbaar als `sensor.slimme_wp_stooklijn_correctie`, bewaard bij een herstart en gewist bij "model resetten". Er wordt niet geleerd bij een open raam, afwezigheid, handmatig overschrijven, ontdooien of als leren uit staat.

## Zelfcorrectie bij een aanhoudend tekort

Blijft de kamer onder het doel terwijl het setpoint al een tijd hetzelfde is, dan corrigeert de regeling dat zelf: de bijsturing groeit sneller (1 °C per uur per graad tekort, bereik tot +6 °C) zolang de kamer niet al vanzelf opwarmt. Bij te warm gaat het terugdraaien ook sneller. De correctie wordt bewaard bij een herstart. De frequentiegrens (dag en stille uren) blijft gelden: de pomp gaat stapsgewijs hoger, niet in één keer naar maximaal toerental.

## Minimaal setpoint bij verwarmen

Heeft jouw vloer water van 30 °C of meer nodig, maar kiest het geleerde model lagere waarden (en blijft de kamer daardoor te koud), zet dan `Minimaal Setpoint Bij Verwarmen` op bijvoorbeeld 31 (0 = uit). Zolang de kamer onder het doel zit, wordt het setpoint minstens zo hoog. Het setpoint loopt mee met de retour plus het toegestane frequentieverschil, dus de pomp springt niet in één keer naar maximaal toerental. Daarna blijft de pomp op laag toerental aan. Uitlopen (te warm, dure stroom, open raam) gaat voor.

## Tekort-boost (kamer blijft te koud)

Blijft de kamer langer dan de wachttijd te koud, dan wacht de regeling niet op de trage bijsturing maar pakt het krachtig aan:

1. **Boost:** het setpoint gaat net zoveel boven de retour dat de compressor naar de boost-frequentie (standaard 50 Hz) draait, en volgt de stijgende retour. Zo loopt de retour snel op. Met een vloersensor en geleerd model is het eindpunt berekend: de boost stopt als de vloer genoeg warmte heeft (maximaal de maximale watertemperatuur van de pomp). Zonder vloersensor geldt het vaste doel (standaard 30 °C).
2. **Aanhouden:** is het doel bereikt (vloer vol, of zonder vloersensor de doel-retour), dan blijft de pomp op het laagste toerental (bijv. 30 Hz) draaien zodat de temperatuur niet verder oploopt. Zodra de kamer weer op temperatuur is, neemt de gewone regeling het over.
3. **Pauze:** daarna wacht de regeling minstens de pauzetijd voor een volgende boost, om niet steeds te starten.

Prijssturing en geplande stilstand worden overruled zolang er een tekort is. Niet tijdens zomermodus, open ramen of de netlimiet. In de stille uren is het tekort twee keer zo groot nodig. In de stille uren geldt ook de maximale frequentie voor stille uren. Alle waarden zijn number-boxen (`Boost Bij Tekort`, `Boost Wachttijd`, `Boost Doel Retourtemperatuur`, `Boost Frequentie`, `Boost Pauze`), met schakelaar `Tekort Boost Actief` en sensor `binary_sensor.slimme_wp_tekort_boost`.

## Vorstbeveiliging

Bij vorst mag de pomp niet volledig stilvallen (water in leidingen en buitenunit kan bevriezen). De vorstbeveiliging houdt de pomp aan en draaiend op het laagste setpoint:

- **Buiten:** onder `number.slimme_wp_vorst_buiten` (standaard 3 °C). Hij laat pas 15 minuten nadat het weer warmer is los, zodat de pomp niet gaat pendelen.
- **Water:** als de retour 5 minuten onder `number.slimme_wp_vorst_retour` (standaard 8 °C) blijft; hij laat los boven die grens + 1 K.
- **Effect:** de pomp wordt niet uitgezet, ook niet bij thermostaat uit, zomermodus of uitlopen. Staat hij uit, dan gaat hij aan. Het setpoint is `number.slimme_wp_min_setpoint` (standaard 20 °C).
- **Melding en status:** een melding in Home Assistant als de beveiliging de pomp moest inschakelen, en `binary_sensor.slimme_wp_vorstbeveiliging`.
- **Uitzetten:** `switch.slimme_wp_vorstbeveiliging_actief`. In schaduwmodus (regeling niet actief) wordt niets aangestuurd.

### Nooit uitzetten rond een ontdooi

De regeling zet de schakelaar van de pomp niet uit tijdens een ontdooicyclus, kort erna, of kort ervoor: dan blijft er ijs op de verdamper zitten en kan de pomp vastlopen. In plaats daarvan blijft de pomp circuleren op het laagste setpoint en wordt hij pas uitgezet als dat veilig is (reden `wacht_ontdooien`). Dit geldt voor thermostaat uit, zomermodus en uitlopen. Het uitstel geldt ook bij een ijsmelding, en in de laatste `number.slimme_wp_ontdooi_vooraf` minuten (standaard 8) voor de verwachte ontdooi (nadat 3 ontdooicycli zijn geleerd).

## Voorspelling van ontdooien en ijsvorming

- **Voorspelling:** na 3 gemeten ontdooicycli toont `sensor.slimme_wp_volgende_ontdooi` hoeveel minuten het naar verwachting duurt tot de volgende ontdooicyclus (negatief = te laat). De interval volgt de recente cycli.
- **Ijsvorming:** direct na elke ontdooicyclus meet de regeling de COP van de schone verdamper. Daarmee vergelijkt hij de COP tussen de cycli. Hij waarschuwt (`sensor.slimme_wp_ijsvorming` = ok / let_op / ijs, `binary_sensor.slimme_wp_ijsvorming_alarm`) bij:
  - `cop_zakt`: COP onder 70 % van het niveau na het ontdooien;
  - `herstelt_niet`: de COP na het ontdooien zelf is meer dan 20 % lager dan lange tijd geleden;
  - `vaker`: ontdooien komt steeds sneller achter elkaar (interval onder 60 % van normaal);
  - `ontdooit_te_laat`: geen ontdooicyclus terwijl het koud is en de pomp al langer dan 2,2 keer het normale interval draait;
  - `pomp_sensor_koud`: de buitensensor van de pomp is meer dan 4 K kouder (t.o.v. de echte buitentemperatuur) dan direct na het ontdooien (alleen als die sensor is gekoppeld);
  - `ontdooi_zwak`: de coil-temperatuur stijgt tijdens een ontdooi nauwelijks (piek onder 15 °C, of onder de helft van normaal). Eén zwakke ontdooi = `let_op`, twee achter elkaar = `ijs` (alleen met coil-sensor);
  - `coil_koud`: de coil is vlak voor het ontdooien kouder dan −12 °C (veel ijs; alleen met coil-sensor);
  - `kritiek`: COP onder 1,6 gedurende 15 minuten terwijl de compressor draait.

### Coil-sensor (optioneel, aanbevolen)

Koppel in de opties de coil-/verdampertemperatuur van de pomp (bij Tuya vaak `pg_temp`). Die springt tijdens een ontdooi met tientallen graden en is daarmee een snellere ontdooi-detectie dan de watertemperaturen. De piek zegt of de ontdooi het ijs echt wegsmelt: gezond 25–45 °C, ineffectief 0–12 °C (`sensor.slimme_wp_ontdooipiek`). Uit echte data: met een te korte ontdooitijd (2 min) en te lage eindtemperatuur (8 °C) bleef de piek op 0,6–3 °C en vroor de pomp binnen uren dicht. De regeling verandert de ontdooi-instellingen van de pomp nooit zelf; ze waarschuwt alleen.
  Eén reden geeft `let_op`, twee of `kritiek` geeft `ijs`. Bij `ijs` verschijnt (hoogstens elke 12 uur) een melding in Home Assistant. De regeling kan de ontdooi-instellingen van de pomp niet zelf aanpassen: controleer interval, starttemperatuur en maximale ontdooitijd in het bedienpaneel.
- De regeling leert dit relatief aan jouw installatie, er zijn geen vaste natuurkundige drempels, behalve de genoemde percentages. Pas na een paar ontdooicycli is er een referentie.

## Pomp-profiel (andere warmtepomp?)

De regeling is niet aan één merk gebonden. De eigenschappen van de pomp staan als instellingen (categorie *Configuratie*) en hoef je meestal niet aan te raken:

| Instelling | Standaard | Wat het doet |
|---|---|---|
| Pomp Minimale Frequentie | 0 = leren | Laagste frequentie waarop de compressor draait. Begrenst de frequentietabel naar onderen. |
| Pomp Maximale Frequentie | 0 = leren | Hoogste frequentie. De tabel stopt zodra deze bereikt is. Leer je het bereik liever niet automatisch, vul dan bijvoorbeeld 70 in. |
| Pomp Startverschil | 2,8 K | Hoeveel het setpoint boven de watertemperatuur moet liggen om de compressor te starten (Alsavo/Midea: ±2,5 K). |
| Pomp Stopverschil | 3,0 K | Hoeveel het setpoint onder de watertemperatuur moet liggen om hem te laten stoppen. |
| Pomp Minimaal Vermogen Bij Draaien | 250 W | Alleen gebruikt zonder frequentiesensor: boven dit vermogen telt de pomp als "draait". |
| Glycol Percentage | 0 % | Corrigeert de thermische vermogensberekening (en dus de COP) voor water met glycol: ongeveer 0,3 % minder per % glycol. |

Op de sensor *Setpoint* staan `pomp_min_frequentie`, `pomp_max_frequentie` en `verschil_voor_max_frequentie`, zodat je ziet wat de integratie van jouw pomp gebruikt.

## Wat doet welke sensor, en wanneer?

| Invoer | Wat de regeling ermee doet |
|---|---|
| Binnentemperatuur (woonkamer) | **Het doel.** Alles wordt gestuurd om deze temperatuur op het dag-/nachtsetpoint te krijgen. Ook de snelheid waarmee ze verandert wordt gebruikt (niet harder duwen als de kamer al stijgt). |
| Vloertemperatuur | De vloer is het reservoir: het model leert hoe snel de vloer warmte afgeeft en hoe warm hij moet zijn. Met een warme vloer wordt niet meer geduwd (de warmte is onderweg); met een koude vloer en een koude kamer start de boost. Zonder vloersensor wordt de vloer geschat uit de retour. |
| Retour (en aanvoer) | In *retour*-modus is het setpoint de gewenste retour/vloertemperatuur. Het verschil setpoint - retour bepaalt de frequentie van de pomp (frequentietabel). Aanvoer minus retour geeft (met het debiet) het thermisch vermogen en de COP. |
| Buitentemperatuur + weersverwachting | Stooklijn en planning: koude uren worden vooraf verwarmd, milde uren worden benut. Zonder uurlijkse verwachting valt de integratie terug op een verwachting per halve dag of per dag. |
| Compressorfrequentie | Bepaalt of de pomp draait, voedt de frequentietabel en de begrenzing (maximale Hz dag/stil). |
| Vermogen / spanning+stroom | Verbruik, kosten en COP. Zonder frequentiesensor ook de detectie of de pomp draait. |
| Coil-sensor (optioneel) | Ontdooipiek en kwaliteit van het ontdooien, ijsvormingswaarschuwing. |
| Stroomprijs | Duur: uitlopen. Goedkoop: voorverwarmen. |
| Zonnepanelen (+ net) | Overschot = panelen boven de drempel en het huis haalt (bijna) niets van het net. Dan voorverwarmen, extra setpoint (*Zonnepanelen Boost*) of tapwater. |
| Raam/deur, aanwezigheid | Tijdelijk uitlopen resp. het afwezig-setpoint. |

**Stooklijn aanpassen.** Er zijn drie lagen, van grof naar fijn:
1. *Basis Temperatuur*, *Setpoint Offset* en *Stooklijn Helling*: de handmatige stooklijn, waarop de regeling terugvalt zolang het model nog leert. Het geleerde vloermodel neemt het gaandeweg over.
2. *Stooklijn Correctie Bij -5 / 5 / 15 °C* (v2.17): drie eigen correcties in graden die over de hele stooklijn (geleerd en handmatig) worden opgeteld, met lineaire overgang ertussen. Handig als het bij één weertype structureel te koud of te warm is. De regeling bewaakt de kamertemperatuur echter zelf: slaat een correctie door, dan leert de automatische correctie (`stooklijn_correctie`) dat deels terug. Wil je een correctie vast laten staan, zet dan *Leren* uit.
3. De automatische correctie per buitentemperatuur (`stooklijn_correctie`), die de integratie zelf bijhoudt.

Daarnaast begrenzen *Laagste Setpoint Warmtepomp* en *Max Aanvoertemperatuur* het setpoint, en *Minimaal Setpoint Bij Verwarmen* zet een ondergrens zolang de kamer te koud is.

## Kant-en-klaar dashboard (v2.17.0)

De integratie levert een complete dashboard mee. Je hoeft niets te kopiëren: het wordt uit de entiteiten opgebouwd die jouw installatie heeft, dus het past zich aan jouw sensoren en optionele onderdelen aan en groeit bij elke update vanzelf mee.

1. Herstart Home Assistant na het installeren of bijwerken.
2. *Instellingen → Dashboards → Dashboard toevoegen → Community-dashboards → Slimme Warmtepomp* (vereist Home Assistant 2026.5 of nieuwer).
3. Klaar. Wil je het in een bestaand dashboard? Open de raw-configuratie en zet erin:

```yaml
strategy:
  type: custom:slimme-warmtepomp
```

Tabbladen: **Overzicht** (status, regelingschakelaars, wat de regeling nu doet, rendement, verloop), **Leren** (modelvertrouwen, geleerde tabellen: frequentie per verschil, verwacht setpoint, vloer en setpoint per buitentemperatuur, stooklijn), **Instellingen** (alle instellingen, gegroepeerd; optionele groepen alleen als ze bestaan), **Warmtepomp** (jouw eigen sensoren: aanvoer, retour, frequentie, vermogen, flow, coil en grafieken) en **Kosten & analyse**.

- Het dashboard gaat uit van de standaard entiteit-ID's van de integratie (`sensor.slimme_wp_setpoint`, `climate.slimme_wp_thermostaat`, enz.). Hernoem je een van die entiteiten, dan verdwijnt de bijbehorende kaart zonder foutmelding; zet de ID dan terug.
- De grafieken gebruiken *mini-graph-card* als je die via HACS hebt, anders de ingebouwde geschiedenisgrafiek.
- De geschiedenisgrafiek *Slimme regeling aan/uit (30 dagen)* toont hoogstens wat de recorder bewaart (standaard 10 dagen). Zet `purge_keep_days: 30` onder `recorder:` in `configuration.yaml` voor de volle 30 dagen.
- Een nieuwe instelling die ooit aan de integratie wordt toegevoegd, verschijnt automatisch onder *Overig*.
- Verschijnt *Slimme Warmtepomp* niet in de lijst? Voeg het bestand dan handmatig toe als resource (*Dashboards → ⋮ → Bronnen → Resource toevoegen*): URL `/slimme_warmtepomp_frontend/slimme-warmtepomp-strategy.js`, type *JavaScript-module*. Het log vermeldt een waarschuwing als de integratie het bestand niet zelf kon laden.
- Wil je het dashboard aanpassen? Kopieer het via *Dashboard bewerken → ⋮ → Controle overnemen* naar een gewoon dashboard; daarna is het van jou en wordt het niet meer automatisch bijgewerkt.

## Entiteiten

- `climate.slimme_wp_thermostaat`: dag/nacht volgt het schema. Handmatig instellen blijft actief tot de volgende dag/nacht-wissel.
- `sensor.slimme_wp_setpoint`: laatst ingestelde watertemperatuur, met veel diagnose in de attributen.
- Overige sensoren: reden van de laatste beslissing, plan, modelvertrouwen, geleerde afkoeltijden, geschatte vloertemperatuur, thermische/elektrische energie (kWh, geschikt voor het energiedashboard), gemiddelde COP.
- Schakelaars om onderdelen uit te zetten: *Regeling*, *Leren*, *Voorverwarmen*, *Prijssturing*, *Tapwatersturing*.
- **Schaduwmodus:** staat *Regeling Actief* uit, dan wordt alles nog steeds berekend en getoond (setpoint, plan, leren), maar er gaat niets naar de warmtepomp of de schakelaar.
- Thermostaatstatus: *Verwarmen* (compressor draait), *Circuleren* (pomp aan, compressor staat stil), *Stand-by* (de regeling heeft de pomp uitgezet), *Uit*.
- Dienst `slimme_warmtepomp.reset_model` wist het geleerde model; `exporteer` en `importeer` zie *Exporteren en importeren*.

## Upgraden van v1

Alle bestaande entiteiten behouden hun id en unique id, instellingen blijven bewaard. Veranderingen:

- Het dag/nacht-schema gebruikte de **UTC-tijd**; het volgt nu de lokale tijd (in Nederland liep het 1-2 uur achter).
- `Starttijd Dag` en `Eindtijd Dag` deden niets en zijn verwijderd.
- `Waakhond Marge`, `Minimale Draaitijd`, `Bivalente Temperatuur` en `Zonnepanelen Boost` worden nu echt gebruikt (in v1 waren het alleen invoervelden).
- Setpoints worden naar `number` **en** `input_number` correct geschreven en alleen als de waarde verandert.
- Bij ontbrekende sensoren houdt de regeling de laatste stand vast in plaats van met verzonnen waarden (20 °C binnen, 5 °C buiten) te rekenen.
- Zonder `control_mode` in de configuratie werd altijd op retour gestuurd; dit is nu een keuzeveld.

## Beperkingen

- Het model is een twee-knoops model (vloer + kamer) met retour- of vloertemperatuur als vloerproxy. Bij een zeer zware dekvloer met koude avonden kan de regeling doorschieten; zet dan `Tolerantie Te Warm` lager of gebruik een echte vloersensor.
- De prijsvoorspelling wordt herkend aan de vorm van de attributen; controleer in de attributen van *Berekend Setpoint* of er een voorspelling wordt gebruikt.
- Getest met een gesimuleerd huis (zie `tests/`) en met een nagebootste Home Assistant-omgeving; nog niet in een echte installatie.

## Licentie

MIT, zie [LICENSE](LICENSE).

## Tests

```
pip install pytest
pytest              # ca. 2 minuten; de simulatie draait weken regeltijd
```

### Frequentietabel leert alleen bij rust (v2.12.0)
De tabel "frequentie per verschil" leert alleen nog als frequentie én verschil (setpoint − retour) de laatste ~8 minuten stabiel waren. Overgangen (bijv. 45 Hz direct na een boost, terwijl de compressor nog terugloopt) worden dus niet meer geleerd.

### Onder de comfortband nooit uitlopen (v2.12.1)
De planner mag alleen uitlopen (compressor uit) zolang de kamer binnen de comfortband zit (setpoint − tolerantie laag). Zit de kamer er al onder, dan blijft de pomp verwarmen, ook als het model denkt dat de vloer warm genoeg is. De stooklijn-correctie leert daarnaast sneller bij (middeling 4 u i.p.v. 6 u, hogere leersnelheid).

### Boost stopt als de vloer vol is (v2.12.2)
Tijdens "tekort aanhouden" stopt de pomp met extra warmte zodra de gemeten vloer minstens 0,5 K warmer is dan het model nodig vindt en de kamer reageert. Voorheen bleef hij aanhouden tot de kamer op setpoint was, waardoor de vloer te veel warmte kreeg en de kamer tot 21,6 °C opliep.

### Haalbaar setpoint en frequentiebegrenzing (v2.12.3)
- Het geleerde setpoint mag niet meer door een te steile handmatige stooklijn worden vastgepind: ondergrens is nu stooklijn − 12 K (was − 6 K).
- De frequentiebegrenzing mag het huis-basisniveau maximaal 2 K boven "retour + toegestaan verschil" laten uitkomen. Een onhaalbaar setpoint (38 °C bij 0 °C buiten) hield de pomp daardoor op 70 Hz terwijl "frequentie begrensd" aan stond.
- Overdag begrenst de regeling op de efficiënte boost-frequentie (50 Hz) zolang de kamer binnen de comfortband zit; eronder mag het volledige bereik (max frequentie dag).

### Frequentie terugregelen en vloer/setpoint-tabel (v2.13.0)
- De pomp ramt zijn frequentie zelf op zolang het verschil setpoint − retour positief blijft. Staat hij boven de toegestane frequentie, dan verkleint de regeling het verschil met 0,15 K per Hz boven de grens (minimaal 0,3 K), zodat hij echt terugloopt.
- De frequentietabel is monotoon: een groter verschil toont nooit een lagere frequentie. Opnieuw aanleren wist (of verkleint) nu ook deze tabel.
- Nieuw attribuut `vloer_setpoint_tabel` (op sensor Setpoint): per buitentemperatuur de vloertemperatuur die de kamer op setpoint houdt en het bijbehorende setpoint naar de warmtepomp. Zichtbaar in dashboard v12.

### Frequentielimiet blijft bij klein tekort (v2.13.1)
De frequentielimiet (efficiënte boost-frequentie, standaard 50 Hz) wordt pas opgeheven als de kamer meer dan 0,8 K onder de comfortband zit (of onder de minimale kamertemperatuur). Een tekort van enkele tienden graad liep eerder door tot 70 Hz.

### Warme vloer: niet harder duwen (v2.13.2)
Is de gemeten vloer (bijna) op het niveau dat het model nodig heeft (tekort ≤ 1 K) en wordt de kamer niet kouder, dan blijft de frequentielimiet ook gelden als de kamer ver onder de band zit. De warmte van de vloer naar de kamer kost uren; harder stoken geeft later alleen overshoot. Onder de minimale kamertemperatuur vervalt de limiet altijd.

### Ontdooipiek werkt weer (v2.14.1)
De regeling meet elke 2 minuten, maar de coil-detectie zocht een stijging van 6 K binnen 100 s en zag daardoor nooit twee samples met een ontdooi ertussen. Sensor Ontdooipiek bleef leeg. Het zoekvenster is nu 150 s.

### Vloer niet te ver laten afkoelen (v2.13.3)
Is de kamer te warm omdat de vloer nog warmte afgeeft, dan liep de pomp eerder helemaal uit ("te warm"). De vloer koelde dan ver onder wat de kamer nodig heeft, en daarna moest hij hard opladen terwijl de kamer onder het setpoint zakte. Nu blijft de pomp zacht (minimale frequentie) doordraaien zolang de gemeten vloer meer dan 0,5 K onder het modelniveau zit en de kamer niet meer dan 1 K boven de bovengrens ligt. Zichtbaar als attribuut `vloer_aanhouden`.

### Tabel buiten / kamer / vloer / setpoint (v2.13.4)
Het attribuut `vloer_setpoint_tabel` toont per buitentemperatuur drie kamerdoelen (dagsetpoint −0,4 / ±0 / +0,6 K): de vloertemperatuur die de kamer daarop houdt en het bijbehorende setpoint naar de warmtepomp.

### Verwacht setpoint komende uren (v2.14.0)
Attribuut `verwacht_setpoint` (sensor Setpoint): voor nu en elke 2 uur tot 12 uur vooruit het kamerdoel, de benodigde vloertemperatuur en het basissetpoint, berekend met de weersvoorspelling en de zon en inclusief de geleerde stooklijn-correctie. Voorverwarmen en uitlopen van de planner komen daar nog bovenop.

### Coil per seconde en plan zichtbaar tijdens ontdooien (v2.15.0)
- Elke wijziging van de coil-sensor wordt tussen twee regelrondes bewaard (event-gedreven). De ontdooipiek is daardoor de echte hoogste waarde van de ontdooi, niet wat de 2-minuten-meting toevallig zag.
- Tijdens ontdooien (en tapwater) blijven Plan, Verwacht buiten, Kamer na bedtijd, Verwachte afkoeling enz. de laatst berekende waarde tonen in plaats van "onbekend".

### Tabel toont ook het berekende setpoint (v2.15.1)
In `vloer_setpoint_tabel` staat per kamerdoel naast `setpoint` (wat naar de pomp gaat, na de ondergrens "Laagste setpoint") nu ook `berekend`: wat de regeling zelf nodig vindt. Staat Laagste setpoint hoger dan het berekende setpoint, dan zie je dat meteen.

### Reviewpunten opgelost (v2.15.2)
- De coil-luisteraar draait nu als `@callback` in de hoofdlus, met een filter op alleen de coil-entiteit, en alleen als er een coil-sensor is ingesteld.
- Vorstbeveiliging werkt ook als de kamer- of buitensensor wegvalt (buitensensor of retour is genoeg).
- Thermostaat "Uit" zonder aan/uit-schakelaar zet het setpoint op het minimum in plaats van het laatste (hoge) setpoint te laten staan.
- Opgeslagen onderdelen worden los hersteld: één beschadigd onderdeel wist het geleerde huismodel niet meer.
- "Ontdooit te laat" telt de draaitijd van de compressor sinds de laatste ontdooi, niet de klokduur (geen valse melding na lange stilstand).
- Een tapwaterrun blijft na een herstart bekend, zodat de maximale looptijd nog geldt en de schakelaar weer uitgaat.
- In schaduwmodus komt geen valse melding "vorstbeveiliging heeft de pomp ingeschakeld" meer.

### Geplande uitloop vervangen door zacht doordraaien bij zeer koude vloer (v2.15.3)
Wil de planner uitlopen terwijl de kamer net op doel zit (hooguit 0,3 K erboven) en de gemeten vloer meer dan 1,5 K onder het modelniveau zit, dan blijft de pomp zacht doordraaien. Anders zakt de kamer straks door de koude vloer onder het setpoint en moet de pomp hard opladen. Bij prijs-/netlimiet-uitloop of raam open verandert er niets.

### Tweede review (v2.16.0)
- Na uitlopen start de setpointbegrenzing (max. 0,5 K per ronde) opnieuw vanaf het gemeten water, niet meer vanaf het setpoint van vóór het uitlopen. De pomp start daardoor sneller als de kamer te koud is.
- "Blijft leren" uit stopt alleen het leren; het geleerde model blijft in gebruik.
- De grote attributen van sensor Setpoint (±4 KB per ronde) worden niet meer in de recorder-database opgeslagen. Ze blijven live zichtbaar.
- Nieuw: "Diagnostiek downloaden" op de integratiepagina (instellingen, geleerd model, laatste beslissing).
- Een weerentiteit die geen uurlijkse voorspelling geeft, levert eenmalig een waarschuwing in het log op.

### Pomp-profiel en volledige frequentietabel (v2.17.0)
- Nieuw: pomp-profiel (min/max frequentie, start- en stopverschil, minimaal vermogen, glycol) zodat de integratie ook met andere warmtepompen werkt. Standaardwaarden gedragen zich als voorheen.
- De frequentietabel loopt van minimale tot maximale Hz, is aangevuld met interpolatie en stopt zodra het maximum bereikt is (geen +6 K, +9 K meer na +5 K = 70 Hz). Het gemeten maximum en minimum worden onthouden.
- Nieuw: *Stooklijn Correctie Bij -5 / 5 / 15 °C*.
- Zonne-overschot wordt met een netsensor alleen aangenomen als het huis niet importeert (zichtbaar als `pv_overschot` op de sensor Setpoint).
- Weersverwachting valt terug op twice_daily en daily als de weerentiteit geen uurlijkse verwachting geeft.
- Debug-logregel bij elke wijziging van reden, setpoint of schakelaar (zet `logger: custom_components.slimme_warmtepomp: debug`).
- Nieuw: kant-en-klaar dashboard als dashboard-strategie (zie *Kant-en-klaar dashboard*), samen met de sensor-attributen `invoer_sensoren` waarmee het jouw eigen sensoren vindt.
- CI: tests draaien bij elke push/pull request, een release wordt alleen gemaakt als de tests slagen; HACS- en hassfest-controles toegevoegd.

### Wizard, meerdere ruimtes, sensorcontrole, meldingen en Engels (v2.18.0)
- Nieuw: installatie in stappen (installatie → ruimte en buiten → pomp → aansturing → extra's) met voorstellen per sensor op eenheid en naam, een keuze voor de integratie van de pomp en het pomptype (*Alsavo/Tuya* of *Algemeen*). *Herconfigureren* gebruikt dezelfde wizard.
- Nieuw: meerdere kamersensoren (hoofdruimte stuurt en extra ruimtes bewaken een minimum, of gemiddelde of koudste) en een willekeurig aantal doorstromingssensoren. Bestaande instellingen worden automatisch omgezet.
- Nieuw: sensorcontrole via *Reparaties*, meldingen naar je telefoon (vorst, ijs, te koude kamer, sensorproblemen), een weekrapport, en de diensten `exporteer` en `importeer` voor instellingen en geleerde gegevens.
- Nieuw: volledig Engelse versie (README.en.md, wizard, meldingen, diensten, dashboard en entiteitnamen volgen de taal van Home Assistant; de entiteit-ID's blijven gelijk).
- Het dashboard toont de ruimtes, alle doorstromingssensoren en het weekrapport.

### Reviewpunten opgelost (v2.18.1)
- Schaduwmodus (*Regeling Actief* uit) wordt nu ook gerespecteerd als de kamersensor wegvalt tijdens vorst; eerder zette de integratie dan toch de pomp aan.
- Valt de hoofdsensor van de woonkamer weg, dan houdt de regeling de laatste stand vast in plaats van op het gemiddelde van de extra ruimtes te gaan sturen.
- Een te koude bewaakte ruimte telt als extra warmtevraag en niet meer als "te koude woonkamer" voor het geleerde model, de avondcorrectie, de stooklijncorrectie en het voorspellen.
- Geen valse melding "sensor wordt niet bijgewerkt" meer voor de compressorfrequentie en voor de pompsensoren terwijl de pomp stilstaat. De extra kamersensoren zitten nu in de sensorcontrole en het getal in de melding over een onwaarschijnlijke waarde is afgerond.
- De status *Slimme WP Vorstbeveiliging Bezig* en de schakelaar *Slimme WP Vorstbeveiliging Actief* hebben niet meer dezelfde naam (de entiteit-ID's blijven gelijk).
- Export en import: *pompkennis* en *huiskennis* los te kiezen; het huismodel gaat standaard niet meer mee.
- *Volgende ontdooicyclus* telt in draaitijd van de compressor (na lange stilstand niet meer "199 minuten te laat"), en het ontdooi-interval wordt ook in draaitijd geleerd.
- Het tijdstip van de laatst verzonden melding wordt bewaard, zodat een herstart tijdens vorst of een sensorprobleem de melding niet opnieuw stuurt.
- Geen melding "woonkamer te koud" meer terwijl een raam of deur openstaat.
- `async_migrate_entry` weigert een configuratie die door een nieuwere versie is opgeslagen.
- De release wacht nu ook op hassfest en de HACS-controle.
- Bewust niet veranderd: de presetnamen *Dag*, *Nacht* en *Handmatig* blijven Nederlands (ook voor Engelstalige gebruikers). Hassfest accepteert alleen kleine letters in vertaalsleutels; andere namen zouden automatiseringen breken die deze presets gebruiken.

### Reviewpunten opgelost (v2.18.2)
- Tapwater: een run die zijn doel niet haalt (bijvoorbeeld legionella 60 °C met een boiler die 55 °C haalt) startte meteen opnieuw en hield de pomp de hele dag op tapwater, zonder verwarming. Nu volgt na de maximale looptijd een wachttijd (24 uur voor legionella, 6 uur voor gewoon verwarmen) en een melding. De wachttijd blijft bewaard bij een herstart (attribuut `tapwater_wacht_tot`).
- Zonder prijssensor start de legionellacyclus 's middags (12:00 tot 17:00) in plaats van direct, ook 's nachts. Met een goedkoop uur of zonne-overschot kan hij nog steeds eerder, en een dag te laat start hij altijd.
- Een koude bewaakte ruimte voedt nu ook de bijsturing (de bewaarde integrator) en het leren van de stooklijncorrectie niet meer; die zien alleen de echte hoofdruimte. Het tekort telt alleen als extra warmtevraag.
- Stroomprijs: de eenheid van de sensor wordt gelezen en omgerekend naar €/kWh (ct/kWh, €/MWh). Bij een andere eenheid dan eerder wordt de bewaarde prijsgeschiedenis opnieuw opgebouwd.
- `reset_model`, `exporteer` en `importeer` zijn alleen voor beheerders.
- Platte prijslijsten (`today`/`tomorrow`) blijven op de dagen dat de klok verspringt per uur ingedeeld (23, 24 of 25 tijdvakken), niet op 00:57 en 01:55.
- De vorst-retourcheck wist de starttijd als het water weer boven de grens komt, zodat de 5 minuten echt achter elkaar moeten zijn.
- *Stooklijn Correctie (Geleerd)* en *Vloer Warmtetekort* hebben eenheid K in plaats van °C (het zijn verschillen; zo rekent Home Assistant ze niet om naar Fahrenheit met een offset). *Max Stroomprijs* heeft eenheid €/kWh. `services.yaml` laat 1 tot 100 % toe, zoals de code.
- Tijdens een tapwaterrun gaat niet meer elke 2 minuten een `turn_on` naar de schakelaar; alleen als hij nog niet aan staat.
- Een dode voorwaarde (`not d.preheating`) in het leren van de stooklijn is weggehaald (geen gedragsverandering) en een ongebruikte lusvariabele is opgeruimd.
- Nog open: `state_class` van de dag-, week- en maandtellers, de 142 entiteiten waarvan er geen standaard uit staat, het sensortypefilter in de wizard, de eerste regelronde na het laden van de platforms, "Nacht" in de thermostaat en de eenheid van *Verwachte Zon Reductie* (°C, met statistiekgeschiedenis). Die raken bestaande statistieken of het ontwerp en wil ik eerst met je afstemmen.

### Statistieken en dashboard (v2.18.3)
- `sensor.slimme_wp_cop_gisteren` en `sensor.slimme_wp_starts_gisteren` hebben nu `state_class: measurement`, en er is een nieuwe sensor `sensor.slimme_wp_kwh_per_graaddag_gisteren` (de eindwaarde van gisteren, leeg na een te milde dag). Home Assistant bewaart er dus statistieken van. De lopende waarden van vandaag veranderen de hele dag, waardoor het maximum per dag te hoog uitviel. Voor een nieuwe sensor bouwt de statistiek vanaf nu op.
- Het gegenereerde dashboard gebruikt die sensoren voor *COP per dag* en *kWh per graaddag per dag* (30 dagen).
- De status heet in het dashboard *Vorstbeveiliging bezig* (de schakelaar blijft *actief*). *Reden* en *Plan* staan alleen nog in de kop, de kopbadges *Water setpoint* en *COP vandaag* en de badges bij *Regeling* zijn weg (ze stonden al op dezelfde pagina). De kop toont "–" in plaats van "None °C" als de thermostaat even niet beschikbaar is.
- Nieuw in het dashboard: tegels *Bivalent* en *Tapwater*, *Graaddagen week*, een blok *Tapwater* op de pagina *Warmtepomp* (modus, cyclus bezig, wachttijd na een time-out en de laatste time-out) en een melding in de ruimtekaart als de hoofdsensor ontbreekt. Correcties van de stooklijn staan in K. *Opnieuw aanleren* is een knop die om bevestiging vraagt.
- Bewust niet veranderd: `state_class` van de dag-, week- en maandtellers blijft `measurement`. Met `total` bewaart Home Assistant geen maximum meer, en de grafiek *Kosten per dag* gebruikt dat.


### Thermische energie in het dashboard en een fix voor de ruimtekaart (v2.18.4)
- Nieuwe sensoren `sensor.slimme_wp_thermisch_dag`, `_week` en `_maand` (kWh warmte die de pomp aan het water gaf, naast het elektrische verbruik). De teller voor de gebruikte warmte hield de integratie al bij, maar liet hij alleen als totaal zien. Het gegenereerde dashboard heeft er bij *Kosten warmtepomp* drie tegels en de grafiek *Thermische energie per dag (kWh)* (30 dagen, op basis van `sensor.slimme_wp_energie_thermisch`) bij gekregen.
- De ruimtekaart in het dashboard gaf in Home Assistant de fout `'dict object' has no attribute 'reden'`: Home Assistant geeft bij een ontbrekende sleutel een fout, ook binnen een `{% if %}`. De kaart gebruikt nu `.get()`. Deze fix zat niet in v2.18.3: die is gemerged voordat hij klaar was. Er is een test bij die de sjabloon op dezelfde strenge manier rendert.


### Tellers na een herstart en de minimale draaitijd (v2.18.5)
- Na een herstart van Home Assistant of de integratie stonden `sensor.slimme_wp_energie_thermisch` en `_elektrisch` ± 2 minuten op 0,0 (en `sensor.slimme_wp_starts_vandaag` op 0): de eerste regelronde heeft dan nog niet alle sensoren en gaf een leeg resultaat. Home Assistant kan dat bij een oplopende teller als een reset lezen en de terugkeer naar bijvoorbeeld 1455 kWh als verbruik tellen. Dat kon in de statistieken, en dus in de grafiek *Thermische energie per dag*, een enorme staaf geven op de dag van een herstart (niet in een echte installatie gecontroleerd). De tellers houden nu in elk resultaat hun echte waarde. Staven die al te hoog zijn blijven in de statistieken staan; onder *Ontwikkelaarstools > Statistieken* biedt Home Assistant mogelijkheden om dat te corrigeren (niet getest).
- De minimale draaitijd telt nu vanaf het moment dat de compressor echt start. De pomp start pas als het setpoint ca. 2,8 K boven de retourtemperatuur ligt, vaak 25 tot 50 minuten nadat de regeling "draaien" had besloten. Omdat de klok bij het besluit begon, draaide de compressor in de history van 4 tot 8 december in 9 van de 19 runs maar 14 tot 44 minuten, ook met *Minimale Draaitijd* op 60. Een run waarin de compressor niet start, houdt de oude klok. Verwacht minder starts, en iets meer warmte in de tijd dat de kamer al warm genoeg is.
- Tests: drie nieuwe (twee ervan falen op de oude code).


### Valse ijsmeldingen (v2.18.6)
- De integratie meldde dagenlang "mogelijk ijsvorming" terwijl er in de history van 4 tot 8 december niet één echte ontdooiing was. De coil-tracker telde elke sprong van de coiltemperatuur van 6 K of meer als ontdooiing. Dat zijn ook de coil die naar de luchttemperatuur loopt als de compressor stopt en een ventilator die van toerental wisselt (pieken van 4,5 tot 9,6 °C). Twee van zulke "zwakke ontdooiingen" na elkaar tellen als ijs, en die reeks werd alleen gewist door een echte goede ontdooiing, die er in zacht weer niet komt.
- Een echte ontdooiing keert de pomp om: de aanvoer zakt dan ver onder de retour (in de history van 25 tot 29 november 5 tot 10 K bij 76 van de 76 ontdooiingen; bij een gewone compressorstop hooguit 0,3 K). Een coilsprong telt nu alleen als ontdooiing als de aanvoer minstens 1 K onder de retour zakte, of als de coil minstens 15 °C haalt. Zonder bevestiging wordt de sprong genegeerd: geen ijssignaal, geen ontdooiteller en geen "ontdooien" in de status. Een echte maar zwakke ontdooiing (coilpiek onder 15 °C met omgekeerd water) telt nog steeds, dus het alarm blijft werken bij echt ijs. Zonder aanvoer- en retoursensor beslist de coil alleen, zoals voorheen.
- Een reeks zwakke ontdooiingen vervalt na 6 uur. Een reeks die een eerdere versie opsloeg (zonder tijdstip) wordt bij de eerste regelronde na de update gewist, dus het huidige valse alarm verdwijnt dan.
- Tests: vijf nieuwe; een bestaand test simuleerde een ontdooiing zonder omkering van het water en is aangepast naar het echte patroon.


### Minder starts, langer doordraaien op de laagste frequentie (v2.19.0)
- **Aanleiding.** Op 26 december startte de compressor tussen 07:03 en 09:37 vijf keer, met runs van 13 tot 44 minuten en 10 tot 13 minuten stilstand ertussen, terwijl *Minimale Draaitijd* op 60 en *Minimale Stilstandtijd* op 15 stond. Die twee golden alleen voor de keuze "draaien of uitlopen". Een koude kamer zette het setpoint 2,8 K boven het water tot de pomp startte, daarna zakte het setpoint terug naar de stooklijn en stopte de pomp weer.
- **Minimale draaitijd en stilstand gelden nu voor de compressor zelf.** Na een start blijft het setpoint hoog genoeg om door te draaien (reden `minimale_draaitijd`), behalve als de kamer te warm is of bij raam open, zomermodus en netlimiet. Na een stop blijft het setpoint op of onder het water tot de stilstandtijd om is (reden `minimale_stilstand`). Een tweede start binnen dezelfde periode heeft zijn eigen klok; voorheen kon uitlopen zo'n start na een paar minuten afbreken.
- **Zacht draaien werkt weer op de laagste frequentie.** De frequentietabel telde stilstand mee als "stopt bij dit verschil", waardoor het kleinste verschil op +3 K uitkwam (60 Hz) in plaats van -1,5 K (30 Hz). Alleen een draaiende compressor en het moment van stoppen tellen nu mee. Een bestaande tabel wordt bij de update eenmalig opgeschoond.
- **De laagste frequentie is de voorkeur, de maximale frequentie blijft de grens.** Met *Zacht Draaien Actief* aan blijft het setpoint 0,5 tot 1,5 K onder de retour zolang dat genoeg warmte geeft. De pomp zakt dan naar zijn laagste frequentie en draait door. Wordt de kamer na 2 uur zo draaien niet warmer en vraagt de stooklijn om warmer water, dan gaat hij harder, tot hooguit de ingestelde maximale frequentie, totdat de kamer weer op doel zit. De tekort-boost blijft overdag voorgaan.
- **Doordraaien tot het doel.** Een pomp die zacht kan draaien stopt niet meer zodra de kamer net binnen de comfortband is, maar gaat door tot het ingestelde doel. Met prijssturing aan blijft uitlopen zoals het was.
- **Simulatie** (huis en pomp gefit op de metingen van 26 december, 9 dagen per situatie): bij 3, 7 en 10 °C buiten van 3,8, 5,3 en 5,6 naar 1,7, 2,6 en 2,8 starts per dag, 83 tot 94 % van de draaitijd op 35 Hz of lager en 5 tot 6 % minder stroom, bij een kamer die hooguit 0,1 K kouder is. Bij -6 °C draait hij 82 % van de tijd op 50 Hz of meer en is de kamer 0,2 K warmer dan met v2.18.6. Niet in een echte installatie getest.
- Tests: negen nieuwe; vijf daarvan falen op de oude code.
