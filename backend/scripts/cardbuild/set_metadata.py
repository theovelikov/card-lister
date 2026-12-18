"""Set metadata constants shared by card DB scripts.

Extracted verbatim from scripts/build_card_db.py (which re-exports them).
"""

# Sets keyed by TCGPlayer productId (id "{set_id}-p{productId}") because many
# distinct cards share a normalized card number.  The supplemental pass only
# seeds collapsed number-keyed rows for these; rebuild_catchall_sets.py re-keys
# them.  Once p-keyed rows exist, the seed must never run again — a re-seed
# adds number-keyed shadow duplicates alongside the p-keyed rows.
PRODUCTID_KEYED_SET_IDS = frozenset({"ble", "dke", "mcap", "ppsc", "tcgc"})

# Sets available on TCGCSV/TCGPlayer but not yet in the GitHub pokemon-tcg-data repo.
# These are fetched as a supplemental step after the main GitHub import.
# NOTE: Only include sets NOT already present in the GitHub source. Sets like me1,
# me2, me2pt5, me3, rsv10pt5, zsv10pt5 are already imported from GitHub.
TCGCSV_SUPPLEMENTAL_SETS = [
    # Mega Evolution era
    {
        "group_id": 24461,
        "set_id": "mee",
        "set_name": "Mega Evolution Energies",
        "abbreviation": "MEE",
        "series": "Mega Evolution",
    },
    {
        "group_id": 24451,
        "set_id": "mep",
        "set_name": "Mega Evolution Promo",
        "abbreviation": "MEP",
        "series": "Mega Evolution",
    },
    {"group_id": 24655, "set_id": "me4", "set_name": "Chaos Rising", "abbreviation": "CRI", "series": "Mega Evolution"},
    {
        "group_id": 24688,
        "set_id": "me5",
        "set_name": "Pitch Black",
        "abbreviation": "PBL",
        "series": "Mega Evolution",
        "release_date": "2026/07/17",
    },
    # Classic / collectible sets
    {"group_id": 1663, "set_id": "bss", "set_name": "Base Set (Shadowless)", "abbreviation": "BSS", "series": "Base"},
    {"group_id": 648, "set_id": "si", "set_name": "Southern Islands", "abbreviation": "SI", "series": "Other"},
    # Trading Card Game Classic: 3 decks reuse identical printed numbers, so this
    # supplemental pass only seeds collapsed rows; rebuild_catchall_sets.py re-keys
    # it by productId into the full 102 cards (same pattern/caveat as ble/mcap/ppsc).
    {
        "group_id": 23323,
        "set_id": "tcgc",
        "set_name": "Trading Card Game Classic",
        "abbreviation": "CL",
        "series": "Other",
    },
    # McDonald's promos
    {
        "group_id": 23306,
        "set_id": "mcd23",
        "set_name": "McDonald's Promos 2023",
        "abbreviation": "M23",
        "series": "Other",
    },
    {
        "group_id": 24163,
        "set_id": "mcd24",
        "set_name": "McDonald's Promos 2024",
        "abbreviation": "M24",
        "series": "Other",
    },
    # Starter / bundle sets
    {"group_id": 2776, "set_id": "fpp", "set_name": "First Partner Pack", "abbreviation": "FPP", "series": "Other"},
    {
        "group_id": 3179,
        "set_id": "ttbb",
        "set_name": "Trick or Trade BOOster Bundle",
        "abbreviation": "TTBB",
        "series": "Other",
    },
    {
        "group_id": 23266,
        "set_id": "ttbb23",
        "set_name": "Trick or Trade BOOster Bundle 2023",
        "abbreviation": "TTBB23",
        "series": "Other",
    },
    {
        "group_id": 23561,
        "set_id": "ttbb24",
        "set_name": "Trick or Trade BOOster Bundle 2024",
        "abbreviation": "TTBB24",
        "series": "Other",
    },
    # Miscellaneous / promo sets
    {
        "group_id": 2374,
        "set_id": "mcap",
        "set_name": "Miscellaneous Cards & Products",
        "abbreviation": "MCAP",
        "series": "Other",
    },
    {
        "group_id": 24584,
        "set_id": "fpc26",
        "set_name": "First Partner Collection 2026",
        "abbreviation": "FPC26",
        "series": "Other",
    },
    {"group_id": 2289, "set_id": "ble", "set_name": "Blister Exclusives", "abbreviation": "BLE", "series": "Other"},
    # Theme/starter-deck-only printings — overwhelmingly the NON-holo version of
    # a base set's holo rare (e.g. Ampharos 40/114 from XY Steam Siege's Ring of
    # Lightning deck). Same artwork as the base card, so it is productId-keyed
    # and surfaced as a reprint twin rather than indexed.
    {"group_id": 1840, "set_id": "dke", "set_name": "Deck Exclusives", "abbreviation": "DKE", "series": "Other"},
    {
        "group_id": 24493,
        "set_id": "sample",
        "set_name": "e-Reader Sample Cards",
        "abbreviation": "SAMPLE",
        "series": "Other",
    },
    {"group_id": 2214, "set_id": "kwbp", "set_name": "Kids WB Promos", "abbreviation": "KWBP", "series": "Other"},
    {
        "group_id": 2155,
        "set_id": "ccp",
        "set_name": "Countdown Calendar Promos",
        "abbreviation": "CCP",
        "series": "Other",
    },
    {
        "group_id": 2205,
        "set_id": "pwcp",
        "set_name": "Pikachu World Collection Promos",
        "abbreviation": "PWCP",
        "series": "Other",
    },
    {
        "group_id": 2332,
        "set_id": "ppp",
        "set_name": "Professor Program Promos",
        "abbreviation": "PPP",
        "series": "Other",
    },
    {
        "group_id": 2282,
        "set_id": "wcd",
        "set_name": "World Championship Decks",
        "abbreviation": "WCD",
        "series": "Other",
    },
    {
        "group_id": 24529,
        "set_id": "ppt",
        "set_name": "Player Placement Trainer Promos",
        "abbreviation": "PPT",
        "series": "Other",
    },
    {
        "group_id": 22880,
        "set_id": "ppsc",
        "set_name": "Prize Pack Series Cards",
        "abbreviation": "PPSC",
        "series": "Other",
    },
    # Battle Academy / Trainer Kit / starter sets
    {"group_id": 2686, "set_id": "bta", "set_name": "Battle Academy", "abbreviation": "BTA", "series": "Other"},
    {"group_id": 3051, "set_id": "ba22", "set_name": "Battle Academy 2022", "abbreviation": "BA22", "series": "Other"},
    {"group_id": 23520, "set_id": "ba24", "set_name": "Battle Academy 2024", "abbreviation": "BA24", "series": "Other"},
    {
        "group_id": 2069,
        "set_id": "smk1",
        "set_name": "SM Trainer Kit: Lycanroc & Alolan Raichu",
        "abbreviation": "SMK1",
        "series": "Sun & Moon",
    },
    {
        "group_id": 2208,
        "set_id": "smk2",
        "set_name": "SM Trainer Kit: Alolan Sandslash & Alolan Ninetales",
        "abbreviation": "SMK2",
        "series": "Sun & Moon",
    },
    {
        "group_id": 1533,
        "set_id": "xytkbw",
        "set_name": "XY Trainer Kit: Bisharp & Wigglytuff",
        "abbreviation": "XYTKBW",
        "series": "XY",
    },
    {
        "group_id": 1532,
        "set_id": "xytksn",
        "set_name": "XY Trainer Kit: Sylveon & Noivern",
        "abbreviation": "XYTKSN",
        "series": "XY",
    },
    {
        "group_id": 1796,
        "set_id": "xytkps",
        "set_name": "XY Trainer Kit: Pikachu Libre & Suicune",
        "abbreviation": "XYTKPS",
        "series": "XY",
    },
    {
        "group_id": 23095,
        "set_id": "avtr",
        "set_name": "Ash vs Team Rocket Deck Kit",
        "abbreviation": "AVTR",
        "series": "Other",
    },
    {"group_id": 23330, "set_id": "mfb", "set_name": "My First Battle", "abbreviation": "MFB", "series": "Other"},
]
