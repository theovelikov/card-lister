# Card Lister eBay broker

A tiny stateless Cloudflare Worker that lets Card Lister users connect eBay with one click, without their own eBay
developer account. It holds the project's production eBay keyset and does only the two calls that need the client
secret: turning a sign-in code into tokens, and refreshing an access token. It stores nothing and logs no tokens.

| Endpoint | What it does |
| --- | --- |
| `GET /ebay/login?port=<1024-65535>&state=<opaque>` | Sends the browser to eBay's consent page. |
| `GET /ebay/callback` | eBay's redirect target. Sends the code back to the app at `http://127.0.0.1:<port>/api/auth/ebay/broker-callback`. If there is no port, shows the code so the user can paste it. |
| `POST /ebay/token` `{"code": "..."}` | Exchanges the code with eBay and returns eBay's JSON as-is. |
| `POST /ebay/refresh` `{"refresh_token": "...", "scope": "..."?}` | Refreshes an access token and returns eBay's JSON as-is. |

## 1. Deploy the Worker

Needs Node 18+ and a free Cloudflare account.

```sh
cd ebay-broker
npx wrangler login
npx wrangler secret put EBAY_CLIENT_ID      # production App ID (Client ID)
npx wrangler secret put EBAY_CLIENT_SECRET  # production Cert ID (Client Secret)
npx wrangler deploy
```

`wrangler deploy` prints the Worker URL, for example `https://card-lister-ebay-broker.<your-subdomain>.workers.dev`.
Call it `<worker>` below. Until step 2 is done the Worker answers 503 `not_configured`.

## 2. Add the RuName in the eBay developer portal

1. Sign in at https://developer.ebay.com/my/keys and pick the **Production** keyset.
2. Open **User Tokens** for that keyset, choose **Get a Token from eBay via Your Application**, and click
   **Add eBay Redirect URL**.
3. Fill in:
   - Display title: `Card Lister`
   - Privacy policy URL: `https://theovelikov.github.io/card-lister/`
   - Auth accepted URL: `<worker>/ebay/callback`
   - Auth declined URL: `<worker>/ebay/callback?declined=1`
   - OAuth enabled: checked
4. Save. eBay shows the redirect's name (it looks like `Your_Name-YourName-CardLi-abcdef`). That is the RuName:
   store it with `npx wrangler secret put EBAY_RU_NAME` (run inside `ebay-broker/`; it takes effect immediately).

## 3. Turn it on for every installed app

Set the Worker URL in `site/config.json` and push it to the GitHub Pages site:

```json
{ "ebay_broker_url": "<worker>" }
```

Apps read that file at most once a day, so no new release is needed. To try a broker locally, start the backend with
`CARDLISTER_EBAY_BROKER_URL=<worker>`.

## Tests

```sh
cd ebay-broker
node --test
```
