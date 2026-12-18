# Developing Card Lister

Upload scanned Pokemon card images, identify them automatically using perceptual hashing + OCR, and export listings to eBay or TCGPlayer via CSV or publish directly to eBay.

## Architecture

- **Frontend**: React 19 + Vite + TypeScript + Tailwind CSS (dark mode)
- **Backend**: Python + FastAPI
- **Database**: SQLite with pre-computed perceptual hashes for ~20,000 English cards
- **Card Data**: [PokemonTCG/pokemon-tcg-data](https://github.com/PokemonTCG/pokemon-tcg-data) (GitHub) + [images.pokemontcg.io](https://images.pokemontcg.io) (image CDN)
- **UI Components**: react-select for searchable/multi-select dropdowns, Lucide icons

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 18+ and Yarn
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (for OCR fallback)

```bash
# macOS
brew install tesseract
```

### 1. Build the Card Database

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 scripts/build_card_db.py
```

This downloads all English Pokemon card metadata from GitHub and reference images from the pokemontcg.io CDN, computes 64-bit perceptual hashes for each card's artwork, and stores everything in `backend/app/db/cards.db`.

Flags:
- `--skip-fetch` -- skip fetching card data from GitHub (use existing DB)
- `--skip-images` -- skip downloading card images (hashes still computed from URLs)
- `--skip-hashes` -- skip computing artwork perceptual hashes
- `--workers N` -- number of parallel image download threads (default 8)

> **Note:** Always run the build script using the venv Python, either by activating the venv first (`source .venv/bin/activate`) or by calling `.venv/bin/python scripts/build_card_db.py` directly.

### 2. Start the Backend

```bash
cd backend
source .venv/bin/activate
python dev_server.py  # uvicorn --reload on port 8000; restarts a dead worker
```

### 3. Start the Frontend

```bash
cd frontend
yarn install
yarn dev
```

Open http://localhost:5173. The Vite dev server proxies `/api` requests to the backend at port 8000.

### 4. (Optional) Access from your phone over Tailscale

```bash
./scripts/tailscale-serve.sh on      # builds the SPA, enables tailnet-only serve
./scripts/tailscale-serve.sh off     # stop sharing
./scripts/tailscale-serve.sh status
```

Then open `https://<your-machine>.<your-tailnet>.ts.net:8443` on a phone that is signed in
to the same tailnet. The URL is printed by the script.

How it is wired, and why:

- The backend keeps binding `127.0.0.1`. `tailscaled` terminates TLS on port 8443 and proxies
  into loopback, so the API is never on the LAN or the public internet. Do **not** bind
  `0.0.0.0` to make this work — you do not need to.
- The phone is served the **built** SPA (`frontend/dist`), which FastAPI mounts at `/`, so the
  API is same-origin and no CORS changes are needed. Frontend changes reach the phone after
  another `npm run build` — no backend restart, `StaticFiles` re-reads from disk.
- Port 8443 rather than 443 so a path prefix isn't needed; the SPA uses absolute `/assets/*`
  and `/api` paths.
- `TAILNET_HOST` / `TAILNET_ALLOWED_LOGINS` in `backend/.env` gate it at the app layer: a
  request whose `Host` is the tailnet name must carry the `Tailscale-User-Login` header that
  Serve injects. Serve overwrites any client-supplied `Tailscale-*` header, and Funnel injects
  none — so enabling Funnel by mistake locks the app out rather than publishing it. Requests
  for any other `Host` are refused, which also blunts DNS-rebinding attempts against the
  loopback port.

Note that eBay OAuth still redirects to `http://localhost:5173` (it uses `cors_origins[0]`),
so reconnect eBay from the laptop rather than the phone.

## How Card Identification Works

The identification pipeline uses a multi-strategy approach optimized for real-world scanned images:

1. **Card Extraction** -- OpenCV edge detection isolates the card from the scan background and applies perspective correction.
2. **Artwork Cropping** -- The artwork region is extracted using known Pokemon card layout proportions. Both standard and full-art layouts are attempted.
3. **Multi-Strategy Hashing** -- Four combinations of preprocessing (direct/extracted) and layout (standard/full-art) are tried in parallel. A 64-bit pHash (DCT-based) of each attempt is compared against all cards in the database using a BK-tree for efficient nearest-neighbor search. Color-channel hashes (R/G/B) provide additional discrimination.
4. **OCR Verification** -- When the top match confidence is below 90%, Tesseract OCR reads the card name to verify or re-rank candidates.
5. **Set Verification** -- OCR reads the card number and set total (e.g., "095/131") from the bottom of the scanned card and compares against each candidate's known values. If the top match doesn't match but an alternative does, the results are automatically reranked. This catches wrong-set matches that artwork hashing alone can miss when similar cards appear across multiple sets.
6. **Confidence Scoring** -- Combined hash distance, OCR, and set verification results produce a 0-100% confidence score. Cards below 95% or with set number mismatches are flagged for manual review.

## Features

### Upload Modes
- **Front + Back** (default): Upload pairs of front and back images. Files are paired sequentially.
- **Front Only**: Upload only the front of each card.

Cards are organized into upload groups with timestamps.

### Review Table
- Sortable columns: Card name, Condition, Finish, Confidence, TCG Market Price, eBay Price, Listing Price, Quantity
- Inline editing for condition, finish, price, quantity, and listing title
- Bulk edit selected cards (condition, finish, price)
- Combine duplicate cards toggle

### Match Sidebar
- Click a match thumbnail to open the "Change Match" sidebar
- Side-by-side comparison of your scan vs. the current match
- Pre-computed alternative matches with one-click swap
- **Card search**: text search across the full card database to manually pick any card
- **Fullscreen mode** (F key or button): two-column layout with images on the left and search/alternatives on the right, filling the entire screen
- Navigate between cards with arrow keys; click outside or press Escape to close

### Session Management
- Sessions are automatically persisted to IndexedDB
- Name and rename sessions from the review page
- **History page**: browse, load, or delete past sessions

### eBay Price Lookup
- Fetches active and sold prices from eBay's Browse API and Finding API
- Per-card or bulk fetch
- Browse individual eBay listings in a popover
- Click a price to use it as your listing price (respects floor price)
- Fallback: generates eBay search URLs when API credentials aren't configured

### eBay Direct Publishing
- Connect your eBay account via OAuth from the Settings page
- Publish listings directly to eBay using the Inventory API
- Single or bulk publish with status tracking

### Export Platforms
- **eBay**: File Exchange CSV for Seller Hub bulk upload (category 183454, all item specifics included)
- **TCGPlayer**: Seller Portal CSV with auto-mapped conditions (NM/LP/MP/HP/DMG to TCGPlayer equivalents including foil variants)

### Pricing
- Auto-pricing from TCGPlayer data (market/low/mid/high + adjustment)
- Configurable floor price (default $0.99) -- no card listed below this
- Optional eBay price integration for market-based pricing

### Card Conditions
Standard TCG abbreviations: **NM**, **LP**, **MP**, **HP**, **DMG**

### Settings
- Default condition and finish
- Title template with variables (`{name}`, `{card_number}`, `{set_name}`, `{rarity}`, `{finish}`, `{hp}`)
- Pricing source, adjustment, and floor price
- Shipping type, service, and cost
- Return policy
- eBay account connection (OAuth)

## Deployment & SaaS Mode

The app has two modes:

- **Local dev mode** (`LOCAL_DEV=true`) -- works exactly as described in Quick Start above. No accounts, no payments, no Postgres. This is the default.
- **SaaS mode** (`LOCAL_DEV=false`) -- multi-user with Google/email auth, $10/month Stripe subscription, and PostgreSQL for user data.

### Architecture Overview

```
Local Dev Mode:                     SaaS Mode:
  Browser ←→ FastAPI                  Browser ←→ FastAPI ←→ PostgreSQL
               ↓                                   ↓            ↓
            cards.db (SQLite)        Supabase Auth   Stripe   cards.db
            upload_sessions.db       (Google OAuth)  ($10/mo)
            ebay_tokens.json
```

In SaaS mode, the single FastAPI container serves both the API (`/api/*`) and the built React SPA (`/*`). All user data (accounts, subscriptions, upload sessions, cards, eBay connections) lives in PostgreSQL. The `cards.db` reference database stays as read-only SQLite, shared across all users.

### Step 1: Set Up Supabase (Auth)

1. Create a free project at [supabase.com](https://supabase.com)
2. Go to **Authentication > Providers** and enable:
   - **Google**: add your Google OAuth client ID and secret ([console.cloud.google.com](https://console.cloud.google.com) > APIs & Services > Credentials)
   - **Email**: already enabled by default
3. Go to **Settings > API** and note:
   - **Project URL** → `SUPABASE_URL`
   - **anon public key** → `SUPABASE_ANON_KEY` and `VITE_SUPABASE_ANON_KEY`
   - **JWT Secret** → `SUPABASE_JWT_SECRET` (under Settings > API > JWT Settings)
4. Go to **Authentication > URL Configuration** and add your production URL to **Redirect URLs** (e.g., `https://yourdomain.com`)

### Step 2: Set Up Stripe (Payments)

1. Create an account at [stripe.com](https://stripe.com)
2. Create a **Product** ("Pokemon Card Lister Pro") with a **Price** of $10.00/month recurring
3. Note the Price ID (starts with `price_`) → `STRIPE_PRICE_ID`
4. Go to **Developers > API keys** → `STRIPE_SECRET_KEY` (use the secret key, starts with `sk_`)
5. Go to **Developers > Webhooks** → create an endpoint pointing to `https://yourdomain.com/api/billing/webhook`
   - Events to listen for: `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid`, `invoice.payment_failed`
   - Note the **Signing secret** → `STRIPE_WEBHOOK_SECRET` (starts with `whsec_`)
6. Go to **Settings > Customer portal** → enable self-service subscription management (cancel, update payment method)

### Step 3: Deploy to Railway

1. Push your code to GitHub
2. Go to [railway.app](https://railway.app), create a new project, connect your GitHub repo
3. Railway will auto-detect the `Dockerfile` and build
4. Add a **PostgreSQL** plugin → provides `DATABASE_URL` automatically
5. Set all environment variables in the Railway service settings:

```bash
# Disable local dev mode
LOCAL_DEV=false

# Supabase
SUPABASE_URL=https://yourproject.supabase.co
SUPABASE_ANON_KEY=eyJ...
SUPABASE_JWT_SECRET=your-jwt-secret

# Stripe
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_ID=price_...

# eBay (optional)
EBAY_CLIENT_ID=...
EBAY_CLIENT_SECRET=...
```

Note: `DATABASE_URL` is automatically set by Railway's Postgres plugin.

6. Add a **custom domain** in Railway settings and point your DNS to it
7. Deploy! Railway auto-deploys on every push to `main`

### Step 4: Build the Card Database

The `cards.db` file must be present in the Docker image. Either:

- **Include it in the repo** (it's ~46MB, fine for most Git hosting)
- **Build it in CI**: add a step to `.github/workflows/deploy.yml` that runs `python scripts/build_card_db.py` before the Docker build
- **Build it locally** and copy it in: the Dockerfile's `COPY backend/ ./backend/` will include it if it's at `backend/app/db/cards.db`

### Alternative Deployment (Docker Anywhere)

If you prefer a VPS, DigitalOcean, Fly.io, or any Docker host:

```bash
# Build the image
docker build -t pokemon-card-lister .

# Run it
docker run -p 8000:8000 \
  -e LOCAL_DEV=false \
  -e DATABASE_URL=postgresql://user:pass@host:5432/dbname \
  -e SUPABASE_URL=https://yourproject.supabase.co \
  -e SUPABASE_ANON_KEY=eyJ... \
  -e SUPABASE_JWT_SECRET=your-jwt-secret \
  -e STRIPE_SECRET_KEY=sk_live_... \
  -e STRIPE_WEBHOOK_SECRET=whsec_... \
  -e STRIPE_PRICE_ID=price_... \
  pokemon-card-lister
```

The app serves on port 8000 — both the API and the SPA.

### Estimated Costs

| Service | Monthly Cost |
|---------|-------------|
| Railway (container + Postgres) | ~$15-25 |
| Supabase Auth (free tier) | $0 |
| Stripe fees (per $10 subscriber) | ~$0.59 |
| Domain | ~$1 |
| **Total base cost** | **~$20-25** |
| **Break-even** | **3 subscribers** |

---

## User Flow (SaaS Mode)

1. **Visitor** hits your domain → sees the **landing page** (hero, features, pricing)
2. Clicks "Get Started" → **login page** (Google OAuth or email/password via Supabase)
3. First login → user synced to your Postgres `users` table → redirected to **subscribe page**
4. Clicks "Start Free Trial" → **Stripe Checkout** (7-day trial, card required)
5. Stripe webhook fires → subscription set to `trialing` → user can access the app
6. After 7 days → Stripe charges $10/month automatically
7. User can **manage subscription** (cancel, update card) from Settings via Stripe Customer Portal

### Route Protection

| Route | Who Can Access |
|-------|---------------|
| `/` (landing page) | Everyone (unauthenticated visitors) |
| `/login` | Unauthenticated users |
| `/subscribe` | Authenticated users without active subscription |
| `/`, `/review/*`, `/history`, `/settings/*` | Authenticated users with active/trialing subscription |
| `/api/billing/*`, `/api/auth/sync`, `/api/session-store/*`, `/api/upload-sessions/*` | Requires valid JWT (only when `LOCAL_DEV=false`) |
| Every other `/api/*` route — `identify`, `export`, `pricing`, `inventory`, `settings`, `watcher`, … | **Unauthenticated.** No JWT, no API key, no rate limit |

The rows above describe the *frontend* router guards, which are cosmetic — they run in the
browser. At the API layer only the four router modules listed actually depend on
`app.auth.dependencies`, and `require_subscription` is currently wired to zero routes. With
`LOCAL_DEV=true`, `get_current_user` returns a hardcoded developer user, so even those four are
open. Treat anything that can reach port 8000 as having full control of the app and its stored
marketplace credentials — that is why the port stays on loopback and phone access goes through
the Tailscale guard described in Quick Start step 4.

---

## Environment Variables

### Backend (`backend/.env`)

```bash
# Local dev bypass (default: true)
LOCAL_DEV=true

# Supabase Auth (required when LOCAL_DEV=false)
SUPABASE_URL=https://yourproject.supabase.co
SUPABASE_ANON_KEY=eyJ...
SUPABASE_JWT_SECRET=your-jwt-secret

# PostgreSQL (required when LOCAL_DEV=false, auto-set by Railway)
DATABASE_URL=postgresql://...

# Stripe (required when LOCAL_DEV=false)
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_ID=price_...

# Tailscale phone access (see Quick Start step 4). Blank = loopback only.
# TAILNET_ALLOWED_LOGINS is JSON; an empty list accepts any tailnet identity.
TAILNET_HOST=your-machine.your-tailnet.ts.net
TAILNET_ALLOWED_LOGINS=["you@example.com"]

# eBay API credentials (optional)
EBAY_CLIENT_ID=your_app_id
EBAY_CLIENT_SECRET=your_cert_id
EBAY_REDIRECT_URI=your_redirect_uri
EBAY_USE_SANDBOX=true
```

### Frontend (`frontend/.env`)

```bash
# Local dev bypass (default: true)
VITE_LOCAL_DEV=true

# Supabase (required when VITE_LOCAL_DEV is not "true")
VITE_SUPABASE_URL=https://yourproject.supabase.co
VITE_SUPABASE_ANON_KEY=eyJ...

# API base URL (defaults to /api, change if hosting API separately)
VITE_API_BASE=
```

## Project Structure

```
pokemon-card-lister/
  Dockerfile                       # Multi-stage build (Node + Python)
  .dockerignore
  .github/workflows/deploy.yml     # CI: type check, test, build
  frontend/
    .env                           # VITE_LOCAL_DEV=true (local dev)
    src/
      components/
        ui/
          Select.tsx               # react-select wrapper
          NumberInput.tsx           # Numeric input with step controls
        ProtectedRoute.tsx         # Auth guard → /login
        SubscriptionGate.tsx       # Subscription guard → /subscribe
      hooks/
        useAppState.tsx            # Global state (React context + reducer)
        useAuth.tsx                # Supabase auth + local dev bypass
        useSubscription.tsx        # Stripe subscribe/manage helpers
      lib/
        api.ts                     # Backend API client (auth headers injected)
        supabase.ts                # Supabase client init
        sessionStorage.ts          # IndexedDB session persistence
      pages/
        LandingPage.tsx            # Marketing page for visitors
        LoginPage.tsx              # Google OAuth + email/password
        SubscribePage.tsx          # Stripe checkout + trial info
        UploadPage.tsx             # Upload with mode toggle + floor price
        ReviewPage.tsx             # Review table, match sidebar, card search
        HistoryPage.tsx            # Session history browser
        SettingsPage.tsx           # All configuration + eBay OAuth
      types/index.ts               # TypeScript interfaces + constants
  backend/
    .env                           # LOCAL_DEV=true (local dev)
    app/
      main.py                      # FastAPI entry + SPA serving + lifespan
      config.py                    # Environment config (pydantic-settings)
      auth/
        dependencies.py            # get_current_user, require_subscription
      routers/
        identify.py                # POST /api/identify/, /api/identify/batch
        cards.py                   # GET /api/cards/search
        export.py                  # CSV export + eBay direct publish
        pricing.py                 # GET /api/pricing/ebay, /ebay/listings
        auth.py                    # eBay OAuth login/callback/status
        user_auth.py               # POST /api/auth/sync (user upsert)
        upload_sessions.py         # CRUD /api/upload-sessions/* + cards
        billing.py                 # Stripe checkout, portal, webhook, status
      services/
        identification.py          # Multi-strategy pHash + BK-tree matching
        preprocessing.py           # OpenCV card extraction & cropping
        ocr.py                     # Tesseract OCR fallback
        stripe_service.py          # Stripe checkout, portal, webhooks
        ebay_export.py             # eBay File Exchange CSV generation
        tcgplayer_export.py        # TCGPlayer Seller Portal CSV generation
        ebay_pricing.py            # eBay Browse + Finding API price lookup
        ebay_auth.py               # eBay OAuth token management
        ebay_inventory.py          # eBay Inventory API client
      models/card.py               # Pydantic models
      db/
        database.py                # SQLite cards.db (read-only reference)
        user_db.py                 # PostgreSQL pool + user schema
    scripts/
      build_card_db.py             # Card database builder
```

## API Endpoints

### Card Identification & Data

| Method | Path | Description |
|---|---|---|
| POST | `/api/identify/` | Identify a single card image |
| POST | `/api/identify/batch` | Identify multiple card images |
| GET | `/api/cards/search` | Search cards by name |

### Export & Publishing

| Method | Path | Description |
|---|---|---|
| POST | `/api/export/csv` | Download eBay CSV file |
| POST | `/api/export/csv/preview` | Preview eBay CSV content |
| POST | `/api/export/tcgplayer/csv` | Download TCGPlayer CSV file |
| POST | `/api/export/tcgplayer/csv/preview` | Preview TCGPlayer CSV content |
| GET | `/api/export/ebay-api/status` | Check eBay publish capability |
| POST | `/api/export/ebay-api/publish` | Publish single listing to eBay |
| POST | `/api/export/ebay-api/bulk-publish` | Bulk publish listings to eBay |

### Pricing

| Method | Path | Description |
|---|---|---|
| GET | `/api/pricing/ebay` | Look up eBay active/sold prices |
| GET | `/api/pricing/ebay/listings` | Browse individual eBay listings |

### eBay Auth

| Method | Path | Description |
|---|---|---|
| GET | `/api/auth/ebay/login` | Get eBay OAuth login URL |
| GET | `/api/auth/ebay/callback` | eBay OAuth callback |
| GET | `/api/auth/ebay/status` | Check eBay connection status |
| POST | `/api/auth/ebay/disconnect` | Disconnect eBay account |

### User Auth & Billing (SaaS mode)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/auth/sync` | JWT | Sync/upsert user from Supabase to Postgres |
| POST | `/api/billing/create-checkout` | JWT | Create Stripe Checkout session (7-day trial) |
| POST | `/api/billing/portal` | JWT | Create Stripe Customer Portal session |
| GET | `/api/billing/status` | JWT | Get subscription status |
| POST | `/api/billing/webhook` | None | Stripe webhook receiver |

### Upload Sessions (SaaS mode)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/upload-sessions` | JWT | List user's upload sessions (paginated) |
| GET | `/api/upload-sessions/{id}` | JWT | Get full session with all cards |
| POST | `/api/upload-sessions` | JWT | Create new upload session |
| PUT | `/api/upload-sessions/{id}` | JWT | Update session metadata/settings |
| DELETE | `/api/upload-sessions/{id}` | JWT | Delete session + all cards |
| POST | `/api/upload-sessions/{id}/cards` | JWT | Batch-add cards to session |
| PUT | `/api/upload-sessions/{id}/cards/{cardId}` | JWT | Update a single card |
| PUT | `/api/upload-sessions/{id}/cards` | JWT | Bulk update multiple cards |
| DELETE | `/api/upload-sessions/{id}/cards/{cardId}` | JWT | Remove a card |

### System

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Health check |
