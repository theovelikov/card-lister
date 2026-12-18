"""OCR of the Magic: The Gathering collector info line.

Modern MTG cards (M15 frame onward, July 2014+) print a machine-readable info
block in the bottom-left corner, in the Latin alphabet regardless of the card's
language:

    Pre-March-of-the-Machine (2014 – early 2023):
        047/277 U          <- collector number / set total + rarity letter
        MID • EN           <- set code, separator, language code

    March of the Machine onward (April 2023+):
        R 0123             <- rarity letter first, 4-digit zero-padded number
        MOM • EN           <- (no denominator)

Pre-M15 frames (1997 – mid 2014) have no such block at all: no set code, no
language, and the collector number rides at the end of the copyright line —

        ™ & © 2013 Wizards of the Coast 183/249

— which is the only thing separating an original printing from a later
same-artwork reprint, so it is parsed here too.

The separator between set code and language is '•' for nonfoil and '★' for
traditional foil — the only foil indicator (a foil shares its nonfoil twin's
collector number). Star detection through Tesseract is best-effort.

This module extracts {collector_number, total, rarity_letter, set_code,
lang_code, foil} with tolerant regexes so a partial read is still useful as a
reranking signal.

At scan resolution the info line is only ~10px tall, and Tesseract routinely
reads its digits as letters (1->i/l/t, 3/4/8/9->s, 6->e, 0->o).  A general pass
therefore cannot be trusted for the collector number, so the number is read by a
separate digits-only pass (``tessedit_char_whitelist``) over several upscaled
binarisations; every ``number/total`` pair any variant agrees on is kept in
``number_candidates`` for the matcher to arbitrate against the artwork phash.
"""

from __future__ import annotations

import logging
import re

from PIL import Image

from app.services.ocr import _TESS_TIMEOUT
from app.services.tesseract import pytesseract, tesseract_available

logger = logging.getLogger(__name__)

# Printed language code (on the card) → Scryfall language code.
PRINTED_LANG_TO_SCRYFALL: dict[str, str] = {
    "EN": "en",
    "SP": "es",
    "ES": "es",
    "FR": "fr",
    "DE": "de",
    "IT": "it",
    "PT": "pt",
    "JP": "ja",
    "JA": "ja",
    "KR": "ko",
    "KO": "ko",
    "RU": "ru",
    "CS": "zhs",
    "CT": "zht",
    "PH": "ph",
}

_RARITY_LETTERS = "CURMPLSTB"

# Grammar A: number/total + optional rarity  ("047/277 U", "RNA 12/259 M")
_LINE_A = re.compile(
    rf"(?P<number>[A-Z]{{0,3}}\d{{1,4}})\s*/\s*(?P<total>[A-Z]{{0,3}}\d{{1,4}})\s*(?P<rarity>[{_RARITY_LETTERS}])?",
    re.IGNORECASE,
)
# Grammar B: rarity letter first, 3-4 digit zero-padded number ("M 0123")
_LINE_B = re.compile(rf"\b(?P<rarity>[{_RARITY_LETTERS}])\s+(?P<number>\d{{3,4}})\b")
# Set code + language line ("MID • EN", "MID*EN", "MID EN"), matched one line at
# a time so a code can never be assembled across the number line above it.  The
# star/bullet between them is captured so foil (★) is distinguishable from
# nonfoil (•).  The code tolerates spaces between glyphs ("E O 1 • EN") because
# Tesseract splits the wide-tracked Beleren caps at scan resolution.
_SET_LANG = re.compile(
    r"(?P<setcode>[A-Z0-9]+(?:[ \t][A-Z0-9]+)*)[ \t]*(?P<sep>[^A-Za-z0-9\s]{0,2})[ \t]*(?P<lang>[A-Z]{2})\b"
)
# Upper bound on the glued-together set-code token handed to the matcher, which
# windows it to find the real three-glyph code inside.
_SET_CODE_MAX_LEN = 12
# Digits-only pass: a bare "number/total" pair, both sides free of stray digits.
_NUM_PAIR = re.compile(r"(?<!\d)(?P<number>\d{1,4})\s*/\s*(?P<total>\d{1,4})(?!\d)")
# Digits-only pass, totalless frames: a four-digit number padded with a leading
# zero, standing alone. Only the info line prints one — see parse_padded_numbers.
_PADDED_NUMBER = re.compile(r"(?<!\d)(?P<number>0\d{3})(?![\d/])")
# Pre-M15 copyright line: a four-digit year, the publisher credit, then the
# collector pair.  The credit is required as an anchor — without it any two
# numbers in the crop would qualify — but is matched only as "some word", since
# Tesseract renders 'Wizards of the Coast' as 'Wizards of the Goast' as often as
# not.  The pair's slash is a hairline at scan resolution and frequently drops
# out, so whitespace is accepted as a separator; that is safe here only because
# the year and credit pin the match to the copyright line.
_COPYRIGHT_PAIR = re.compile(
    r"(?:19|20)\d{2}\s*[^\d\n]*?[A-Za-z]{4,}[^\d\n]*?(?P<number>\d{1,4})\s*[/\\| \t]\s*(?P<total>\d{1,4})(?!\d)"
)
# No MTG set prints a total anywhere near this; the largest is 383. The bound
# exists to reject the copyright year, which the digits-only pass otherwise
# pairs with a stray digit ("11/2013") and reports as a collector number.
_MAX_SET_TOTAL = 999

# --- copyright line, read on its own ---------------------------------------
#
# The info-block crop above is cut at 66% of the card's width, because that is
# where the M15 block ends. The copyright line is centred, so its collector
# number sits past that cut — which is why a pre-M15 card's only machine
# readable identity was being thrown away before Tesseract ever saw it. The
# line is read from its own crop instead, located rather than guessed: at scan
# resolution its glyphs are 7px tall, and a crop holding one line reads where a
# crop holding three reads as noise.
_COPYRIGHT_SEARCH_TOP = 0.87
# Half-height of the crop taken around a located row, as a fraction of the card.
_COPYRIGHT_LINE_HALF = 0.011
# Text rows tried, bottom-most first. The bottom-most row is the copyright line
# on a clean extraction; a second is tried because a textured old-frame border
# can put a noise peak below it.
_COPYRIGHT_ROWS_TRIED = 2
# (upscale, morphological kernel as a fraction of the upscaled crop height,
# which hat filter, psm) of each read taken of a located line.
#
# The filter is what makes this line readable at all. It is 7px of type sitting
# on printed artwork — white on a Worldwake rock face, black on Conspiracy's red
# marble — and a threshold over that crop, however scaled, keeps as much of the
# texture as of the glyphs. A hat filter keeps only detail finer than its kernel:
# the top hat the bright strokes, the black hat the dark ones, and the frame
# under them goes flat. Both are run because which one holds the type is a
# property of the frame, not of the card, and their disagreement is what the vote
# below is made of; the kernel and the scale vary for the same reason.
#
# The two tight-kernel black hats at the end are for the line printed *on* the
# frame's texture rather than on a flat border. A kernel half the crop's height
# spans several glyphs, so the marble's own grain survives the filter and Otsu
# splits '147/210' along it into '14 2/2 10'; a kernel a third that size passes
# nothing coarser than a stroke, and the same line reads whole. Two scales of it
# are run because the grain is at a different pitch on every scan.
_COPYRIGHT_VARIANTS = (
    (4, 0.5, "tophat", 7),
    (4, 0.5, "tophat", 6),
    (4, 1.0, "tophat", 7),
    (4, 1.0, "tophat", 6),
    (5, 0.5, "tophat", 7),
    (5, 1.0, "tophat", 7),
    (4, 0.5, "blackhat", 6),
    (4, 1.0, "blackhat", 6),
    (5, 0.3, "blackhat", 6),
    (8, 0.3, "blackhat", 7),
)
# Reads that must agree before a copyright number is believed.
_COPYRIGHT_MIN_VOTES = 2

# These reads are taken with letters allowed, unlike the info block's. A digits
# only whitelist cannot help here: the line is mostly publisher boilerplate, and
# forcing 'Wizards of the Coast, Inc.' to come back as digits glues a dozen of
# them onto the collector number and dissolves the year that anchors it. Spelling
# the words as words is what leaves the number standing on its own.
#
# The year is the first anchor: it is the one thing on the line whose shape is
# known in advance, and it separates the collector number from the rules text and
# the power/toughness box that a mislocated crop would otherwise offer up.
_COPYRIGHT_YEAR = re.compile(r"(?:19|20)\d{2}")
# The pair. A real separator is required — the glyphs run '138/145', and reading
# them without one gives '138445', which would otherwise parse as 1384/45. Which
# separator survives is not worth predicting ('204,920', '147-210', '245 274'),
# so any single punctuation mark or a space will do.
_COPYRIGHT_PAIR_TAIL = re.compile(r"(?<!\d)(?P<number>\d{1,4})\s*(?:[/\\|,.:;-]\s*|\s)(?P<total>\d{1,4})(?!\d)")
# A number with no denominator beside it — a Dominaria Remastered retro-frame
# Mountain reads '2023 Wizards of the Coast 409', because '409/261' would be a
# lie. Only read after a year, and only past _COPYRIGHT_MIN_SOLO: every card
# that prints its number this way is numbered past its set's printed total.
_COPYRIGHT_SOLO_TAIL = re.compile(r"(?<!\d)(?P<number>\d{2,4})(?!\d)")
# The publisher credit, which stands in for the year when the year does not
# survive. Conspiracy's line reads '20 PGi atus inf the Coast, 147/210' about as
# often as it reads its date — the collector number is legible there and the
# year is not, and some word of the boilerplate is what says the crop is on the
# copyright line rather than on artwork.
_COPYRIGHT_CREDIT = re.compile(r"[A-Za-z]{4,}")
# Magic's first printing year, and the bound that rejects a mangled one: '1932'
# and '2042' are what a smeared '1993' and '2014' come back as, and a line whose
# year did not survive is a line whose year must not be used to date a printing.
_COPYRIGHT_MIN_YEAR = 1993
_COPYRIGHT_MAX_YEAR = 2035
# Smallest number a totalless copyright line can be printing. A card prints its
# number without a denominator because the number runs past the set's printed
# total, which no card below three digits does — so a low bare number is the
# credit's last glyph read as a digit, not a collector number.
_COPYRIGHT_MIN_SOLO = 100

_STAR_CHARS = set("*★xX✦✶＊")


def _normalize_number(num: str) -> str:
    """Normalize a collector number for matching: strip leading zeros on digits."""
    num = num.strip()
    return str(int(num)) if num.isdigit() else num.lower()


def _crop_info_block(card_image: Image.Image) -> Image.Image:
    """Crop the bottom-left info block (collector number + set/lang lines)."""
    w, h = card_image.size
    left = 0
    right = int(w * 0.66)
    top = int(h * 0.86)
    bottom = h
    return card_image.crop((left, top, right, bottom))


# Upscale target for the cropped info block. The two printed lines occupy ~10px
# of a 600px-wide scan; Tesseract needs roughly 30px of x-height to separate the
# Beleren digits, so the block is resized to this height before binarisation.
_UPSCALE_TARGET_H = 420

# Quiet margin added around each binarisation, in upscaled pixels.
#
# The block is cropped from the card's left edge, and card extraction trims that
# edge tight enough that the info line's first glyph can end up touching it.
# Tesseract will not read a glyph flush against the image boundary — it drops it
# silently, and it drops it from both lines at once, because they share the
# margin: 'VOW • EN' came back as 'OW EN' above '224/277' read as '24/277', and
# a set code that resolves to nothing switches off every rescue downstream of it.
_QUIET_MARGIN = 24


def _quiet_zone(binary):
    """Surround a binarisation with background, so no glyph touches the edge.

    Which value counts as background flips with the polarity being tried, so it
    is read off the image rather than assumed: over the lower half — the strip
    the two printed lines actually sit in — background outweighs text whichever
    way round this variant put them.
    """
    import cv2

    strip = binary[binary.shape[0] // 2 :, :]
    background = 255 if strip.mean() > 127 else 0
    m = _QUIET_MARGIN
    return cv2.copyMakeBorder(binary, m, m, m, m, cv2.BORDER_CONSTANT, value=background)


def _binarisations(region: Image.Image) -> list:
    """Upscaled black-on-white variants of the info block, best-effort each.

    The info bar is white-on-black on the M15 frame and black-on-white on the
    older ones, and its local contrast varies with the artwork bleeding into the
    crop — so both polarities are tried, each with and without CLAHE.
    """
    import cv2
    import numpy as np

    w, h = region.size
    scale = max(3, round(_UPSCALE_TARGET_H / max(h, 1)))
    up = region.resize((w * scale, h * scale), Image.LANCZOS)
    gray = cv2.cvtColor(np.array(up.convert("RGB")), cv2.COLOR_RGB2GRAY)

    out = []
    for invert in (True, False):
        g = cv2.bitwise_not(gray) if invert else gray
        _, otsu = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        out.append(_quiet_zone(otsu))
        equalised = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(g)
        _, otsu_eq = cv2.threshold(equalised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        out.append(_quiet_zone(otsu_eq))
    return out


def _run_tesseract(binaries: list, config: str) -> str:
    texts: list[str] = []
    for binary in binaries:
        try:
            texts.append(pytesseract.image_to_string(Image.fromarray(binary), config=config, timeout=_TESS_TIMEOUT))
        except (RuntimeError, OSError):
            continue
    return "\n".join(texts)


def _ocr_text(region: Image.Image) -> str:
    """OCR the info block with psm 6 (uniform block of text)."""
    if not tesseract_available():
        return ""
    return _run_tesseract(_binarisations(region), "--psm 6")


def _ocr_digits(region: Image.Image) -> str:
    """OCR the info block restricted to digits and '/'.

    Letters cannot be emitted at all, so a misread digit stays a digit instead
    of turning into the 'wit7'/'pis2' garbage a general pass produces — which
    then resolved to a real but wrong card via its digit core.
    """
    if not tesseract_available():
        return ""
    binaries = _binarisations(region)
    digits_only = "-c tessedit_char_whitelist=0123456789/"
    # psm 6 reads the block as lines; psm 11 finds sparse text when the crop
    # catches only part of the bar.
    return (
        _run_tesseract(binaries, f"--psm 6 {digits_only}") + "\n" + _run_tesseract(binaries, f"--psm 11 {digits_only}")
    )


def parse_number_candidates(digits_text: str) -> list[tuple[str, str]]:
    """Rank ``(number, total)`` pairs seen in the digits-only OCR text.

    Each binarisation votes; pairs seen by more variants sort first. The reader
    downstream tries them in order against the artwork phash rather than
    committing to the single most frequent read.

    Votes alone are not enough, because the leading digit is the one clipped by
    the crop or swallowed by the frame border: a card printed ``279/289`` was
    read as ``79/289`` by three binarisations and correctly by one, so the
    majority named a real but different card. A read that is the tail of a
    longer read is therefore taken as that longer read truncated, and sorts
    after it whatever the vote — the leading digit is evidence of itself, while
    its absence is equally consistent with the digit being cut off.
    """
    votes: dict[tuple[str, str], int] = {}
    for m in _NUM_PAIR.finditer(digits_text or ""):
        number = _normalize_number(m.group("number"))
        total = _normalize_number(m.group("total"))
        # The printed number never exceeds the set total, and no set total is
        # four digits; a pair that violates either is a split read ("2073/210")
        # or the copyright year ("11/2013"), not a collector number.
        if not number.isdigit() or not total.isdigit() or int(number) > int(total):
            continue
        if int(total) > _MAX_SET_TOTAL:
            continue
        votes[(number, total)] = votes.get((number, total), 0) + 1

    seen_numbers = {number for number, _ in votes}

    def truncated(number: str) -> bool:
        return any(other != number and other.endswith(number) for other in seen_numbers)

    return [pair for pair, _ in sorted(votes.items(), key=lambda kv: (truncated(kv[0][0]), -kv[1]))]


def parse_padded_numbers(digits_text: str) -> list[str]:
    """Rank the zero-padded collector numbers seen in the digits-only OCR text.

    Sets from Wilds of Eldraine onward print no set total at all: where a 2015
    frame prints ``153/266``, these print ``C 0153`` — a rarity letter and the
    number padded to four digits. There is no slash for :func:`_NUM_PAIR` to
    anchor on, so those cards used to reach the matcher with no number, or with
    a pair assembled out of two unrelated fragments of the crop.

    The padding is the anchor instead, and a strict one: nothing else in this
    crop prints a leading zero. A bare digit run cannot be read this way — that
    is the number-only fallback that mined the copyright strip for digits and
    was wrong 94% of the time — but ``0153`` is the info line or it is nothing.

    Ranked by how many binarisations agreed, as the pair reader does.
    """
    votes: dict[str, int] = {}
    for m in _PADDED_NUMBER.finditer(digits_text or ""):
        number = _normalize_number(m.group("number"))
        votes[number] = votes.get(number, 0) + 1
    return sorted(votes, key=lambda n: -votes[n])


def parse_copyright_pair(text: str) -> tuple[str, str] | None:
    """The ``(number, total)`` a pre-M15 copyright line prints, if it reads.

    Matched one line at a time so the year can never be glued to digits from the
    line above it, and ranked by how many binarisations agreed — the same vote
    the digits-only pass uses, for the same reason.
    """
    votes: dict[tuple[str, str], int] = {}
    for line in (text or "").splitlines():
        m = _COPYRIGHT_PAIR.search(line)
        if not m:
            continue
        number = _normalize_number(m.group("number"))
        total = _normalize_number(m.group("total"))
        if int(number) > int(total) or int(total) > _MAX_SET_TOTAL:
            continue
        votes[(number, total)] = votes.get((number, total), 0) + 1
    if not votes:
        return None
    return max(votes, key=lambda pair: votes[pair])


def _text_row_centres(card_image: Image.Image) -> list[int]:
    """Rows of the card's bottom-most lines of text, bottom-most first.

    Printed text is the only thing down here that varies fast *along* a row, so
    rows are scored by horizontal gradient: a line of glyphs stands out against
    both the flat card border below it and the slow wash of the frame's texture.
    The profile is smoothed over one glyph height, which turns each line into a
    single peak — an old frame's speckled border out-scores a line of 7px text
    on any single row, but never over a whole line's worth of them.
    """
    import cv2
    import numpy as np

    w, h = card_image.size
    top = int(h * _COPYRIGHT_SEARCH_TOP)
    gray = cv2.cvtColor(np.array(card_image.convert("RGB")), cv2.COLOR_RGB2GRAY).astype(np.float32)
    strip = gray[top:, int(w * 0.15) : int(w * 0.85)]
    if strip.size == 0:
        return []
    profile = np.abs(np.diff(strip, axis=1)).sum(axis=1)
    if profile.max() <= 0:
        return []
    kernel = max(3, round(h * 0.006) | 1)
    profile = np.convolve(profile / profile.max(), np.ones(kernel) / kernel, mode="same")

    separation = max(3, round(h * 0.012))
    rows: list[int] = []
    for i in range(len(profile) - 2, 0, -1):
        if profile[i] < 0.5 * profile.max():
            continue
        if profile[i] < profile[i - 1] or profile[i] < profile[i + 1]:
            continue
        if all(abs(top + i - r) >= separation for r in rows):
            rows.append(top + i)
        if len(rows) >= _COPYRIGHT_ROWS_TRIED:
            break
    return rows


def _crop_copyright_line(card_image: Image.Image, row: int) -> Image.Image:
    """Crop one located text row, wide enough to hold the whole printed line."""
    w, h = card_image.size
    half = int(h * _COPYRIGHT_LINE_HALF)
    return card_image.crop((int(w * 0.15), max(0, row - half), int(w * 0.90), min(h, row + half + 1)))


def _hat_filtered(gray, kernel_fraction: float, kind: str):
    """One located line with everything coarser than its type filtered away.

    ``tophat`` keeps bright detail, ``blackhat`` dark detail; both leave the
    frame — texture, borders, the gradient across a foil — at a flat zero, which
    is what lets Otsu split 7px glyphs it would otherwise threshold along with
    the artwork they sit on. Returned black-on-white with a quiet margin, the
    two things Tesseract wants of any crop.
    """
    import cv2

    size = max(9, int(gray.shape[0] * kernel_fraction) | 1)
    element = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
    op = cv2.MORPH_TOPHAT if kind == "tophat" else cv2.MORPH_BLACKHAT
    hat = cv2.morphologyEx(gray, op, element)
    binary = cv2.bitwise_not(cv2.threshold(hat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    m = _QUIET_MARGIN
    return cv2.copyMakeBorder(binary, m, m, m, m, cv2.BORDER_CONSTANT, value=255)


def _copyright_reads(region: Image.Image) -> list[str]:
    """Reads of one located line, one per preprocessing variant.

    Kept as separate strings rather than joined: what makes a read of this line
    believable is that variants independently agree on it, and joining them
    would lose which glyphs came from the same pass.
    """
    import cv2
    import numpy as np

    grays: dict[int, object] = {}
    prepared: dict[tuple[int, float, str], object] = {}
    reads: list[str] = []
    for scale, kernel_fraction, kind, psm in _COPYRIGHT_VARIANTS:
        try:
            if scale not in grays:
                up = region.resize((region.width * scale, region.height * scale), Image.LANCZOS)
                grays[scale] = cv2.cvtColor(np.array(up.convert("RGB")), cv2.COLOR_RGB2GRAY)
            key = (scale, kernel_fraction, kind)
            if key not in prepared:
                prepared[key] = _hat_filtered(grays[scale], kernel_fraction, kind)
            reads.append(
                pytesseract.image_to_string(
                    Image.fromarray(prepared[key]), config=f"--psm {psm}", timeout=_TESS_TIMEOUT
                )
            )
        except (RuntimeError, OSError, ValueError):
            continue
    return reads


def _copyright_read(text: str) -> tuple[str, str | None, str | None] | None:
    """``(number, total, year)`` from one read of a copyright line.

    Everything before the last year is publisher boilerplate; the collector
    number is what the line ends with. The year is preferred as the anchor, but
    not required — it degrades at least as often as the number does, and a line
    that still spells a word of the credit is still this line and not artwork.
    """
    line = text or ""
    years = [m for m in _COPYRIGHT_YEAR.finditer(line) if _COPYRIGHT_MIN_YEAR <= int(m.group(0)) <= _COPYRIGHT_MAX_YEAR]
    if not years and not _COPYRIGHT_CREDIT.search(line):
        return None
    year = years[-1].group(0) if years else None
    tail = line[years[-1].end() :] if years else line

    # Last pair on the line: the collector number is the last thing printed on
    # it, and anything ahead of it is a date or a trademark line the boilerplate
    # runs together with.
    pairs = [
        m
        for m in _COPYRIGHT_PAIR_TAIL.finditer(tail)
        if 0 < int(m.group("number")) <= int(m.group("total")) <= _MAX_SET_TOTAL
    ]
    if pairs:
        return _normalize_number(pairs[-1].group("number")), _normalize_number(pairs[-1].group("total")), year
    if not year:
        return None
    solo = next((m for m in _COPYRIGHT_SOLO_TAIL.finditer(tail) if int(m.group("number")) >= _COPYRIGHT_MIN_SOLO), None)
    return (_normalize_number(solo.group("number")), None, year) if solo else None


def parse_copyright_line(reads: list[str]) -> dict | None:
    """What the reads of one copyright line agree the card is numbered, or None.

    The number is voted on by itself and the denominator separately, because
    they do not fail together: 'Wizards of the Coast, Inc. 204/350' comes back
    with 204 intact from six variants and its 350 spelled 390, 720 and 920 by
    three of them. Handing the matcher the most-agreed number with whichever
    total happened to ride along would then have it look for a set printing /390.

    So every ``(number, total)`` a read produced is kept, ranked, and left for
    the matcher to check against the sets it knows — and ``total`` is filled only
    when the reads that agreed on the number also agreed on a denominator.
    """
    votes: dict[tuple[str, str | None, str | None], int] = {}
    for text in reads:
        for line in (text or "").splitlines():
            read = _copyright_read(line)
            if read:
                votes[read] = votes.get(read, 0) + 1
    if not votes:
        return None

    numbers: dict[str, int] = {}
    for (number, _total, _year), n in votes.items():
        numbers[number] = numbers.get(number, 0) + n
    # A number another read saw more of is that read with its leading digits
    # lost — the thin '1's of '112/249' drop out of four variants and leave
    # '2/240' agreed on by all of them. The longer read rarely has the votes to
    # win outright, but it is enough to disqualify its own truncation.
    numbers = {
        number: n for number, n in numbers.items() if not any(o != number and o.endswith(number) for o in numbers)
    }
    agreed = {number: n for number, n in numbers.items() if n >= _COPYRIGHT_MIN_VOTES}
    if not agreed:
        return None

    # Ties go to the longer read. Both numbers of a tie come off the same printed
    # glyphs, and the way this line fails is that a filter splits them: '147/210'
    # read as '14 2/2 10' offers '2' over '10' as readily as the whole pair, and
    # counting votes alone let the fragment win a coin toss for the number the
    # matcher searches on.
    ranked = sorted(agreed, key=lambda number: (-agreed[number], -len(number)))
    best = ranked[0]
    pairs: dict[tuple[str, str], int] = {}
    totals: dict[str, int] = {}
    years: dict[str, int] = {}
    for (number, total, year), n in votes.items():
        if number not in agreed:
            continue
        if total:
            pairs[(number, total)] = pairs.get((number, total), 0) + n
        if number != best:
            continue
        if total:
            totals[total] = totals.get(total, 0) + n
        if year:
            years[year] = years.get(year, 0) + n
    return {
        "collector_number": best,
        "total": max(totals, key=lambda t: totals[t]) if totals else None,
        "copyright_year": max(years, key=lambda y: years[y]) if years else None,
        "number_candidates": ranked,
        "pair_candidates": sorted(pairs, key=lambda pair: -pairs[pair]),
    }


def read_copyright_line(card_image: Image.Image) -> dict | None:
    """Read the collector number off the card's printed copyright line."""
    if not tesseract_available():
        return None
    for row in _text_row_centres(card_image):
        parsed = parse_copyright_line(_copyright_reads(_crop_copyright_line(card_image, row)))
        if parsed:
            return parsed
    return None


def _parse_set_and_lang(text: str, result: dict) -> None:
    """Fill set_code / lang_code / foil from the ``SET • LANG`` line.

    Every binarisation of the crop contributes its own read, so the text holds
    several copies of the real line plus whatever the artwork bleeding into the
    crop was read as letters. Taking the first read let a single noise line win:
    a Time Spiral Remastered scan whose smeared rules text read '...ALLUEC VISES'
    was taken as set VIS, language ES and matched to the Spanish printing, while
    four clean reads of 'TSR • EN' sat below it. So the readings vote, and the
    one the most binarisations agree on wins.
    """
    votes: dict[tuple[str, str], int] = {}
    firsts: dict[tuple[str, str], tuple[int, str]] = {}

    for index, line in enumerate(text.splitlines()):
        for sm in _SET_LANG.finditer(line):
            lang_printed = sm.group("lang").upper()
            if lang_printed not in PRINTED_LANG_TO_SCRYFALL:
                continue
            setcode = sm.group("setcode").upper().replace(" ", "").replace("\t", "")
            # Reject a false hit where the "set code" is actually the rarity/number line.
            if setcode.isdigit():
                continue
            # Noise from the rest of the line often stays glued to the code; the
            # matcher's fuzzy resolve finds the real code inside the token.
            key = (setcode[-_SET_CODE_MAX_LEN:], PRINTED_LANG_TO_SCRYFALL[lang_printed])
            votes[key] = votes.get(key, 0) + 1
            firsts.setdefault(key, (index, sm.group("sep") or ""))
            break

    if not votes:
        return

    # Most agreed-on read; ties go to the one seen earliest, as before.
    ranked = sorted(votes, key=lambda k: (-votes[k], firsts[k][0]))
    best = ranked[0]
    result["set_code"], result["lang_code"] = best
    # The runners-up are kept because a vote only counts binarisations, not
    # whether the token names a real set: the artist credit 'EN ♣ CHUCK LUKACS'
    # parses as a set/lang pair on more of them than the true 'LCI • EN' below
    # it. The matcher owns the set vocabulary, so it re-picks from this list —
    # the first read that resolves to a real set — and only falls back to the
    # vote when none of them do.
    result["set_code_candidates"] = [
        {"set_code": code, "lang_code": lang, "sep": firsts[(code, lang)][1]} for code, lang in ranked
    ]
    sep = firsts[best][1]
    if any(c in _STAR_CHARS for c in sep):
        result["foil"] = True
    elif sep:
        result["foil"] = False


def _empty_info(raw_text: str) -> dict:
    """A blank info-line result, for a reader to fill in what it found."""
    return {
        "collector_number": None,
        "collector_number_raw": None,
        "number_candidates": [],
        # Every ``(number, total)`` any read produced, best first. The matcher
        # owns the set vocabulary, so it is the one that can tell which of them
        # names a printing; this list is what it picks from.
        "pair_candidates": [],
        "number_suspect": False,
        # Which grammar the number came from, so the caller can tell a read
        # carrying its own corroboration from one that carries none.
        "number_source": None,
        "copyright_year": None,
        "total": None,
        "rarity_letter": None,
        "set_code": None,
        "set_code_candidates": [],
        "lang_code": None,
        "foil": None,
        "raw_text": raw_text,
    }


def parse_info_text(text: str, digits_text: str | None = None) -> dict | None:
    """Parse raw OCR text of the info block into a structured dict, or None.

    ``digits_text`` is the digits-only pass over the same crop. When it agrees on
    a ``number/total`` pair that read wins, because the general pass cannot tell
    a digit from a letter at this resolution.
    """
    if not (text or digits_text):
        return None

    result: dict = _empty_info(text)

    # --- collector number: digits-only pass first, general pass as fallback ---
    pairs = parse_number_candidates(digits_text or "")
    if pairs:
        result["number_candidates"] = [n for n, _ in pairs]
        result["pair_candidates"] = list(pairs)
        result["collector_number"] = pairs[0][0]
        result["collector_number_raw"] = pairs[0][0]
        result["total"] = pairs[0][1]
        result["number_source"] = "pair"

    m = _LINE_A.search(text or "")
    mb = _LINE_B.search(text or "") if not m else None
    if m and any(ch.isdigit() for ch in m.group("number")):
        raw = m.group("number")
        if not result["collector_number"]:
            result["collector_number_raw"] = raw
            result["collector_number"] = _normalize_number(raw)
            result["total"] = _normalize_number(m.group("total"))
            result["number_source"] = "general"
            # Letters inside the number are misread digits, not a promo suffix:
            # the digit core of "wit7" is 7, a different card entirely.
            result["number_suspect"] = not raw.isdigit()
        if m.group("rarity"):
            result["rarity_letter"] = m.group("rarity").upper()
    elif mb:
        if not result["collector_number"]:
            result["collector_number_raw"] = mb.group("number")
            result["collector_number"] = _normalize_number(mb.group("number"))
            result["number_source"] = "general"
        result["rarity_letter"] = mb.group("rarity").upper()

    # --- totalless frames: the padded number, read from the digits-only pass ---
    # Last of the three, because it is the only read that carries no total, and
    # a card printing one has already been read by then: where both grammars see
    # the same number — the 2015 frame pads too — the pair keeps its total.
    #
    # Disagreement goes the other way. There is no total to lose on these cards,
    # so a pair over one of their crops is two unrelated fragments: 'C 0153'
    # above 'WOE • EN' reached the pair reader as 0/1, assembled from a stray
    # '112' and the '1' of a neighbouring line, and left the artwork to choose
    # between the booster printing and the promo pack one.
    padded = parse_padded_numbers(digits_text or "")
    if padded:
        if padded[0] != result["collector_number"]:
            result["collector_number"] = padded[0]
            result["collector_number_raw"] = padded[0]
            result["total"] = None
            result["number_suspect"] = False
            result["number_source"] = "padded"
            result["pair_candidates"] = []
        result["number_candidates"] = [*padded, *(n for n in result["number_candidates"] if n not in padded)]

    # --- pre-M15 frames: the pair printed in the copyright line ---
    # It wins outright. On those frames the digits-only pass has no info block to
    # read and returns whatever the artwork and the copyright year degrade into,
    # while this read is anchored to the one line that carries the pair; on M15
    # frames the copyright line holds no pair at all, so the two never disagree.
    copyright_pair = parse_copyright_pair(text or "")
    if copyright_pair:
        number, total = copyright_pair
        result["collector_number"] = number
        result["collector_number_raw"] = number
        result["total"] = total
        result["number_suspect"] = False
        result["number_source"] = "copyright"
        result["number_candidates"] = [number, *(n for n in result["number_candidates"] if n != number)]
        result["pair_candidates"] = [(number, total)]

    if result["collector_number"] and not result["number_candidates"]:
        result["number_candidates"] = [result["collector_number"]]
    if result["collector_number"] and result["total"] and not result["pair_candidates"]:
        result["pair_candidates"] = [(result["collector_number"], result["total"])]

    _parse_set_and_lang(text or "", result)

    if not (result["collector_number"] or result["set_code"]):
        return None
    return result


def _read_an_info_block(info: dict | None) -> bool:
    """Whether what came back is a read of a real M15 info block.

    That block prints a number over a set code, and a card that has one is done:
    its copyright line carries no collector number to go looking for. Both halves
    have to be there. A pair with no set code above it is a pre-M15 frame's
    artwork read as digits — Conspiracy's '147/210' arrived as '2/210' that way
    and, counting as a denominator already read, switched off the reader of the
    line it had been misread from. A number the general pass spelled with letters
    in it does not count either: its digits are a guess, and the copyright line
    is the only place left to check them against.
    """
    return (
        bool(info)
        and info.get("number_source") in ("pair", "general")
        and bool(info.get("total"))
        and bool(info.get("set_code"))
        and not info.get("number_suspect")
    )


def _merge_copyright_line(info: dict | None, read: dict) -> dict:
    """Fold a copyright-line read into the info-block result.

    Both reads replace whatever the info block produced, for the same reason the
    in-block copyright grammar does: this is the line the number is printed on,
    and the info block a pre-M15 card does not have is artwork read as digits.
    A bare number is kept apart under its own source, because the matcher has to
    treat it more carefully — nothing on the line corroborates it except the
    year printed beside it.
    """
    result = info or _empty_info("")
    number, total = read["collector_number"], read["total"]
    result["collector_number"] = number
    result["collector_number_raw"] = number
    result["total"] = total
    result["number_suspect"] = False
    result["number_source"] = "copyright" if total else "copyright_solo"
    result["copyright_year"] = read["copyright_year"]
    # The info block's own candidates are dropped rather than kept behind these:
    # this pass only runs when that block produced no read of its own, and on a
    # frame that has no info block what it produced was artwork read as digits.
    result["number_candidates"] = read.get("number_candidates") or [number]
    result["pair_candidates"] = read.get("pair_candidates") or ([(number, total)] if total else [])
    return result


def extract_info_line(card_image: Image.Image) -> dict | None:
    """Full pipeline: crop the info block, OCR it, and parse the result.

    The copyright line is only read when the info block gave up nothing that
    names a printing — it costs five more Tesseract passes per line tried, and
    on an M15 frame that line carries no collector number to find.
    """
    if not tesseract_available():
        return None
    try:
        region = _crop_info_block(card_image)
        info = parse_info_text(_ocr_text(region), _ocr_digits(region))
        if _read_an_info_block(info):
            return info
        read = read_copyright_line(card_image)
        return _merge_copyright_line(info, read) if read else info
    except (ValueError, RuntimeError, OSError) as e:
        logger.warning("MTG info-line OCR failed: %s", e)
        return None
