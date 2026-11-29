"""
Indian registration-number normalization and validation.

Pure functions (no models, no I/O) shared by the image and video ANPR
pipelines, so both apply exactly the same rules.

Supported formats (after removing spaces/dashes):
  * Standard:  SS DD LLL NNNN   e.g. MH12AB1234, DL3CAB1234, HR51S6666
               state(2 letters) + RTO(1-2 digits) + series(0-3 letters) + 4 digits
  * Short number: SS DD L(LL) N(NN)  e.g. KL41M93 - real plates may print
               fewer than 4 digits. Accepted as valid, but is_short_number()
               is True so callers never treat it as high confidence (a
               truncated read of a 4-digit plate looks identical).
  * BH series: YY BH NNNN L(L)  e.g. 22BH1234AA
"""
import re

STATE_CODES = frozenset({
    "AN", "AP", "AR", "AS", "BR", "CH", "CG", "DD", "DL", "DN", "GA",
    "GJ", "HR", "HP", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML",
    "MN", "MP", "MZ", "NL", "OD", "OR", "PB", "PY", "RJ", "SK", "TN",
    "TR", "TS", "TG", "UK", "UP", "WB",
})

MAX_SUBSTITUTIONS = 2

STANDARD_REGEX = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}$")
SHORT_NUMBER_REGEX = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,3}$")
# Per missing digit. Larger than one character correction, so a 4-digit
# reading with a fix ("ABI234" -> "AB1234") beats a 3-digit reading.
_SHORT_NUMBER_PENALTY = 1.2
BH_REGEX = re.compile(r"^[0-9]{2}BH[0-9]{4}[A-Z]{1,2}$")

# Words printed on plates/frames that OCR often picks up.
_NOISE_WORDS = (
    "LICENSEPLATE", "LICENSE", "PLATE", "NUMBER", "REGISTRATION",
    "REGISTERATION", "GOVERNMENT", "GOVT", "BHARAT", "TRANSPORT",
    "MOTOR", "VEHICLE", "INDIA",
)

# OCR confusions, applied only where a position must be a digit or a letter.
_DIGIT_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "8": "B"}
_LETTER_TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "Z": "2",
                    "A": "4", "S": "5", "G": "6", "B": "8", "T": "7"}


def clean_text(text):
    """Upper-case and keep only A-Z / 0-9."""
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def strip_noise(text):
    cleaned = clean_text(text)
    for word in _NOISE_WORDS:
        cleaned = cleaned.replace(word, "")
    # "IND" from the plate emblem only ever appears before the number.
    if cleaned.startswith("IND"):
        cleaned = cleaned[3:]
    return cleaned


def _fix(segment, want_digit):
    """Return (fixed_segment, substitutions) or (None, 0) if impossible."""
    out, subs = [], 0
    for ch in segment:
        if want_digit:
            if ch.isdigit():
                out.append(ch)
            elif ch in _LETTER_TO_DIGIT:
                out.append(_LETTER_TO_DIGIT[ch]); subs += 1
            else:
                return None, 0
        else:
            if ch.isalpha():
                out.append(ch)
            elif ch in _DIGIT_TO_LETTER:
                out.append(_DIGIT_TO_LETTER[ch]); subs += 1
            else:
                return None, 0
    return "".join(out), subs


def _standard_options(text):
    n = len(text)
    for num_len in (4, 3, 2, 1):
        for rto_len in (2, 1):
            for series_len in (3, 2, 1, 0):
                if 2 + rto_len + series_len + num_len != n:
                    continue
                if num_len < 4 and series_len == 0:
                    continue  # too ambiguous without a series
                parts = [
                    (text[0:2], False),
                    (text[2:2 + rto_len], True),
                    (text[2 + rto_len:2 + rto_len + series_len], False),
                    (text[n - num_len:], True),
                ]
                fixed, subs = [], 0
                for idx, (seg, want_digit) in enumerate(parts):
                    f, s = _fix(seg, want_digit)
                    # The number block may need at most one letter->digit fix;
                    # more means the read is truncated/garbled, not misread.
                    # A short number must be read exactly (no fixes at all).
                    if f is None or (idx == 3 and (s > 1 or (num_len < 4 and s > 0))):
                        break
                    fixed.append(f); subs += s
                else:
                    # Indian series letters never use I or O (they would be
                    # confused with 1 and 0), so such a split is wrong.
                    if "I" in fixed[2] or "O" in fixed[2]:
                        continue
                    # RTO codes run 1..99; "0" / "00" do not exist.
                    if int(fixed[1]) == 0:
                        continue
                    if fixed[0] in STATE_CODES:
                        cand = "".join(fixed)
                        if STANDARD_REGEX.match(cand) or SHORT_NUMBER_REGEX.match(cand):
                            # Prefer 2-digit RTO codes and 4-digit numbers on ties.
                            score = (subs + (0 if rto_len == 2 else 0.1)
                                     + _SHORT_NUMBER_PENALTY * (4 - num_len))
                            yield cand, score, subs


def _bh_options(text):
    n = len(text)
    if n not in (9, 10):
        return
    parts = [(text[0:2], True), (text[2:4], False), (text[4:8], True), (text[8:], False)]
    fixed, subs = [], 0
    for seg, want_digit in parts:
        f, s = _fix(seg, want_digit)
        if f is None:
            return
        fixed.append(f); subs += s
    cand = "".join(fixed)
    if BH_REGEX.match(cand):
        yield cand, subs, subs


def normalize_plate_detailed(raw_text):
    """
    Recover a valid plate from a noisy OCR string.
    Returns (plate, substitutions) or (None, None). Among all valid
    interpretations the one needing the fewest character corrections wins;
    a window inside a longer string is only used if the whole string fails.
    """
    text = strip_noise(raw_text)
    if len(text) < 7:
        return None, None

    def best_of(s):
        # More than MAX_SUBSTITUTIONS corrections means we would be inventing
        # a plate rather than reading one (e.g. truncated "MH12AB12").
        opts = [o for o in list(_standard_options(s)) + list(_bh_options(s)) if o[2] <= MAX_SUBSTITUTIONS]
        return min(opts, key=lambda o: o[1]) if opts else None

    whole = best_of(text) if len(text) <= 11 else None
    if whole:
        return whole[0], whole[2]

    best = None
    for length in range(min(11, len(text)), 6, -1):
        for start in range(0, len(text) - length + 1):
            opt = best_of(text[start:start + length])
            if opt is None:
                continue
            # Small penalty for having to discard characters.
            score = opt[1] + 0.5 * (len(text) - length)
            if best is None or score < best[1]:
                best = (opt[0], score, opt[2])
    if best:
        return best[0], best[2]
    return None, None


def normalize_plate_candidate(raw_text):
    return normalize_plate_detailed(raw_text)[0]


def is_valid_indian_plate(text):
    return bool(text) and bool(STANDARD_REGEX.match(text) or BH_REGEX.match(text)
                               or SHORT_NUMBER_REGEX.match(text))


def is_short_number(text):
    """Valid plate whose number has fewer than 4 digits. Indistinguishable
    from a truncated read, so it must never be auto-actioned."""
    return bool(text) and bool(SHORT_NUMBER_REGEX.match(text)) and not STANDARD_REGEX.match(text)


_SERIES_LESS_REGEX = re.compile(r"^[A-Z]{2}[0-9]{1,2}[0-9]{4}$")


def is_series_less(text):
    """Valid older format with no series letters (e.g. ML064696). Benchmarking
    showed this is exactly what a misread/dropped series letter produces
    (DN09D1438 -> DN090143, ML05D0571 -> ML050057, both read unanimously),
    so it must never be auto-actioned either."""
    return bool(text) and bool(_SERIES_LESS_REGEX.match(text))


def is_ambiguous_format(text):
    """Plate formats that a truncated or misread plate commonly turns into.
    Such reads always go to manual review, however confident the OCR is."""
    return is_short_number(text) or is_series_less(text)


def line_combinations(lines):
    """
    OCR engines return one entry per text line. Two-row plates (bikes,
    trucks) print the number over two lines, so besides each line on its
    own we also try consecutive lines joined top-to-bottom.
    `lines` must already be in reading order.
    """
    texts = [clean_text(t) for t in lines if clean_text(t)]
    combos = list(texts)
    for i in range(len(texts) - 1):
        combos.append(texts[i] + texts[i + 1])
    if len(texts) > 2:
        combos.append("".join(texts))
    return combos


def normalize_registered(plate):
    """Canonical form for comparing against database plate numbers."""
    return clean_text(plate)
