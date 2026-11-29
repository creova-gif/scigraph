import re
import time
import unicodedata
from collections.abc import Sequence

from scigraph.io_utils import is_format_or_mark, strip_format_chars
from scigraph.models import (
    DOI_PATTERN,
    ClaimVerificationResult,
    ComparisonOperator,
    DoiProvenance,
    Paper,
    PaperVerificationReport,
    ScientificClaim,
    VerificationFailureReason,
    doi_is_verbatim,
)

_P_TOKEN_PATTERN = re.compile(r"^[pP]\s*(<=|>=|<|=)\s*(0?\.\d+)$")
_N_TOKEN_PATTERN = re.compile(r"^[nN]\s*=\s*(\d{1,12})$")
# An effect-size raw must look like a metric token (``d = 0.50``,
# ``fade = 0.028%/cycle``, ``mean diff -1.4 mmol/L``, ``1.8-fold``): a
# non-n/p label joined to a number by ``=``/``:`` or by whitespace plus an
# explicit sign, or a bare number with a fold/x marker. Bare ``<word>
# <number>`` substrings (``week 12``, ``table 1``, ``95%`` carved from a CI)
# must not attest.
_EFFECT_TOKEN_PATTERN = re.compile(
    r"(?:\b(?![np]\b)[a-z][\w.%/-]*\s*[=:]\s*[+\-±−]?\d"
    r"|\b(?![np]\b)[a-z][\w.%/-]*\s+[+\-±−]\d"
    r"|\b\d(?:\.\d+)?\s*-?\s*(?:fold|x)\b)",
    re.IGNORECASE,
)

# A claimed raw must end at a real token boundary. Blocked continuations:
# a word character right after the raw; a punctuation chain into a digit
# (``n = 1`` inside ``n = 1,000`` / ``n = 10-15`` / ``n = 10/15`` /
# ``n = 10±5``); whitespace and/or comma into a >=3-digit group
# (``n = 10 000``, ``n = 10, 000``, ``n = 10 , 500``); any run of non-word
# connectors bridged by whitespace into a digit — covers ASCII and
# Unicode range/ratio/math markers alike (``n = 10 - 15``, ``n = 10 − 15``
# U+2212, ``n = 10 -- 15``, ``n = 10 -> 15``, ``n = 10 : 15``,
# ``n = 10 .. 5``, ``n = 10 ÷ 2``, ``n = 10 ± 5``) — brackets and the
# list separators ``,``/``;`` excluded so parenthesized and listed
# annotations still attest (``n = 10 (3 replicates)``,
# ``p = 0.05 (±0.01 SE)``, ``p < 0.05; 1.8-fold``); a case-insensitive
# word-marker range/comparison — unambiguous range markers tolerate any
# non-word introducer and a punct/space bridge (``n = 10 to 15``,
# ``n = 10 to,15``, ``n = 10 vs:15``, ``n = 10; vs 15``, ``n = 10, or 15``)
# while the ambiguous conjunction ``and`` requires whitespace/dash only
# (``p < 0.05, and 95% CI`` stays attested); word continuations that
# rescale or approximate the value — ``fold``/``times``, percent word
# forms (``n = 10 percent``, ``n = 10 per cent``, ``n = 10 pct``),
# comparative idioms (``n = 10 or more``, ``n = 10 or so``), and
# scientific-notation ``e`` (``n = 10 e5``, ``n = 10 e-5``); and
# percent/per-mille signs — ASCII plus Arabic ``٪`` and commercial
# ``⁒`` — with optional interposed spacing (``n = 10%``, ``n = 10 %``,
# ``n = 10‰``). Comma+space into
# 1-2 digits stays allowed (``n = 40, 20 males``; ``p = 0.01, 95% CI``).
# The evaluated tail is normalized first: NFKC folds compatibility
# forms (which can themselves emit marks — ``tȯ`` → ``tȯ``), zero-advance
# chars (Cf/Mn/Me) are then stripped, whitespace runs collapse, spaces
# between puncts drop, punct runs collapse to their strongest char, and
# homoglyph marker words (``tο``, ``ⲧⲟ``, ``ₜₒ``, ``ᴛᴏ``…) fold to ASCII —
# so ``n = 10 t​o 15`` still fails,
# ``n = 10​(3 replicates)`` still attests, and padding cannot push a
# continuation digit past the window (``n = 10<60 spaces>to 15``,
# ``n = 10 - - - … 5``, ``n = 10,,,,,000`` all still fail).
_RAW_RIGHT_CONTINUATION = re.compile(
    r"(?:\w|[^\w\s]*\d|[\s,]*\d{3,}\b|\s*(?:[^\w\s,;(){}\[\]]\s*)+\d"
    r"|[^\w]+(?i:versus|vs\.?|v\.?|to|or|and\s*/\s*or|plus(?:\s+or\s+minus)?|"
    r"minus(?:\s+or\s+plus)?|give\s+or\s+take|through|thru|until|till|'?til|"
    r"upto|over|per|up\s+to)[\s\-–—+±~.,;:/]*\d"
    r"|[\s\-–—]+(?i:and)[\s\-–—+±~.,;:/]*\d"
    r"|[^\w]+(?i:fold|times|percent|per\s+cent|per\s+mille|pct|ppm)\b"
    r"|[\s\-–—]+(?i:(?:or|and)\s+(?:more|greater|fewer|less|higher|lower|so)\b)"
    r"|\s(?i:e[+\-−]?\d)"
    r"|[^\w]*[%‰‱٪⁒])"
)
_BOUNDARY_WINDOW = 64
# How much raw text feeds the tail normalization before the window is
# cut. The cap only bounds work — it is never the boundary metric: when
# the cap truncates the tail and fewer than _BOUNDARY_WINDOW normalized
# chars remain, the boundary cannot be proven and the match fails
# closed. 16 KiB of raw filler collapsing below 64 chars is pathological.
_BOUNDARY_RAW_SCAN = 16384
# Tail normalization for the boundary window: strip format chars and
# combining marks (shared io_utils predicate), fold compatibility forms
# (NFKC — fullwidth/ligatures), collapse whitespace runs, drop spaces
# wedged between two puncts, collapse punct runs to their strongest char,
# and map Cyrillic/Greek homoglyphs to Latin (marker words like ``to``
# render identically under them). ``n = 10 - - - 5`` / ``n = 10,,,,,000``
# / ``n = 10 tο 15`` then normalize to the continuations they visibly are.
_WHITESPACE_RUN = re.compile(r"\s+")
_PUNCT_SPACE_PUNCT = re.compile(r"(?<=[^\w\s]) (?=[^\w\s])")
_PUNCT_RUN = re.compile(r"[^\w\s]{2,}")
# List separators are exempt from the connector class, but an exempt lead
# char must not shield a following connector or percent sign inside a
# punct run (``n = 10 , -15`` / ``n = 10 ,% of cohort``): collapse
# prefers ``%``/``‰``/``‱``, then the first non-separator char, else the
# run's first char — brackets keep their annotation exemption.
_PUNCT_SHIELDS = frozenset(",;)]}")
_PER_MILLE = frozenset("%‰‱٪⁒")
_HOMOGLYPH_TABLE = str.maketrans(
    {
        # Cyrillic lookalikes
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
        "у": "y", "і": "i", "ј": "j", "ѕ": "s", "м": "m", "н": "h",
        "т": "t", "г": "r", "в": "b", "к": "k", "п": "n", "ь": "b",
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
        "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X", "У": "Y",
        # Greek lookalikes (incl. lunate sigma)
        "α": "a", "ε": "e", "η": "n", "ι": "i", "κ": "k", "μ": "u",
        "ν": "v", "ο": "o", "ρ": "p", "ς": "c", "σ": "o", "τ": "t",
        "υ": "u", "χ": "x", "ω": "w", "γ": "y", "ζ": "z",
        "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I",
        "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T",
        "Υ": "Y", "Χ": "X", "ϲ": "c", "Ϲ": "C",
        # Coptic lookalikes
        "ⲁ": "a", "ⲇ": "d", "ⲉ": "e", "ⲍ": "z", "ⲓ": "i", "ⲕ": "k",
        "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲣ": "p", "ⲥ": "c",
        "ⲧ": "t", "ⲩ": "u", "ⲭ": "x",
        # Armenian lookalikes
        "ո": "o", "ն": "n", "ս": "u", "ր": "r", "մ": "m",
        # Latin small caps / phonetic lookalikes
        "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ɢ": "g",
        "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m",
        "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
        "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
        # Subscripts (no NFKC decomposition)
        "ₐ": "a", "ₑ": "e", "ₒ": "o", "ₕ": "h", "ₖ": "k", "ₗ": "l",
        "ₘ": "m", "ₙ": "n", "ₚ": "p", "ₛ": "s", "ₜ": "t", "ₓ": "x",
        # Lisu lookalikes (no NFKC decomposition)
        "ꓐ": "a", "ꓓ": "d", "ꓔ": "t", "ꓕ": "t", "ꓖ": "h", "ꓗ": "k",
        "ꓠ": "l", "ꓡ": "l", "ꓝ": "n", "ꓜ": "m", "ꓟ": "m", "ꓣ": "v",
        "ꓥ": "g", "ꓧ": "e", "ꓨ": "f", "ꓩ": "e", "ꓪ": "a", "ꓫ": "g",
        "ꓬ": "p", "ꓭ": "r", "ꓮ": "w", "ꓯ": "x", "ꓰ": "y", "ꓱ": "z",
        "ꓢ": "s", "ꓳ": "o", "ꓴ": "u", "ꓵ": "s", "ꓶ": "v", "ꓷ": "d",
        "ꓹ": "i", "ꓻ": "a", "ꓼ": "g", "ꓽ": "o", "ꓸ": "c",
        # Latin extended lookalikes
        "ţ": "t", "ƭ": "t", "ŧ": "t", "ƫ": "t", "ƒ": "f",
    }
)


def _collapse_punct_run(match: "re.Match[str]") -> str:
    """Collapse a punct run to its strongest char: per-mille first, then
    an annotation-opening bracket (``(`` keeps ``n = 10 (-15)`` legit),
    then the first char that can act as a connector (a ``,``/``;``/close
    bracket lead must not shield ``-``/``%``), else the run's first."""
    run = match.group(0)
    for ch in run:
        if ch in _PER_MILLE:
            return ch
    for ch in run:
        if ch in "([{":
            return ch
    for ch in run:
        if ch not in _PUNCT_SHIELDS:
            return ch
    return run[0]


# Extra left-boundary glue chars that escape ``\\w.+-``: Unicode
# dash/dot/plus/minus variants glue a word char to the raw exactly like
# their ASCII twins (``x−n`` / ``x․n`` render as glued compounds). NFKC
# folds the compatibility forms; the literal set covers the rest.
_GLUE_EXTRA = frozenset("‐‑‒–—―−․‥")


def _is_word_glue(ch: str) -> bool:
    """``[\\w.+-]`` plus Unicode dash/dot/sign variants — the
    left-boundary glue class."""
    return (
        ch.isalnum()
        or ch in "._+-"
        or ch in _GLUE_EXTRA
        or unicodedata.normalize("NFKC", ch) in "._+-"
    )


def _is_boundary_invisible(ch: str) -> bool:
    """Chars that cannot count as a left boundary: format/mark chars
    (render on the neighbor) plus non-printing controls/unassigned/PUA
    (``x\\x01n`` still renders ``xn`` — glued). Whitespace stays a real
    boundary."""
    return is_format_or_mark(ch) or (
        unicodedata.category(ch).startswith("C") and not ch.isspace()
    )


def _raw_token_in_span(
    raw: str, full_text: str, span_start: int, span_end: int
) -> bool:
    """True iff ``raw`` occurs inside ``full_text[span_start:span_end]`` at a
    real token boundary.

    Boundaries are judged against the full text, not the span slice, so a
    forged span cannot end mid-token to hide a continuing digit
    (``p < 0.05`` carved out of ``p < 0.051``). The right boundary is
    evaluated on a normalized tail window (Cf-stripped, whitespace- and
    punct-collapsed) so invisible or repetitive filler can neither hide a
    continuation marker nor push it past the window."""
    stripped = raw.strip()
    if not stripped:
        return False
    pattern = re.compile(r"(?<![\w.+-])" + re.escape(stripped))
    for match in pattern.finditer(full_text):
        if not (span_start <= match.start() and match.end() <= span_end):
            continue
        # Collect up to _BOUNDARY_WINDOW normalized chars — the boundary
        # metric is post-normalization distance, not raw distance, so
        # Cf/mark spam, whitespace runs, and punct chains all collapse
        # before the window applies. NFKC runs first: compatibility
        # decompositions can themselves produce marks (``tȯ`` → ``tȯ``)
        # that the strip then removes. The raw scan is capped; when the
        # cap truncates the tail *and* the normalized window stays short,
        # the boundary cannot be proven — fail closed.
        raw_tail = full_text[match.end() : match.end() + _BOUNDARY_RAW_SCAN]
        complete = match.end() + _BOUNDARY_RAW_SCAN >= len(full_text)
        tail = strip_format_chars(unicodedata.normalize("NFKC", raw_tail))
        tail = _WHITESPACE_RUN.sub(" ", tail)
        tail = _PUNCT_SPACE_PUNCT.sub("", tail)
        tail = _PUNCT_RUN.sub(_collapse_punct_run, tail)
        tail = tail.translate(_HOMOGLYPH_TABLE)[:_BOUNDARY_WINDOW]
        if not complete and len(tail) < _BOUNDARY_WINDOW:
            continue
        if tail and unicodedata.category(tail[0]) == "Mc":
            continue  # spacing mark renders on the last digit — glued
        # Left boundary: invisible chars (format controls, marks,
        # non-printing C*) between a word char and the raw still count as
        # glued (``xn = 10`` / ``x\x01n`` render ``xn = 10``); real
        # whitespace stays a boundary.
        left = match.start() - 1
        while left >= 0 and _is_boundary_invisible(full_text[left]):
            left -= 1
        if left >= 0 and _is_word_glue(full_text[left]):
            continue
        if _RAW_RIGHT_CONTINUATION.match(tail) is None:
            return True
    return False


def verify_claim_verbatim(paper: Paper, claim: ScientificClaim) -> ClaimVerificationResult:
    failures: list[VerificationFailureReason] = []

    if claim.paper_id != paper.paper_id:
        failures.append(VerificationFailureReason.SPAN_OUT_OF_BOUNDS)

    if not DOI_PATTERN.match(claim.doi) or not DOI_PATTERN.match(paper.doi):
        failures.append(VerificationFailureReason.INVALID_DOI_FORMAT)

    if claim.doi != paper.doi:
        failures.append(VerificationFailureReason.DOI_NOT_VERBATIM_IN_SOURCE)
    elif (
        paper.doi_provenance is DoiProvenance.PARSED
        and not doi_is_verbatim(claim.doi, paper.full_text)
    ):
        failures.append(VerificationFailureReason.DOI_NOT_VERBATIM_IN_SOURCE)

    span = claim.evidence_span
    if span.start_char < 0 or span.end_char > len(paper.full_text):
        failures.append(VerificationFailureReason.SPAN_OUT_OF_BOUNDS)
    else:
        actual_slice = paper.full_text[span.start_char : span.end_char]
        if actual_slice != span.verbatim_text:
            failures.append(VerificationFailureReason.SPAN_TEXT_MISMATCH)

    stats = claim.statistics
    if not _raw_token_in_span(
        stats.p_value_raw, paper.full_text, span.start_char, span.end_char
    ):
        failures.append(VerificationFailureReason.P_VALUE_NOT_VERBATIM)
    else:
        p_match = _P_TOKEN_PATTERN.match(stats.p_value_raw.strip())
        if p_match is None:
            failures.append(VerificationFailureReason.P_VALUE_NUMERIC_MISMATCH)
        else:
            op_raw, val_raw = p_match.group(1), p_match.group(2)
            expected_op = _parse_operator(op_raw)
            parsed_val = float(val_raw)
            if expected_op != stats.p_operator or abs(parsed_val - stats.p_value) > 1e-9:
                failures.append(VerificationFailureReason.P_VALUE_NUMERIC_MISMATCH)

    if not _raw_token_in_span(
        stats.sample_size_raw, paper.full_text, span.start_char, span.end_char
    ):
        failures.append(VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM)
    else:
        n_match = _N_TOKEN_PATTERN.match(stats.sample_size_raw.strip())
        if n_match is None or int(n_match.group(1)) != stats.sample_size:
            failures.append(VerificationFailureReason.SAMPLE_SIZE_NUMERIC_MISMATCH)

    if stats.effect_size_raw is not None and (
        _EFFECT_TOKEN_PATTERN.search(stats.effect_size_raw.strip()) is None
        or not _raw_token_in_span(
            stats.effect_size_raw, paper.full_text, span.start_char, span.end_char
        )
    ):
        failures.append(VerificationFailureReason.EFFECT_SIZE_NOT_VERBATIM)

    return ClaimVerificationResult(
        claim_id=claim.claim_id,
        paper_id=paper.paper_id,
        verified=len(failures) == 0,
        failures=tuple(failures),
    )


def verify_paper_claims(
    paper: Paper,
    claims: Sequence[ScientificClaim],
) -> PaperVerificationReport:
    started = time.perf_counter()
    provenance = paper.doi_provenance
    if provenance is DoiProvenance.PARSED:
        provenance_verified = bool(DOI_PATTERN.match(paper.doi)) and (
            doi_is_verbatim(paper.doi, paper.full_text)
        )
    elif provenance is DoiProvenance.CONNECTOR_METADATA:
        provenance_verified = bool(DOI_PATTERN.match(paper.doi))
    else:
        provenance_verified = False

    results: list[ClaimVerificationResult] = []
    verified_claims: list[ScientificClaim] = []
    rejected_ids: list[str] = []

    for claim in claims:
        res = verify_claim_verbatim(paper, claim)
        results.append(res)
        if res.verified:
            verified_claims.append(claim)
        else:
            rejected_ids.append(claim.claim_id)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return PaperVerificationReport(
        paper_id=paper.paper_id,
        doi=paper.doi,
        doi_provenance=provenance,
        provenance_verified=provenance_verified,
        claim_results=tuple(results),
        verified_claims=tuple(verified_claims),
        rejected_claim_ids=tuple(rejected_ids),
        elapsed_ms=elapsed_ms,
    )


_OPERATOR_MAP: dict[str, ComparisonOperator] = {
    "=": ComparisonOperator.EQ,
    "<": ComparisonOperator.LT,
    "<=": ComparisonOperator.LE,
    ">=": ComparisonOperator.GE,
}


def _parse_operator(op_raw: str) -> ComparisonOperator:
    try:
        return _OPERATOR_MAP[op_raw]
    except KeyError:
        raise ValueError(f"Unsupported comparison operator {op_raw!r}") from None
