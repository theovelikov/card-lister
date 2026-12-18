# Card Lister

**Turn a stack of card scans into priced, ready-to-post listings.** Card Lister is a free, open-source desktop app for people who sell Pokémon and Magic: The Gathering cards. Drop in your scans, and it identifies every card, suggests condition, finish and price, and builds your eBay listings or TCGplayer upload file. It runs on your own computer, and your data stays in a folder you choose.

[**Download**](https://github.com/theovelikov/card-lister/releases/latest) · [Website](https://theovelikov.github.io/card-lister/) · [Run from source](#run-from-source)

| macOS (Apple Silicon) | macOS (Intel) | Windows | Linux |
| --- | --- | --- | --- |
| [CardLister-mac-arm64.dmg](https://github.com/theovelikov/card-lister/releases/latest/download/CardLister-mac-arm64.dmg) | [CardLister-mac-x64.dmg](https://github.com/theovelikov/card-lister/releases/latest/download/CardLister-mac-x64.dmg) | [CardLister-win-x64.exe](https://github.com/theovelikov/card-lister/releases/latest/download/CardLister-win-x64.exe) | [CardLister-linux-x86_64.AppImage](https://github.com/theovelikov/card-lister/releases/latest/download/CardLister-linux-x86_64.AppImage) |

Each release lists SHA-256 checksums in [SHA256SUMS.txt](https://github.com/theovelikov/card-lister/releases/latest/download/SHA256SUMS.txt).

## What it does

- **Identifies cards from scans.** Image fingerprints are matched against about 577,000 card prints: Pokémon in English, Japanese and Chinese, and Magic in a dozen languages. The app then reads the set number from the card to catch reprints that share artwork.
- **Suggests condition and finish.** It estimates wear from the back scan and holo or reverse-holo finish from the front. You confirm or change every guess on the review screen.
- **Prices from the market.** TCGplayer market prices, plus eBay sold and active prices when you connect eBay, with a floor price you set.
- **Lists where you sell.** You can publish straight to eBay with your own eBay developer keys, export an eBay bulk-upload CSV, or export a TCGplayer Seller Portal CSV. CSV export needs no accounts at all.
- **Keeps your inventory.** Track storage locations, pull lists for orders, sync eBay listings and orders, and move stock between marketplaces.
- **Watches your scanner folder.** Point it at the folder your scanner saves to, and new scans are identified as they land.
- **Virtual grader.** Get a rough grade estimate from centering and surface checks before you send cards to be graded.

## Your data stays yours

Everything runs locally. Card Lister stores your sessions, inventory, settings and eBay sign-in in one data folder (by default `Documents/Card Lister`). **Settings → App → Back up everything to a file** saves your data to a single `.cardlister` file. You can restore that file on any computer. Backups leave out your eBay sign-in and developer keys, so sign in to eBay again after a restore. Nothing is sent anywhere except the price lookups and marketplace calls you trigger.

## First launch

1. Open the app and choose where to keep your data.
2. It downloads the card database (about 210 MB, once).
3. It checks for OCR. The desktop app bundles Tesseract, the open-source text reader it uses for set numbers. On Intel Macs, and when running from source, install it yourself: `brew install tesseract`, `sudo apt install tesseract-ocr`, or the [Windows installer](https://github.com/UB-Mannheim/tesseract/wiki).
4. Optionally add eBay developer keys (see below), or skip and use CSV export.

### Opening an unsigned app

The builds aren't code-signed yet, so your system will warn you the first time.

- **macOS:** right-click the app → **Open** → **Open**. Or go to System Settings → Privacy & Security and click **Open Anyway**.
- **Windows:** on the SmartScreen prompt, click **More info** → **Run anyway**.
- **Linux:** `chmod +x CardLister-linux-x86_64.AppImage`, then run it.

## Connecting eBay (optional)

eBay requires each app install to use its own developer keys. Getting them takes about 10 minutes:

1. Sign up at [developer.ebay.com](https://developer.ebay.com) and create a **Production** keyset.
2. Under **User Tokens**, add a redirect URL (eBay calls this a RuName).
3. In Card Lister, open **Settings → eBay** and paste the App ID, Cert ID and RuName. Then click **Connect eBay**.

If the sign-in can't redirect back to the app, paste the address you landed on into the box shown, and the app finishes the sign-in.

## Run from source

Requirements: Python 3.12+, Node 20+, Tesseract.

```bash
git clone https://github.com/theovelikov/card-lister.git
cd card-lister

cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python dev_server.py          # API on http://127.0.0.1:8000

cd ../frontend
npm ci
npm run dev                             # app on http://localhost:5173
```

On first open, the app offers to download the card database. You can also build it yourself with `backend/scripts/build_card_db.py`. To run the desktop shell against your source checkout, see [desktop/README.md](desktop/README.md). Architecture, the identification pipeline and every setting are covered in [docs/DEVELOPING.md](docs/DEVELOPING.md).

## Contributing

Issues and pull requests are welcome. Before opening a PR, run `npm run lint && npx tsc --noEmit && npx vitest run` in `frontend/` and the relevant `pytest` files in `backend/tests/`.

## Data sources

Card data and reference images come from [PokemonTCG/pokemon-tcg-data](https://github.com/PokemonTCG/pokemon-tcg-data) and [pokemontcg.io](https://pokemontcg.io), [Scryfall](https://scryfall.com), [TCGCSV](https://tcgcsv.com), [Limitless TCG](https://limitlesstcg.com) and [tcg.mik.moe](https://tcg.mik.moe). Thank you to everyone who maintains them.

## License

[MIT](LICENSE).

Pokémon and Magic: The Gathering are trademarks of their respective owners. Card Lister isn't affiliated with, endorsed by or sponsored by The Pokémon Company, Nintendo, Wizards of the Coast, eBay or TCGplayer.
