"""Create a multi-variation bulk energy card listing on eBay.

Usage:
    # Dry run (preview XML):
    python scripts/create_energy_lot.py

    # Verify with eBay (no listing created):
    python scripts/create_energy_lot.py --verify

    # Actually create the listing:
    python scripts/create_energy_lot.py --execute

    # Override pool size (default 5000):
    python scripts/create_energy_lot.py --pool 3000 --execute

    # Sync quantities after sales:
    python scripts/create_energy_lot.py --sync --item-id 123456789
    python scripts/create_energy_lot.py --sync --item-id 123456789 --execute
"""

import asyncio
import io
import math
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import load_persisted_settings

load_persisted_settings()

import httpx
from PIL import Image

from app.services.ebay_auth import get_user_token
from app.services.ebay_images import upload_image
from app.services.ebay_trading_api import (
    add_fixed_price_item,
    build_add_fixed_price_item_xml,
)
from app.services.listing_location import ListingSetupError, require_item_location, seller_profiles

# ---------------------------------------------------------------------------
# Listing configuration
# ---------------------------------------------------------------------------

DEFAULT_POOL = 5000

TITLE = "Pokemon 100/200/300/400/500/1K Energy Card Lot Bulk MINT - Deck Building -Crafts"

CATEGORY_ID = "261329"  # Mixed Card Lots

CONDITION_ID = 3000  # Used
CONDITION_DESC = "Cards are from Various Sets and are in MINT/NM Condition"

VARIATION_NAME = "Quantity/Size"

TIERS = [
    {"size": 100, "label": "100 Bulk Energies", "price": 9.95, "sku": "ENERGY-BULK-100"},
    {"size": 200, "label": "200 Bulk Energies", "price": 17.95, "sku": "ENERGY-BULK-200"},
    {"size": 300, "label": "300 Bulk Energies", "price": 24.95, "sku": "ENERGY-BULK-300"},
    {"size": 400, "label": "400 Bulk Energies", "price": 29.95, "sku": "ENERGY-BULK-400"},
    {"size": 500, "label": "500 Bulk Energies", "price": 34.95, "sku": "ENERGY-BULK-500"},
    {"size": 1000, "label": "1000 Bulk Energies", "price": 59.95, "sku": "ENERGY-BULK-1K"},
]

ITEM_SPECIFICS = {
    "Card Size": "Standard",
    "Autographed": "No",
    "Number of Cards": "100",
    "Material": "Card Stock",
    "Vintage": "No",
    "Language": "English",
    "Card Type": "Energy-Basic",
    "Finish": "Regular",
    "Attribute/MTG:Color": "Various",
    "Set": "Various",
    "Card Condition": "Excellent",
    "Age Level": "6+",
    "Game": "Pokémon TCG",
    "Manufacturer": "Nintendo",
    "Country/Region of Manufacture": "United States",
}

DESCRIPTION_HTML = """\
<div style="font-family: Arial, sans-serif; max-width: 800px; margin: 0 auto; padding: 20px;">
  <p style="font-size: 16px; line-height: 1.6;">
    This Pokemon card lot includes energy cards in excellent condition, perfect for
    deck building or crafting projects. The cards come from various sets and are all
    standard size with a regular finish. The colors and types of energy cards included
    are varied, making this lot perfect for any Pokemon TCG player. The cards are not
    autographed and are not considered vintage. They were manufactured by Nintendo in
    the United States and are in English language. This lot is suitable for ages 6 and
    up and is a great addition to any collection or game.
  </p>
  <p style="font-size: 14px; color: #555; margin-top: 20px;">
    Ships securely in a box with tracking.
  </p>
</div>
"""

# SVE (Scarlet & Violet Energies) — one card per type
ENERGY_CARD_URLS = [
    "https://images.pokemontcg.io/sve/1.png",  # Grass
    "https://images.pokemontcg.io/sve/2.png",  # Fire
    "https://images.pokemontcg.io/sve/3.png",  # Water
    "https://images.pokemontcg.io/sve/4.png",  # Lightning
    "https://images.pokemontcg.io/sve/5.png",  # Psychic
    "https://images.pokemontcg.io/sve/6.png",  # Fighting
    "https://images.pokemontcg.io/sve/7.png",  # Darkness
    "https://images.pokemontcg.io/sve/8.png",  # Metal
]

ENERGY_TYPE_COLORS = {
    "Grass": "#78C850",
    "Fire": "#F08030",
    "Water": "#6890F0",
    "Lightning": "#F8D030",
    "Psychic": "#F85888",
    "Fighting": "#C03028",
    "Darkness": "#705848",
    "Metal": "#B8B8D0",
}


# ---------------------------------------------------------------------------
# Image generation
# ---------------------------------------------------------------------------


async def download_energy_images() -> list[Image.Image]:
    """Download SVE energy card images."""
    images = []
    async with httpx.AsyncClient() as client:
        for url in ENERGY_CARD_URLS:
            resp = await client.get(url, timeout=15.0)
            resp.raise_for_status()
            img = Image.open(io.BytesIO(resp.content)).convert("RGBA")
            images.append(img)
    return images


def create_composite_image(cards: list[Image.Image]) -> bytes:
    """Arrange 8 energy cards in a 4x2 grid with clean styling."""
    card_w, card_h = 245, 342
    padding = 20
    border = 40

    cols, rows = 4, 2
    total_w = border * 2 + cols * card_w + (cols - 1) * padding
    total_h = border * 2 + rows * card_h + (rows - 1) * padding

    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))

    for i, card in enumerate(cards[:8]):
        card_resized = card.resize((card_w, card_h), Image.LANCZOS)
        col = i % cols
        row = i // cols
        x = border + col * (card_w + padding)
        y = border + row * (card_h + padding)
        canvas.paste(card_resized, (x, y), card_resized if card_resized.mode == "RGBA" else None)

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def create_banner_image() -> bytes:
    """Create a simple text-based banner showing the lot details."""
    from PIL import ImageDraw, ImageFont

    w, h = 1200, 400
    canvas = Image.new("RGB", (w, h), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)

    try:
        font_large = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 48)
        font_small = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 28)
    except OSError:
        font_large = ImageFont.load_default()
        font_small = font_large

    draw.text((w // 2, 80), "Pokemon Bulk Energy Cards", fill=(33, 33, 33), font=font_large, anchor="mm")
    draw.text((w // 2, 150), "MINT / Near Mint Condition", fill=(100, 100, 100), font=font_small, anchor="mm")

    types = list(ENERGY_TYPE_COLORS.items())
    swatch_size = 50
    total_swatches = len(types) * (swatch_size + 15) - 15
    start_x = (w - total_swatches) // 2
    y = 220

    for i, (name, color) in enumerate(types):
        x = start_x + i * (swatch_size + 15)
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        draw.rounded_rectangle([x, y, x + swatch_size, y + swatch_size], radius=8, fill=(r, g, b))
        draw.text(
            (x + swatch_size // 2, y + swatch_size + 20),
            name,
            fill=(80, 80, 80),
            font=ImageFont.load_default(),
            anchor="mt",
        )

    draw.text(
        (w // 2, 350), "All Energy Types Included • Various Sets", fill=(120, 120, 120), font=font_small, anchor="mm"
    )

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Quantity helpers
# ---------------------------------------------------------------------------


def compute_quantities(pool: int) -> list[dict]:
    """Build variation list with quantities derived from a shared pool."""
    variations = []
    for tier in TIERS:
        qty = pool // tier["size"]
        variations.append(
            {
                "label": tier["label"],
                "price": tier["price"],
                "quantity": max(qty, 1),
                "sku": tier["sku"],
            }
        )
    return variations


# ---------------------------------------------------------------------------
# Sync mode — recalculate quantities after sales
# ---------------------------------------------------------------------------


async def sync_quantities(item_id: str, pool: int, execute: bool) -> None:
    """Fetch sold counts and revise variation quantities."""
    from xml.etree import ElementTree

    from app.services.ebay_trading_xml import (
        EBAY_XML_NS,
        parse_ack,
        trading_headers,
        trading_url,
        xml_text,
    )

    token = await get_user_token()
    if not token:
        print("ERROR: Not connected to eBay.")
        return

    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<GetItemRequest xmlns="{EBAY_XML_NS}">'
        f"<ItemID>{item_id}</ItemID>"
        "<DetailLevel>ReturnAll</DetailLevel>"
        "</GetItemRequest>"
    )

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            trading_url(),
            headers=trading_headers("GetItem", token),
            content=xml,
            timeout=30.0,
        )

    if resp.status_code != 200:
        print(f"ERROR: GetItem HTTP {resp.status_code}")
        return

    ok, err = parse_ack(resp.text)
    if not ok:
        print(f"ERROR: {err}")
        return

    root = ElementTree.fromstring(resp.text)
    ns = EBAY_XML_NS
    item_el = root.find(f"{{{ns}}}Item")
    if item_el is None:
        print("ERROR: No Item in response")
        return

    variations_el = item_el.find(f"{{{ns}}}Variations")
    if variations_el is None:
        print("ERROR: Not a variation listing")
        return

    total_cards_sold = 0
    sold_by_sku = {}
    for var_el in variations_el.findall(f"{{{ns}}}Variation"):
        sku = xml_text(var_el, "SKU")
        int(xml_text(var_el, "Quantity") or "0")
        selling = var_el.find(f"{{{ns}}}SellingStatus")
        qty_sold = 0
        if selling is not None:
            qs = selling.find(f"{{{ns}}}QuantitySold")
            qty_sold = int(qs.text) if qs is not None and qs.text else 0
        sold_by_sku[sku] = qty_sold

        tier = next((t for t in TIERS if t["sku"] == sku), None)
        if tier:
            total_cards_sold += tier["size"] * qty_sold

    remaining_pool = pool - total_cards_sold
    print(f"Pool: {pool} | Cards sold: {total_cards_sold} | Remaining: {remaining_pool}")
    print()

    revisions = []
    for tier in TIERS:
        sold = sold_by_sku.get(tier["sku"], 0)
        new_qty = max(math.floor(remaining_pool / tier["size"]), sold)
        revisions.append({"sku": tier["sku"], "label": tier["label"], "new_qty": new_qty, "sold": sold})
        available = new_qty - sold
        print(f"  {tier['label']:>22s}: qty={new_qty} (sold={sold}, available={available})")

    if not execute:
        print("\nDRY RUN — run with --execute to push changes.")
        return

    # ReviseFixedPriceItem with updated variation quantities
    var_xml = ""
    for rev in revisions:
        var_xml += (
            "<Variation>"
            f"<SKU>{rev['sku']}</SKU>"
            f"<Quantity>{rev['new_qty']}</Quantity>"
            "<VariationSpecifics>"
            "<NameValueList>"
            f"<Name>{VARIATION_NAME}</Name>"
            f"<Value>{rev['label']}</Value>"
            "</NameValueList>"
            "</VariationSpecifics>"
            "</Variation>"
        )

    revise_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<ReviseFixedPriceItemRequest xmlns="{EBAY_XML_NS}">'
        "<ErrorLanguage>en_US</ErrorLanguage>"
        "<WarningLevel>High</WarningLevel>"
        f"<Item>"
        f"<ItemID>{item_id}</ItemID>"
        f"<Variations>{var_xml}</Variations>"
        f"</Item>"
        "</ReviseFixedPriceItemRequest>"
    )

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            trading_url(),
            headers=trading_headers("ReviseFixedPriceItem", token),
            content=revise_xml,
            timeout=30.0,
        )

    ok, err = parse_ack(resp.text)
    if ok:
        print(f"\nQuantities revised successfully for item {item_id}")
    else:
        print(f"\nERROR revising quantities: {err}")


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------


async def run(*, execute: bool, verify: bool, pool: int, sync: str | None) -> None:
    if sync:
        await sync_quantities(sync, pool, execute)
        return

    try:
        location, postal_code = require_item_location()
        profiles = seller_profiles()
    except ListingSetupError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    print(f"Pool: {pool} cards\n")

    variations = compute_quantities(pool)
    print("Variations:")
    for v in variations:
        print(f"  {v['label']:>22s}  ${v['price']:>6.2f}  qty={v['quantity']}")
    print()

    # Generate images
    print("Downloading energy card images...", flush=True)
    try:
        cards = await download_energy_images()
        composite = create_composite_image(cards)
        banner = create_banner_image()
        print(f"  Generated composite ({len(composite):,} bytes) and banner ({len(banner):,} bytes)")
    except Exception as e:
        print(f"  WARNING: Image generation failed: {e}")
        print("  Proceeding without images.")
        composite = None
        banner = None

    # Upload images (only in verify/execute mode)
    picture_urls: list[str] = []
    if (verify or execute) and (composite or banner):
        print("\nUploading images to eBay...", flush=True)
        try:
            if composite:
                url = await upload_image(composite, "energy_grid.jpg")
                picture_urls.append(url)
                print(f"  Grid: {url}")
            if banner:
                url = await upload_image(banner, "energy_banner.jpg")
                picture_urls.append(url)
                print(f"  Banner: {url}")
        except Exception as e:
            print(f"  WARNING: Image upload failed: {e}")

    # Build XML
    xml = build_add_fixed_price_item_xml(
        title=TITLE,
        category_id=CATEGORY_ID,
        condition_id=CONDITION_ID,
        condition_description=CONDITION_DESC,
        description_html=DESCRIPTION_HTML,
        variations=variations,
        variation_name=VARIATION_NAME,
        picture_urls=picture_urls,
        item_specifics=ITEM_SPECIFICS,
        seller_profiles=profiles,
        location=location,
        postal_code=postal_code,
        weight_lbs=1,
        weight_oz=0,
        package_type="PackageThickEnvelope",
    )

    if not verify and not execute:
        print("\n--- Generated XML ---\n")
        # Pretty-print the XML for inspection
        from xml.dom.minidom import parseString

        try:
            print(parseString(xml).toprettyxml(indent="  "))
        except Exception:
            print(xml)
        print("\nDRY RUN — no API call made.")
        print("  --verify   Validate with eBay (no listing created)")
        print("  --execute  Create the listing")
        return

    if verify:
        print("\nVerifying with eBay (no listing will be created)...", flush=True)
        result = await add_fixed_price_item(xml, verify_only=True)
    else:
        print("\nCreating listing on eBay...", flush=True)
        result = await add_fixed_price_item(xml, verify_only=False)

    print(f"\nResult: {result['status']}")
    if result.get("item_id"):
        print(f"Item ID: {result['item_id']}")
        print(f"URL: https://www.ebay.com/itm/{result['item_id']}")
    if result.get("fees"):
        print("Fees:")
        for name, val in result["fees"].items():
            print(f"  {name}: {val}")
    if result.get("error"):
        print(f"Error: {result['error']}")
    if result.get("raw"):
        print(f"\nRaw response:\n{result['raw']}")


def main():
    execute = "--execute" in sys.argv
    verify = "--verify" in sys.argv
    pool = DEFAULT_POOL
    sync = None

    for i, arg in enumerate(sys.argv):
        if arg == "--pool" and i + 1 < len(sys.argv):
            pool = int(sys.argv[i + 1])
        if arg == "--sync":
            sync = ""
        if arg == "--item-id" and i + 1 < len(sys.argv):
            sync = sys.argv[i + 1]

    if sync == "":
        print("ERROR: --sync requires --item-id <id>")
        sys.exit(1)

    asyncio.run(run(execute=execute, verify=verify, pool=pool, sync=sync))


if __name__ == "__main__":
    main()
