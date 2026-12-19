# Crypto Day Trader: BTC · ETH · SOL · HYPE

De [Day Trader skill](https://github.com/Jakeschincariol/day-trader-skill) van
Jake Schincariol, omgebouwd voor crypto. Het origineel is gemaakt voor
Amerikaanse aandelen (beursuren 9:30–16:00 New York, Yahoo Finance, SEC). Deze
versie draait 24/7 op de gratis publieke API van **Hyperliquid**, die alle vier
de coins heeft, ook HYPE. Je hebt geen account, geen API-key en geen installatie
nodig: alleen Python 3.8+.

Zelfde werkwijze, zelfde vangrails:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (één trade)
alerts: stop, target, flat-by                                                (terwijl hij open staat)
```

**Paper trading staat standaard aan, en niets in dit pakket kan een echte order
plaatsen.** In live-modus krijg je de exacte stappen voor de Hyperliquid-app en
plaats je de order zelf.

## Gebruik in Claude Code

Open deze map in Claude Code. De skills staan in `.claude/skills/` en zijn
meteen beschikbaar:

| command | wat het doet |
| --- | --- |
| `/crypto-trader BTC` | de hele flow voor één trade, stap voor stap, en pas op het eind jouw "yes" |
| `/crypto-scanner` | één tabel voor de 4 coins: koers, sessie- en 24u-%, ATR, RSI, 7-daagse range, funding, en welke setups vandaag zijn afgegaan |
| `/crypto-news` | headlines per coin (Cointelegraph, Decrypt, CoinDesk, Google News), getagd, plus funding, open interest en 24u-beweging |
| `/crypto-entry` | opening-range breakout, breakout van een level of oversold bounce, alleen op **gesloten** 5-min candles |
| `/crypto-exit` | stop, target en flat-by-tijd, afgerond zoals Hyperliquid het accepteert, met de fees in R |
| `/crypto-timemachine` | speelt de rest van de sessie 10.000× af uit de eigen candles van de coin, en draait dezelfde regel op elke vorige dag |
| `/crypto-budget` | positiegrootte uit je max verlies per trade (inclusief fees), begrensd door je positielimiet |
| `/crypto-risk` | PASS of BLOCK: max verlies, daglimiet, trades per dag, entry-venster, achter de prijs aanrennen, leverage, shorts, dubbele posities |
| `/crypto-broker` | het ticket in gewone taal, alleen na jouw expliciete "yes"; paper fills en P&L |
| `/crypto-alerts` | alerts op stop, target, flat-by of een eigen prijs; elke alert gaat één keer af |

| `/crypto-dashboard` | overzicht + een pagina per coin met grafiek, scanner, plan en time machine, die zichzelf ververst |

Je kunt het ook gewoon vragen: *"scan crypto"*, *"wat doet HYPE vandaag"*,
*"is SOL uitgebroken?"*, *"plan een trade op BTC"*.

## Dashboard

Een overzichtspagina en een pagina per coin. Elke coinpagina heeft:
- een interactieve grafiek ([TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/)) met 5-minuten-candles en volume, de opening range, entry, stop en target. Scrollen is zoomen, slepen is schuiven, met knoppen voor sessie, 6u, 24u, 3d en alles;
- de marktcijfers: funding, open interest, RSI, ATR en de 7-daagse range;
- de setup van deze sessie en het plan;
- de time machine;
- wat dezelfde regel op elke vorige dag deed;
- het nieuws.

Als een setup is afgegaan, volgt het dashboard wat er daarna gebeurde: target
geraakt, stop geraakt, nog open (en of instappen nog kan), of entry-venster
dicht. Staat de opening range maar is er nog geen uitbraak, dan rekent het
alvast door wat er gebeurt *als het nu uitbreekt*.

**Lokaal**, ververst elke 5 minuten:

```bash
python3 cdt.py dashboard --serve --open      # http://127.0.0.1:8765
```

**Live op GitHub Pages**, ververst elke 15 minuten via
`.github/workflows/dashboard.yml`. Dit stel je eenmalig in:

1. *Settings → General → Default branch*: zet die op `main`. Geplande runs
   starten alleen vanaf de standaardbranch.
2. *Settings → Pages → Build and deployment → Source*: kies **GitHub Actions**.
3. *Actions → Dashboard → Run workflow*. Daarna staat het dashboard op
   `https://alicetin1905-ux.github.io/DayTraderSkills/`.

Op de pagina's staat alleen publieke marktdata: geen account, orders of
posities. Je repo is openbaar, dus de pagina's zijn dat ook.

## Je instellingen: `trader/config.json`

Al aangemaakt voor BTC, ETH, SOL en HYPE. Pas aan wat je wilt:

| sleutel | standaard | betekenis |
| --- | --- | --- |
| `session_open` | `"00:00"` | start van de "handelsdag" in UTC (de daily candle). `"ny"` = 9:30 New York (de opening van Wall Street, dan komt er volume in crypto). Of elke `"HH:MM"` in UTC, bv. `"08:00"` voor Londen |
| `or_minutes` | 15 | lengte van de opening range |
| `entry_window_hours` | 12 | na hoeveel uur sinds de open er geen nieuwe entries meer komen |
| `max_hold_hours` | 0 | 0 = vasthouden tot vlak voor de volgende sessie; bv. 4 = maximaal 4 uur in een trade |
| `balances` | 2000 per coin | startsaldo in USDT per coin: BTC, ETH, SOL en HYPE hebben elk een eigen pot |
| `risk_pct` | 2.5 | verlies op de stop per trade (fees inbegrepen), in % van het saldo van die coin: 2,5 % van 2000 = $50. Dit bepaalt de grootte |
| `margin_pct` | 100 | plafond voor de margin, in % van het saldo van die coin. De margin volgt uit het risico: positie / leverage |
| `daily_loss_pct` | 7.5 | per coin: geen nieuwe trades meer zodra het verlies van vandaag plus het open risico dit % van het saldo bij de sessie-open bereikt ($150 bij 2000) |
| `max_trades_per_day` | 3 | per coin, per sessie |
| `leverage` / `max_leverage` | 5 / 5 | jouw instelling (standaard 1 / 1). Leverage vergroot verlies net zo hard als winst, en geeft een liquidatieprijs |
| `allow_short` | false | perps kunnen shorten; zet op true om ook short-setups te zien |
| `fee_bps` | 4.5 | taker fee per kant (Hyperliquid basistarief 0,045 %) |
| `entry_mode` | `"retest"` | `"breakout"` = instappen op de slotkoers van de uitbraak-candle. `"retest"` = na de uitbraak een limit-order op het uitbraakniveau (de OR-high) die wacht op een pullback; komt de prijs niet terug, dan geen trade |
| `retest_bars` | 12 | hoeveel candles (12 = 1 uur) de retest-order blijft staan |
| `take_profits` | `[[1.5,35],[2.5,25],[3.5,40]]` | gedeeltelijke take-profits: [R, % van de positie]. Leeg (`[]`) = één target |
| `trail_stop` | true | na TP1 gaat de stop naar de entry (break-even), na TP2 naar TP1 |
| `default_target` | `"1R"` | target als `take_profits` leeg is, bv. `"1.5R"` of `"2R"` |
| `auto_paper` | true | de bot neemt zelf elk signaal als paper trade (nep-geld) in `trader/autopaper.json`; bekijk met `python3 cdt.py paper` of op je lokale dashboard |
| `paper` | true | false = live: je krijgt stappen voor de Hyperliquid-app, je plaatst zelf |

Het saldo van een coin is het startsaldo plus de gerealiseerde winst en verlies van
die coin (ook de al genomen take-profits van een open trade). Risico en daglimiet
zijn percentages daarvan, dus ze groeien mee als een coin wint en krimpen als hij
verliest. Bekijk ze met `python3 cdt.py balance`.

Het risico bepaalt de grootte: grootte = $50 / (afstand tot de stop + fees). De
margin volgt daaruit: positie / 5x. Een krappe stop geeft dus een grote positie en
meer margin, een wijde stop een kleine. Bijvoorbeeld BTC met een stop 0,65 % onder
de entry: 0,149 BTC, ongeveer $6.800 positie en $1.360 margin, en $50 verlies op de stop.

Take-profits: 35 % dicht op 1.5R, 25 % op 2.5R, de laatste 40 % op 3.5R. Na TP1
schuift de stop naar je entry, na TP2 naar TP1. Na TP3 staat alles dicht.


### Automatisch paper traden

Met `"auto_paper": true` neemt de bot zelf elk signaal (ORB, anders bounce)
als paper trade met nep-geld, met dezelfde sizing, risicoregels, take-profits
en trailing stop als een gewone trade. Dat gebeurt bij elke lokale
dashboard-build (`python3 cdt.py dashboard --serve` bouwt elke 5 minuten) of
met `python3 cdt.py paper`. Het journaal staat in `trader/autopaper.json`
(privé, niet in git en niet op GitHub Pages: die build draait met
`--public`). Alleen signalen na het aanzetten tellen; stond je computer uit,
dan haalt de bot het in met de candles (tot ~17 dagen terug).
`python3 cdt.py paper reset --yes` begint opnieuw. Het raakt nooit tickets,
het ledger of echte orders.

## De commando's zelf

Alles draait vanuit deze map, alleen met de standaardbibliotheek van Python:

```bash
python3 cdt.py scan                                  # setups voor alle coins
python3 cdt.py news --hours 12                       # nieuws + funding/OI
python3 cdt.py entry check BTC --write               # orb: triggered / waiting / expired
python3 cdt.py entry check SOL --setup breakout --level 58.2
python3 cdt.py entry watch ETH --every 30            # candle voor candle tot de trigger
python3 cdt.py exit plan --stop or-mid --target 1.5R --write
python3 cdt.py tm run --write                        # Time Machine
python3 cdt.py --source coinbase tm run              # met 60 dagen historie i.p.v. ~17
python3 cdt.py balance
python3 cdt.py size --write
python3 cdt.py risk
python3 cdt.py ticket show
python3 cdt.py ticket confirm 1 --reply "yes"        # alleen na jouw eigen yes
python3 cdt.py ledger                                # posities en P&L
python3 cdt.py alerts add --from-plan
python3 cdt.py alerts check
```

Een moment uit het verleden naspelen: zet `--now "2026-12-18 00:27"` (UTC)
vóór het commando.

### Voorbeeld met echte data: BTC op 18 december 2026

1. **Scanner**: alle vier de coins braken om 00:20 UTC uit boven hun opening
   range van 15 minuten.
2. **Entry**: BTC-range 44.802 tot 45.340. De candle van 00:15 sloot op 45.365,
   boven de top: *triggered om 00:20 UTC*.
3. **Exit**: stop op het midden van de range, 45.071 (0,65 %, 294 per BTC).
   Target 1R: 45.659. Fees zijn 0,14R, dus reward:risk na fees is 0,76. Flat by
   23:55 UTC.
4. **Time Machine** (16 vorige sessies, seed 19): target eerst 48,0 %, stop
   eerst 52,0 %. Om quitte te spelen na fees heb je 56,9 % nodig, dus het
   oordeel is *Leans toward the stop*. Dezelfde regel op die 16 echte dagen:
   13 keer afgegaan, 10 keer target, 3 keer stop. Met 60 dagen Coinbase-data:
   47 keer afgegaan, 23 target, 24 stop. Precies daarom kijk je vóórdat je
   geld riskeert.
5. **Budget**: met $5.000 is de positie 0,0551 BTC ($2.500). Die wordt begrensd
   door de positielimiet van 50 %, niet door het max verlies. Verlies op de
   stop: $18,44.
6. **Risk**: om 00:27 PASS. Een paar uur later BLOCK, want de prijs stond
   inmiddels onder de stop.
7. **Broker** (paper): na "yes" volgt een fill op 45.209. Om 02:10 werd de
   stop geraakt: −$9,84 inclusief fees.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

De tests draaien offline, op een echte Hyperliquid-snapshot (5-minuten-candles
van 1 tot 18 december 2026) en twee echte nieuwsfeeds. Ze reproduceren het
voorbeeld hierboven.

## Wat er anders is dan het origineel

- **24/7 in plaats van beursuren.** Een sessie duurt 24 uur vanaf
  `session_open`. Er zijn geen weekenden of feestdagen en er is geen PDT-regel.
- **Data**: Hyperliquid (perps) in plaats van Yahoo Finance; Coinbase (spot)
  voor meer historie.
- **Prijzen en groottes** worden afgerond volgens de regels van Hyperliquid
  (5 significante cijfers, size-decimalen per coin, minimaal $10).
- **Fees en funding** tellen mee: fees in R in het plan en in de positiegrootte,
  funding als waarschuwing bij de risk-check.
- **Weggelaten**: de Earnings Analyst (SEC) en de Pelosi Tracker (Congress).
  Die gaan over aandelen.
- **Broker**: geen Alpaca-koppeling. Paper trading, of stappen voor de
  Hyperliquid-app die je zelf uitvoert. Er staat nergens een sleutel in, en
  vraag of deel nooit je private key of seed phrase.

## Kleine lettertjes

**Geen financieel advies.** Dit is software die publieke data leest en rekent.
De meeste daytraders verliezen geld, ook in crypto, en daar is het 24/7 en vaak
met leverage. Een stop is een plan, geen garantie: bij een liquidatiecascade
kan hij veel verder vullen. De Time Machine is een simulatie op basis van de
laatste weken en geen voorspelling. Hacks, listings, ETF-nieuws en
macrocijfers kunnen dingen doen die de laatste weken nooit deden. De data is
gratis en onofficieel; controleer wat ertoe doet in je exchange. Belasting op
crypto-winst verschilt per land; ook dat is hier geen advies.

MIT. Gebaseerd op de Day Trader skill van [Jake Schincariol](https://opusjake.ai).
