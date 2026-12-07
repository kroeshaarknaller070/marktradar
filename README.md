# Marktradar: BTC, NVDA, ANT + memecoin-radar + invloedrijk nieuws

Volledig gratis, zonder creditcard. Draait in GitHub Actions, dashboard via GitHub Pages, meldingen via ntfy.

## Opzet (±30 minuten)

1. **GitHub**: maak een gratis account en een nieuwe **openbare** repo. Upload de inhoud van deze map
   (inclusief `.github/`). Gratis Actions-minuten gelden voor openbare repo's.
2. **Meldingen (ntfy)**: installeer de app *ntfy* (iOS/Android). Verzin een lange willekeurige naam,
   bijv. `markt-x7k29fq3-radar`, en abonneer je erop in de app. Die naam is je `NTFY_TOPIC`.
   Wie de naam kent, kan meelezen: deel hem alleen met vrienden.
3. **Gratis sleutels**
   - Finnhub: finnhub.io → gratis account → API key (`FINNHUB_KEY`).
   - Gemini: aistudio.google.com → "Get API key" (`GEMINI_API_KEY`). Zonder deze sleutel werkt het script
     nog steeds, maar beoordeelt het nieuws alleen op sleutelwoorden. Controleer in AI Studio welk model gratis is
     en pas `gemini_model` bovenin `monitor.py` aan.
4. **Secrets**: repo → Settings → Secrets and variables → Actions → New repository secret:
   `NTFY_TOPIC`, `FINNHUB_KEY`, `GEMINI_API_KEY`. (`TELEGRAM_*` en `X_BEARER_TOKEN` zijn optioneel en mogen leeg.)
5. **Dashboard**: Settings → Pages → Branch `main`, map `/docs`. Open de URL op je telefoon, "Zet op beginscherm".
6. **Starten**: tabblad Actions → monitor → Run workflow. De eerste run onthoudt alleen bestaand nieuws.

## Delen met vrienden
- Stuur ze de dashboard-URL en de ntfy-naam. Ze installeren ntfy en abonneren zich op dezelfde naam.
- Willen ze een andere lijst? Ze maken een kopie ("Fork") van de repo met eigen secrets en eigen ntfy-naam.

## X- en Truth Social-posts (gratis)
Lees ze niet via de betaalde API. Zet in de X-app de bel-meldingen aan bij de accounts die je wilt volgen,
en doe hetzelfde in de Truth Social-app. Het script vangt het nieuws erover op via de nieuws-feeds.

## Instellen
Alle drempels staan bovenin `monitor.py` in `CFG`. Elke melding heeft een cooldown van 6 uur.

## Goed om te weten
- GitHub kan geplande runs vertragen. Verwacht ruwweg 5 tot 15 minuten tussenpozen.
- Aandelenkoersen bewegen alleen tijdens beurstijd (15:30 tot 22:00 Nederlandse tijd). Crypto en nieuws draaien 24/7.
- GitHub kan geplande runs in openbare repo's uitzetten na 60 dagen zonder activiteit. Controleer af en toe het tabblad Actions.
- Gratis API's hebben limieten die kunnen veranderen. Bij een foutmelding in de log: eerst de limiet controleren.
- Dit is nog niet live getest. Draai het eerst handmatig en lees de log.
- Memecoins: pieken zijn vaak pump-and-dumps of scams. Meldingen zijn geen koopsignalen en geen financieel advies.
