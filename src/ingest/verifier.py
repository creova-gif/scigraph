import bisect
import re
import time
import unicodedata
from collections.abc import Sequence

from ingest.extractor import DIRECTION_VERBS
from scigraph.io_utils import (
    is_boundary_invisible,
    is_word_glue,
    strip_format_chars,
)
from scigraph.models import (
    DOI_PATTERN,
    ClaimVerificationResult,
    ComparisonOperator,
    DoiProvenance,
    EffectDirection,
    Paper,
    PaperVerificationReport,
    ReviewStagingItem,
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
    r"|\b\d+(?:\.\d+)?\s*-?\s*(?:fold|x)\b)",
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
# ``p = 0.05 (±0.01 SE)``; ``p < 0.05; 1.8-fold`` attests only when the
# fold is itself claimed — see the exemption below); a case-insensitive
# word-marker range/comparison — unambiguous range markers tolerate any
# non-word introducer and a punct/space bridge (``n = 10 to 15``,
# ``n = 10 to,15``, ``n = 10 vs:15``, ``n = 10; vs 15``, ``n = 10, or 15``)
# ``n = 10 to−15``; the spelled-out multiplier ``x`` covers
# ``n = 10 x 15``; ratio/magnitude idioms ``of``/``out of``/
# ``down to``/``equal to``/``and up``/``or up to``/``v/s`` — compounds
# hyphenate too). Standalone ``or`` is case-sensitive (``p = 0.05, OR 1.5``
# is odds-ratio prose, not a disjunction, so it attests); bare ``v``
# needs a word boundary (``v8 engines``/``v1.2`` versions attest); and
# ``over`` alone is not a marker (``over 5 sites`` legit) though
# ``or over`` blocks via the comparative arm. The ambiguous conjunction
# ``and`` needs a whitespace/dash/colon/quote/bracket introducer —
# not ``,``/``;`` — so ``p < 0.05, and 95% CI`` and ``n = 10; and 15``
# stay attested while ``n = 10(and 15)``/``n = 10:and 15`` block; word
# continuations that rescale or approximate the value — ``folds?``/
# ``times``, percent word forms (``n = 10 percent``, ``percentile``,
# ``percentage``, ``n = 10 per cent``, ``per-cent`` hyphenated,
# ``per thousand``, ``pct``, ``pp[mtb]``), comparative idioms after any
# non-word introducer with space/dash word-bridges (``n = 10 or more``,
# ``n = 10, or more``, ``n = 10 or-more``, ``or over``/``under``/
# ``below``/``beyond``/``up``;
# ``so`` is ``or``-only so ``and so on`` attests), and
# scientific-notation ``e`` anchored on a non-word run with unsigned
# ``e`` or signed ``e``/``E`` including dash variants (``n = 10 e5``,
# ``n = 10 e−5`` — bare ``E5`` stays attested, E5 antigen); and
# percent/per-mille signs — ASCII plus Arabic ``٪`` and commercial
# ``⁒`` — with optional interposed spacing (``n = 10%``, ``n = 10 %``,
# ``n = 10‰``). Comma+space into
# 1-2 digits stays allowed (``n = 40, 20 males``; ``p = 0.01, 95% CI``).
# The evaluated tail is normalized first: the homoglyph table
# translates separator-shaped letter chars to their ASCII punct
# lookalikes (``ꞏ``→``.``, ``ʻ``→``'``, ``ː``→``:``), blank-rendering
# letters (Hangul fillers, braille blank) to space, subscript
# digits/letters and marker-word lookalikes (``tο``, ``ⲧⲟ``, ``ₜₒ``,
# ``ᴛᴏ``…) to ASCII — *before* NFKC, so separator-letters land as real
# punct before the punct-run collapse and spacing-clone accents keep
# their punct lookalike instead of decomposing to ``<space>+mark``.
# NFKC then folds compatibility forms (ligatures, fullwidth; canonical
# composites like ``ó`` stay precomposed but render a visibly distinct
# glyph so ``tó 15`` attesting is accepted), non-printing chars
# (Cf/Cc/Cn/Co/Cs categories plus \x1c-\x1f isspace separators,
# combining marks Mn/Mc/Me — Mc still fails closed when it directly
# abuts the raw) are stripped, a second translate catches lookalikes
# NFKC produces (``ㅤ``/``ﾠ`` fold to ``ᅠ``, itself a
# table entry), whitespace runs collapse, spaces between puncts drop, and
# punct runs collapse to their strongest char —
# so ``n = 10 t​o 15`` still fails,
# ``n = 10 (3 replicates)`` still attests, and padding cannot push a
# continuation digit past the window (``n = 10<60 spaces>to 15``,
# ``n = 10 - - - … 5``, ``n = 10,,,,,000`` all still fail).
# Spelled-out numerals count as digit continuations — ``n = 10 to
# fifteen`` reads as the same range ``n = 10 to 15`` does. The marker
# vocabulary is English-only by documented scope: non-English
# conjunctions (``und``, ``bis``, ``y``, ``och``, ``à`` …) attest.
# Marker heads carry a letter-free lookahead — a letter directly after
# a head reads as a word prefix, so ``often``/``into``/``pastor``/
# ``moreover``/``xor`` attest while digit continuations still block
# (``x15``/``to15``/``of15``/``and15``). An adjacent stat-shaped
# continuation does not block when its stripped text is itself another
# stat raw the claim attests (``p < 0.05; 1.8-fold`` with the fold
# claimed as the effect size) — an *unclaimed* adjacent stat still
# blocks.
_NUMWORD = (
    r"(?i:one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion|lakh|crore|"
    r"dozen|score|gross|few|several|couple|handful|lot|half|quarter|"
    r"thereabouts)\b"
)
_NUM = r"(?:\d|" + _NUMWORD + r"|" + _NUMWORD[:-2] + r"\d)"
# Quantity stems for ``Xfold`` compounds — ``twofold``/``double-fold``/
# ``dozens-fold``. The bare dedicated arm splits by separator content:
# a run containing a dash/minus (glued, hyphenated or mixed with
# spaces) keeps plurals + ``-ed``/``-ing`` (``scores-fold``/
# ``double- folded`` are unambiguous compounds), while a whitespace-only
# run splits by suffix AND stem class — ``folds``/``folded``/``folding``
# need a following numeral for every spaced stem (``two folded 15``/
# ``double folded 15`` block; ``two folded conformers``/``many folds of
# the membrane``/``scores folded into 15`` attest, and plural stems
# can't match at all), bare ``fold`` stays unconditional only for
# magnitude-unambiguous stems (``_FOLD_STEMS_CORE`` — cardinals,
# scales, multipliers: ``two fold proteins``/``single fold 15``,
# dl class) and needs the same numeral lookahead for quantity-noun
# stems (``_FOLD_STEMS_NOUN`` — ``half fold 15`` blocks but
# ``multiple fold intermediates``/``load fold mutants`` attest;
# ``fold intermediates`` is lexicalized folding-literature prose).
# ``_FOLD_STEMS_SPACED`` = CORE + NOUN with no ``s?`` — every regular
# plural is excluded stem-generally, and the inherently-plural stems
# ``tons``/``loads``/``lots``/``halves``/``grosses`` stay out too
# (they exist only in ``_FOLD_STEMS`` for the dash variant).
_FOLD_STEMS = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion|lakh|crore|"
    r"dozen|score|gross|pair|couple|few|much|lot|lots|plenty|ton|"
    r"tons|load|loads|number|half|quarter|handful|thereabouts|"
    r"single|double|treble|triple|quadruple|quintuple|"
    r"sextuple|septuple|octuple|nonuple|decuple|many|several|multi|"
    r"halves|grosses|twin|multiple"
)
# Spaced-stem split for bare ``X fold`` — CORE holds stems whose bare
# ``fold`` is unambiguously magnitude-denoting (cardinals, scales,
# multipliers); NOUN holds quantity nouns/adverbs that collide with
# ``fold intermediates``-style prose, so their bare ``fold`` takes the
# numeral lookahead instead.
_FOLD_STEMS_CORE = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion|lakh|crore|"
    r"single|double|treble|triple|quadruple|quintuple|"
    r"sextuple|septuple|octuple|nonuple|decuple|twin"
)
_FOLD_STEMS_NOUN = (
    r"dozen|score|gross|pair|couple|few|much|lot|plenty|ton|load|"
    r"number|half|quarter|handful|thereabouts|many|several|multi|"
    r"multiple"
)
_FOLD_STEMS_SPACED = _FOLD_STEMS_CORE + "|" + _FOLD_STEMS_NOUN
# Separator classes for ``Xfold`` compounds — whitespace, dash/minus
# family plus the invisible hyphen bullets U+2043/U+FE58 (which read
# as compound joins, like U+02D7 which the lookalike fold already
# maps to ``-``).
_FOLD_SEP = r"[\s\u2010-\u2015\u2043\ufe58\u2212-]"
_FOLD_SEP_DASH = r"[-\u2010-\u2015\u2212\u2043\ufe58]"
# Numeral proof for spaced ``X fold``/``X folded``/``X folds`` — a
# digit or numword after optional separators (incl. tilde/±
# approximator glyphs) and magnitude approximators/idioms (``double
# folded about 15``/``two folds roughly 15``/``double folded up to
# 15``/``double folded ~15`` block; ``double folded into 15``/
# ``double folded over half the membrane``/``many folds of the
# membrane`` attest — ``into``/``of``/``to``/``over``/``under``/``vs``
# are verb/preposition connectors, not approximators).
_FOLD_SEP_LA = (
    r"[\s\u2010-\u2015\u2043\ufe58~\u2248\u223c\u2264\u2265\u2272\u2273<>"
    r"\u2053\u301c\u3030\uff5e\u00b1\u2212\u2213-]"
)
_FOLD_FOLLOW_NUM = (
    r"(?=" + _FOLD_SEP_LA + r"*"
    r"(?:(?:(?:about|around|roughly|approximately|approx|nearly|almost|"
    r"circa|est|ca|c|cir|up to|at most|at least|or so|give or take|"
    r"plus or minus|exceeding|surpassing|topping|reaching|"
    r"more than|less than|no more than|greater than|fewer than|"
    r"no less than|no fewer than|upwards of|in excess of|"
    r"on the order of|as many as|as much as)\b|"
    r"(?:ca|est|approx|c|cir|about|around|roughly|approximately|"
    r"nearly|almost|circa|up to|exceeding|surpassing|topping|"
    r"reaching|more than|less than|no more than|greater than|"
    r"fewer than|no less than|no fewer than|upwards of|in excess of|"
    r"on the order of|as many as|as much as)\.)"
    + _FOLD_SEP_LA + r"*)*(?:\d|" + _NUMWORD + r"))"
)
# Marker->digit bridge: whitespace, connectors, comparison and
# grouping glyphs — ``n = 10 to =15``/``or >= 5``/``to "15"``/
# ``to (15)`` all continue the raw.
_BRIDGE = (
    r"[\s\-+\u00b1\u2213~.,;:/<>\u00d7\u00f7\u2010-\u2015\u2044\u2212"
    r"\u2248\u2264\u2265\u2260=\"'()\[\]{}\u223c\u2053\u301c\u3030"
    r"\u2215\ufe58\u2796\u2e3a\u2e3b]*"
)
# Same bridge without ``=`` — the ``or``-marker arm uses it so ``or =
# 1.5`` (odds-ratio prose, a pinned legit) still attests.
_BRIDGE_NO_EQ = _BRIDGE.replace("=", "")
# Optional qualifier midwords between a marker and the numeral —
# articles, approximators and quantifier-idiom parts. Chained, they
# cover compound idioms without bespoke alternations: ``to about 15``,
# ``to a hundred``, ``to at least 15``, ``or as many as 15``,
# ``or no more than 15``, ``in excess of 15``, ``on the order of 15``,
# ``a total of 15``, ``well over 15``, ``an estimated 15`` all read as
# the same rescaled value their numeral states.
# Loose midwords head quantity phrases whose glued remainder can end in a
# numword (``afew``/``acouple``/``ahundred``/``thescore``/``anotherfew`` —
# never real words); strict midwords need a digit inside the glued run so
# real words (``some``+``one``, ``of``+``ten``, ``under``+``score``,
# ``at``+``one``) still free the raw.
_MIDWORD_LOOSE = (
    r"(?:a|an|the|another|more|most|just|only|even|full|mere|all|"
    r"least|many|much|other|as|such|than|or|and|per|not|like|up|down)"
    r"(?=\d|[^\w]|[^\d\W]*\d|[^\d\W]*" + _NUMWORD + r")"
)
_MIDWORD = (
    r"(?i:(?:some|maybe|possibly|probably|about|around|roughly|"
    r"nearly|almost|estimated|"
    r"to|over|under|of|at|by|in|on|out|"
    r"close|total|couple|excess|north|order|well|"
    r"minimum|maximum|beyond|above|below|past|short|good|cool|"
    r"solid|odd|"
    r"little|large|small|high|low|far|early|late|"
    r"further|additional|extra|combined|"
    r"perhaps|rather|else|practically|virtually|barely|"
    r"alternatively|alternately|"
    r"south|east|west|upward|downward|pushing|nearing|"
    r"approaching|ballpark|toward|towards|including|"
    r"but|shy|say|outside|near|nearer|beneath|except|"
    r"save|together|overall|comprising|something|anything|"
    r"somewhere|anywhere|subtotal|"
    r"exceeding|no|less|fewer|nothing|singl(?:e|es|ed|ing)|twice|"
    r"thrice|doubl(?:e|es|ed|ing)|tripl(?:e|es|ed|ing)|"
    r"trebl(?:e|es|ed|ing)|quadrupl(?:e|es|ed|ing)|every|each|"
    r"(?:" + _FOLD_STEMS + r")"
    r"s?" + _FOLD_SEP + r"*fold(?:s|ed|ing)?|"
    r"very|better|worse|higher|"
    r"lower|give|take|upwards|downwards|thereabouts|"
    r"from|between|for|inside|everywhere|exactly|precisely|"
    r"plus|minus|approx|approximately|circa|est|ca|cir)"
    r"(?=\d|[^\w]|[^\d\W]*\d)"
    r"|" + _MIDWORD_LOOSE + r")"
)
_MID = r"(?:" + _BRIDGE + _MIDWORD + r")*"
_MIDP = r"(?:" + _BRIDGE + _MIDWORD + r")+"
_MID_NO_EQ = r"(?:" + _BRIDGE_NO_EQ + _MIDWORD + r")*"
_RAW_RIGHT_CONTINUATION = re.compile(
    r"(?:\w|[^\w\s]*" + _NUM + r"|[\s,]*\d{3,}\b|"
    + r"\s*(?:[^\w\s,;(){}\[\]]\s*)+" + _NUM
    + r"|[^\w]+(?:(?i:versus|vs\b\.?|v\b|"
    + r"v[\s]*[-./·\u2010-\u2015-][\s]*s|to|x|"
    + r"and[\s\u2010-\u2015/-]+or|or[\s\u2010-\u2015/-]+and|"
    + r"plus(?:[\s\u2010-\u2015/-]+(?:or|and|minus))?|"
    + r"minus(?:[\s\u2010-\u2015/-]+(?:or|and|plus))?|"
    + r"give[\s\u2010-\u2015-]*or[\s\u2010-\u2015-]*take|through|thru|"
    + r"until|till|til|upto|up[\s\u2010-\u2015-]*to|"
    + r"down[\s\u2010-\u2015-]*to|equal[\s\u2010-\u2015-]*to|"
    + r"raised[\s\u2010-\u2015-]*to|"
    + r"to[\s\u2010-\u2015-]*the[\s\u2010-\u2015-]*power[\s\u2010-\u2015-]*of|"
    + r"and[\s\u2010-\u2015-]*up|or[\s\u2010-\u2015-]*up[\s\u2010-\u2015-]*to|"
    + r"at[\s\u2010-\u2015-]*least|at[\s\u2010-\u2015-]*most|"
    + r"minimum|maximum|approx(?:imate(?:ly)?)?|about|around|"
    + r"roughly|nearly|circa|cir\b\.?|ca\b\.?|c\b\.?|est\b\.?|almost|"
    + r"up|down|"
    + r"close|estimates?\b|estimated|upwards?|downwards?|well|exceeding|"
    + r"no[\s\u2010-\u2015-]*(?:more|less|fewer)[\s\u2010-\u2015-]*than|"
    + r"not|as|north(?:wards?)?|south(?:wards?)?|by|"
    + r"on[\s\u2010-\u2015-]*the[\s\u2010-\u2015-]*order[\s\u2010-\u2015-]*of|"
    + r"min\b\.?|max\b\.?|past|beyond|above|below|short|"
    + r"approaching|nearing|pushing|ballpark|"
    + r"perhaps|alternativ(?:ely|ately)|practically|virtually|"
    + r"barely|another|additional|further|"
    + r"towards?|against|"
    + r"compared[\s\u2010-\u2015-]*to|relative[\s\u2010-\u2015-]*to|"
    + r"as[\s\u2010-\u2015-]*opposed[\s\u2010-\u2015-]*to|"
    + r"but[\s\u2010-\u2015-]*not|shy(?:ly|ing|es|ed)?|"
    + r"something|anything|such|say(?:s|ings?)?|"
    + r"lik(?:e|es|ed|ing)|outside(?:rs?)?|inside(?:rs?)?|"
    + r"compris(?:e|es|ed|ing)|near(?:s|ed|er|est)?|beneath|"
    + r"except(?:s|ed|ing)?|sav(?:e|es|ed|ings?)|"
    + r"somewhere|anywhere|everywhere|between|rang(?:e|es|ing)|"
    + r"exactly|precis(?:e|ely)|all[\s\u2010-\u2015-]*told|"
    + r"twice|thrice|doubl(?:e|ed|es|ing)|tripl(?:e|ed|es|ing)|"
    + r"some|just|only|even|maybe|possibly|probably|full|mere|"
    + r"gross|grand|times|"
    + r"more|less|fewer|better|worse|higher|lower|half|quarter))(?=\d|[^\w]|[^\d\W]*\d)"
    + _MID + _BRIDGE + _NUM
    # ``total``/``amount to``/``equal``-family heads take digit-only
    # targets — ``total 15``/``equals 15`` block but ``total score``/
    # ``equal parts``/``amount due`` prose attests.
    + r"|[^\w]+(?i:subtotals?|subtotal(?:ed|led|ing|ling)|"
    + r"totals?|total(?:ed|led|ing|ling)|"
    + r"amount(?:s|ed|ing)?[\s\u2010-\u2015-]*to|"
    + r"equals?|equal(?:ed|led|ing|ling)|equali[sz](?:ed|ing)|"
    + r"equat(?:e|es|ed|ing))(?=\d|[^\w]|[^\d\W]*\d)"
    + _MID + _BRIDGE + r"\d"
    # ``half|twice|double|triple`` rescales with a terminal idiom —
    # ``half as many``/``twice as many``/``double that`` assert a
    # rescaled value without naming a numeral.
    + r"|[^\w]+(?i:half|twice|thrice|double|triple)"
    + r"[\s\u2010-\u2015-]+(?:as[\s\u2010-\u2015-]+(?:many|much)|that|the)\b"
    # Article heads — ``a``/``an``/``the`` — are only markers when an
    # idiom word separates them from the numeral (``a total of 15``,
    # ``an estimated 15``, ``the full 15``) or when the target is a
    # quantifier word (``a few``/``a dozen``/``a score``). Bare
    # ``the 15 patients``/``a 15-item scale``/``the third patient``
    # attest — article+numeral is ordinary prose.
    + r"|[^\w]+(?i:(?:a|an|the)" + _MIDP + _BRIDGE + _NUM
    + r"|(?:a|an)" + _BRIDGE
    + r"(?i:few|couple|dozen|hundred|thousand|million|billion|score|"
    + r"lot|handful|several|gross|lakh|crore|half|quarter)\b)"
    # ``or`` gets an ``=``-free bridge so ``or = 1.5`` (odds-ratio
    # prose) still attests while ``to =15`` blocks.
    + r"|[^\w]+(?:or|Or|oR)(?=\d|[^\w]|[^\d\W]*\d)" + _MID_NO_EQ + _BRIDGE_NO_EQ + _NUM
    # ``of``/``out of``/``per``/``in``/``from``/``among``/``within``
    # get a bracket-excluding introducer: ``n = 10 of 15`` is a
    # fraction idiom but ``n = 10 (of 15 screened)``/``(out of 15
    # screened)``/``(per 100 screened)``/``(in 15 screened)`` are
    # annotations. ``down to``/``equal to`` keep the inclusive
    # introducer — they assert a different number even in parens.
    + r"|[^\w(){}\[\]]+(?i:of|out[\s\u2010-\u2015-]*of|per|in|from|"
    + r"among(?:st)?|within)(?=\d|[^\w]|[^\d\W]*\d)"
    + _MID + _BRIDGE + _NUM
    + r"|[\s\u2010-\u2015\u2212\-:\"'()\[\]{}]+(?i:and|et)(?=\d|[^\w]|[^\d\W]*\d)"
    + _MID + _BRIDGE + _NUM
    + r"|[^\w]+(?i:folds?|\d+(?:\.\d+)?" + _FOLD_SEP + r"*"
    + r"fold(?:s|ed|ing)?|"
    + r"\d+(?:\.\d+)?" + _FOLD_SEP + r"*x\b|"
    # ``Xfold`` compounds split by separator content: glued or any run
    # containing a dash/minus keeps plurals + ``-ed``/``-ing`` — the
    # lookahead requires a dash inside the run so mixed forms like
    # ``pairs - fold``/``double- folded`` still block while pure-space
    # ``pairs fold`` subject+verb prose falls through. Whitespace-only
    # runs then split by suffix AND stem class: ``folds``/``folded``/
    # ``folding`` need a following numeral (approximators tolerated —
    # ``double folded about 15`` blocks; ``two folded conformers``/
    # ``many folds of the membrane``/``scores folded into 15``
    # attest, plural stems can't match at all); bare ``fold`` is
    # unconditional only for magnitude-unambiguous stems
    # (``_FOLD_STEMS_CORE``) and numeral-gated for quantity-noun
    # stems (``_FOLD_STEMS_NOUN`` — ``multiple fold intermediates``
    # attests).
    + r"(?:" + _FOLD_STEMS + r")"
    + r"s?(?:(?=" + _FOLD_SEP + r"*" + _FOLD_SEP_DASH + r")"
    + _FOLD_SEP + r"*|)fold(?:s|ed|ing)?|"
    + r"(?:" + _FOLD_STEMS_SPACED + r")"
    + _FOLD_SEP + r"*fold(?:s|ed|ing)" + _FOLD_FOLLOW_NUM + r"|"
    + r"(?:" + _FOLD_STEMS_CORE + r")"
    + _FOLD_SEP + r"*fold|"
    + r"(?:" + _FOLD_STEMS_NOUN + r")"
    + _FOLD_SEP + r"*fold" + _FOLD_FOLLOW_NUM + r"|"
    + r"percent(?:ages?|ile|s)?|"
    + r"per[\s\u2010-\u2015-]+cent(?:ile)?|per[\s\u2010-\u2015-]+mille|"
    + r"per[\s\u2010-\u2015-]+(?:thousand|million|billion|trillion|lakh|crore)|"
    + r"parts?[\s\u2010-\u2015-]+per[\s\u2010-\u2015-]+"
    + r"(?:thousand|million|billion|trillion)|pct|pp[mtb]|"
    + r"thousands?|millions?|billions?|trillions?|hundreds?|lakhs?|"
    + r"crores?|dozens?|"
    + r"scores(?=[\s\u2010-\u2015-]+of\b|[^\w\s]|$)|"
    + r"squared|cubed|doubled|tripled|quadrupled|"
    + r"halved)\b"
    + r"|[^\w]+(?:(?:or|Or|oR|&|\u204a|\+|et|times)[\s,;\u2010-\u2015-]+"
    + _MID + _BRIDGE
    + r"(?i:more|greater|fewer|less|higher|lower|so|over|under|below|"
    + r"beyond|up|larger|smaller|above|earlier|later|longer|bigger|"
    + r"older|nearer|better|worse|odd|even|thereabouts)|(?i:and|et)"
    + r"[\s,;\u2010-\u2015-]+" + _MID + _BRIDGE
    + r"(?i:more|greater|fewer|less|higher|lower|over|under|below|"
    + r"beyond|up|larger|smaller|above|earlier|later|longer|bigger|"
    + r"older|nearer|better|worse|odd|even|thereabouts))\b"
    + r"|[^\w]+(?:e[+\-\u2010-\u2015\u2212]?\d|E[+\-\u2010-\u2015\u2212]\d)"
    # Standalone rescale/comparison idioms at clause end — ``10 or
    # thereabouts``/``10 give or take``/``10 and change``/``10 and
    # counting``/``10 and then some``/``10 plus``/``10 grand``/``10
    # gross``/``10 score``/``10 times`` describe a value other than
    # the raw's. The ``[^\w]|$`` lookahead keeps ``plus placebo``,
    # ``and change was needed``, ``grand total`` and ``score
    # distributions`` attesting; ``or more``/``and fewer`` live in
    # the anchored comparative arm instead.
    + r"|[^\w]+(?i:thereabouts|"
    + r"give[\s\u2010-\u2015-]*or[\s\u2010-\u2015-]*take|"
    + r"and[\s\u2010-\u2015-]+change|and[\s\u2010-\u2015-]+counting|"
    + r"and[\s\u2010-\u2015-]+then[\s\u2010-\u2015-]+some|"
    + r"and[\s\u2010-\u2015-]+(?:rising|growing|climbing)|"
    + r"and[\s\u2010-\u2015-]+some|"
    + r"more|less|fewer|better|worse|"
    + r"plus|score|gross|grand|times)\b(?=\s*[^\w\s]|$)"
    # Hyphenated approximators — ``10-odd``/``10-ish``/``10-something``.
    + r"|[^\w]*[-\u2010-\u2015](?:odd|ish|something)\b"
    + r"|[^\w]*[%\u2030\u2031\u066a\u2052\u00b0])"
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
_PUNCT_SPACE_PUNCT = re.compile(r"(?<=[^\w\s]) (?![(\[{])(?=[^\w\s])")
_PUNCT_RUN = re.compile(r"[^\w\s]{2,}")
# List separators are exempt from the connector class, but an exempt lead
# char must not shield a following connector or percent sign inside a
# punct run (``n = 10 , -15`` / ``n = 10 ,% of cohort``): collapse
# prefers ``%``/``‰``/``‱``, then the first non-separator char, else the
# run's first char — brackets keep their annotation exemption.
_PUNCT_SHIELDS = frozenset(",;)]}")
_OPEN_BRACKETS = frozenset("([{")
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
        # Subscript letters (NFKC folds these too — belt-and-suspenders)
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
        # Braille pattern blank renders as a space-width gap
        "⠀": " ",
        # Hangul filler letters render blank (ᅟ choseong / ᅠ jungseong;
        # ㅤ and ﾠ fold to ᅠ under NFKC)
        "ᅟ": " ", "ᅠ": " ",
        # Punctuation-shaped modifier/letter chars that defeat every
        # right-continuation arm by being \w (``n = 10 ꞏ000`` renders
        # the Swiss-grouping ``10·000`` that the connector arm blocks)
        "ꞏ": ".", "꞉": ":", "ʻ": "'", "ʼ": "'", "ʹ": "'",
        "ʺ": '"', "ː": ":", "ˑ": ":", "ˈ": "'", "ˌ": "'",
        "ˍ": "-", "ˉ": "-", "ˋ": "'", "˗": "-", "′": "'",
        "″": '"', "‵": "'", "‶": '"',
        # Subscript digits — NFKC folds them too; the rows are
        # belt-and-suspenders so ``e₅`` renders ``e5`` (exponent notation)
        "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
        "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
        # Cyrillic ze renders as digit 3
        "з": "3", "З": "3",
        # More marker-letter lookalikes (no NFKC decomposition):
        # komi DE, palochka, barred/dotted Latin, won/logical-OR
        # symbols that read as ``v``/``w``.
        "\u0501": "d", "\u04c0": "l", "\u04cf": "l", "\u0406": "I",
        "\u0261": "g", "\u0271": "m", "\u04bb": "h", "\u0131": "i",
        "\u027e": "r", "\u014b": "n", "\u019a": "l", "\u00f8": "o",
        "\u04e9": "o", "\u0275": "o", "\u01c0": "l", "\u2228": "v",
        "\u22c1": "v", "\u20a9": "w",
        # Quote-shaped modifier letters that defeat grouping arms
        "\u02bd": "'", "\u02be": "'", "\u02bf": "'",
        "\u02ee": "\"", "\ua78c": "'", "\u1ffe": "'", "\u1fbf": "'",
        "\u1ffd": "'", "\u00b4": "'",
        # Spacing-clone accents — pre-NFKC translate keeps their
        # punct lookalike instead of ``<space>+mark`` -> blank
        "\u02c6": "^", "\u02c7": "v", "\u02d8": "~", "\u02d9": ".",
        "\u02da": "\u00b0", "\u02db": ",", "\u02dc": "~",
        "\u02dd": "\"", "\u02f3": ".", "\u00a8": "\"", "\u00b8": ",",
        # Blank-rendering letters -> space (the post-NFKC pass also
        # catches \u3164/\uffa0 via their \u1160 fold)
        "\u3164": " ", "\uffa0": " ",
        # IPA / Latin-Extended atomic lookalikes — no NFKC
        # decomposition, each renders nearly identically to its
        # ASCII twin inside marker words (``ɑnd``/``ʈo``/``vȿ``/
        # ``wɩthɩn``/``mɩnɩmum``/``oʊt``/``ꭓ``).
        "\u0251": "a", "\u0269": "i", "\u028a": "u", "\u0288": "t",
        "\u023f": "s", "\u021b": "t", "\u0219": "s", "\u0240": "z",
        "\u0273": "n", "\u0272": "n", "\u027d": "r", "\u027c": "r",
        "\u024d": "r", "\u0257": "d", "\u0256": "d", "\u025b": "e",
        "\u0258": "e", "\u0268": "i", "\u026b": "l", "\u026c": "l",
        "\u026d": "l", "\u2c61": "l", "\u0289": "u", "\u0263": "y",
        "\u2c65": "a", "\u023c": "c", "\u0236": "t", "\u2c66": "t",
        "\u1d75": "t", "\u0195": "h", "\u1d0e": "n", "\u1d10": "o",
        "\u2c78": "e", "\u2c79": "r", "\u2c7a": "o", "\u03f3": "j",
        "\u025f": "f", "\u0284": "j", "\u0286": "s", "\u0267": "h",
        "\ua7d3": "p", "\ua7d5": "w", "\ua7b5": "b", "\ua7b7": "w",
        "\uab3d": "o", "\uab3e": "o",
        # Chi/x-family letterforms (renders exactly ``x``)
        "\uab53": "x", "\uab54": "x", "\uab55": "x", "\uab56": "x",
        "\uab57": "x", "\uab58": "x", "\uab59": "x",
        # Cherokee uppercase Latin lookalikes — marker arms are
        # case-insensitive so folding to ASCII caps still closes the
        # hole (Cherokee smalls \uab70+ deferred — see TODOS).
        "\u13a0": "D", "\u13a1": "E", "\u13a2": "T", "\u13a4": "U",
        "\u13b3": "L", "\u13bb": "M", "\u13c1": "N", "\u13d0": "S",
        "\u13d4": "W", "\u13da": "V", "\u13df": "L", "\u13de": "L",
        "\u13e2": "C", "\u13e3": "C", "\u13e6": "G", "\u13e9": "W",
        "\u13f0": "Y",
        # Armenian Latin lookalikes (letter-shaped confusables)
        "\u0585": "o", "\u0555": "O", "\u0570": "h", "\u0540": "H",
        "\u054f": "T", "\u0544": "M", "\u0545": "Y", "\u054d": "U",
        "\u0550": "R", "\u0551": "C", "\u056b": "i",
        "\u0586": "f",
    }
)


def _collapse_punct_run(match: "re.Match[str]") -> str:
    """Collapse a punct run to its strongest char: per-mille first; then
    the first non-separator char wins by position — an open bracket and
    a connector compete fairly, so ``(-`` keeps ``(`` (annotation like
    ``n = 10 (-15)``) but ``,-(`` / ``-(`` keep ``-`` (the connector is
    visible and leads); ``,``/``;``/close brackets shield nothing."""
    run = match.group(0)
    for ch in run:
        if ch in _PER_MILLE:
            return ch
    for ch in run:
        if ch in _OPEN_BRACKETS or ch not in _PUNCT_SHIELDS:
            return ch
    return run[0]


def _normalize_boundary_text(text: str) -> str:
    """Run the tail-normalization pipeline (homoglyph translate before NFKC
    so separator-letters become real punct before the punct-run collapse and
    spacing-clone accents keep their punct lookalike instead of decomposing
    into ``<space>+mark`` -> invisible blank)."""
    tail = text.translate(_HOMOGLYPH_TABLE)
    tail = strip_format_chars(unicodedata.normalize("NFKC", tail))
    # Second pass catches lookalikes NFKC produces (\u3164/\uffa0 fold to
    # \u1160).
    tail = tail.translate(_HOMOGLYPH_TABLE)
    tail = _WHITESPACE_RUN.sub(" ", tail)
    tail = _PUNCT_SPACE_PUNCT.sub("", tail)
    return _PUNCT_RUN.sub(_collapse_punct_run, tail)


def _raw_token_positions(
    raw: str,
    full_text: str,
    span_start: int,
    span_end: int,
    claimed: frozenset[str] = frozenset(),
) -> list[int]:
    """Start offsets of every valid ``raw`` occurrence inside the span.

    Same predicate as the historical ``_raw_token_in_span`` bool check —
    boundaries are judged against the full text, not the span slice, so a
    forged span cannot end mid-token to hide a continuing digit
    (``p < 0.05`` carved out of ``p < 0.051``). The right boundary is
    evaluated on a normalized tail window (Cf-stripped, whitespace- and
    punct-collapsed) so invisible or repetitive filler can neither hide a
    continuation marker nor push it past the window. Positions are returned
    so callers can additionally require stat co-location (TODO-11 v).
    """
    stripped = raw.strip()
    if not stripped:
        return []
    pattern = re.compile(r"(?<![\w.+-])" + re.escape(stripped))
    positions: list[int] = []
    for match in pattern.finditer(full_text):
        if not (span_start <= match.start() and match.end() <= span_end):
            continue
        # Collect up to _BOUNDARY_WINDOW normalized chars — the boundary
        # metric is post-normalization distance, not raw distance, so
        # Cf/mark spam, whitespace runs, and punct chains all collapse
        # before the window applies (full order documented at the
        # constants above). The raw scan is capped; when the cap
        # truncates the tail *and* the normalized window stays short,
        # the boundary cannot be proven — fail closed.
        raw_tail = full_text[match.end() : match.end() + _BOUNDARY_RAW_SCAN]
        complete = match.end() + _BOUNDARY_RAW_SCAN >= len(full_text)
        tail = _normalize_boundary_text(raw_tail)
        tail = tail[:_BOUNDARY_WINDOW]
        if not complete and len(tail) < _BOUNDARY_WINDOW:
            continue
        if tail and unicodedata.category(tail[0]) == "Mc":
            continue  # spacing mark renders on the last digit — glued
        # Left boundary: invisible chars (format controls, marks,
        # non-printing C*) between a word char and the raw still count as
        # glued (``xn = 10`` / ``x\x01n`` render ``xn = 10``); real
        # whitespace stays a boundary.
        left = match.start() - 1
        while left >= 0 and is_boundary_invisible(full_text[left]):
            left -= 1
        if left >= 0 and is_word_glue(full_text[left]):
            continue
        # An adjacent stat-shaped continuation normally blocks (an
        # unclaimed quantity must not ride along silently), but a
        # continuation whose stripped text *is* another stat the claim
        # itself attests is accounted for — skip it and keep scanning
        # for an unclaimed one beyond it.
        rest = tail
        while True:
            cont = _RAW_RIGHT_CONTINUATION.match(rest)
            if cont is None:
                positions.append(match.start())
                break
            seg = re.sub(r"^[^\w]+", "", cont.group(0).lstrip())
            # Only digit-leading segs can be claimed raws (effect sizes
            # are ``1.8-fold``/``1.8x``/numeric-shaped); a letter-leading
            # seg (``or -5``/``to -5``/``and -5``) is a marker-headed
            # poison continuation no honest raw takes — never exempt it.
            if seg in claimed and seg[:1].isdigit():
                rest = rest[cont.end() :]
                continue
            break
    return positions


# TODO-11(v): stat raws must co-occur inside ONE sentence of the evidence
# span. Sentence ends are terminal ``.!?`` runs (plus closing quotes /
# brackets) followed by whitespace; decimals never match because their
# inner period is not followed by whitespace. Abbreviation tails
# (``et al.``, ``e.g.``, ``Fig.``, ``ca.``, initials, single letters) do
# NOT split — a missed split only weakens the check, while a false split
# could reject an honest claim, so the guard errs toward merging.
_SENTENCE_END = re.compile(r"[.!?]+[\"'”’)\]]*\s+")

_ABBREVIATION_TAIL = re.compile(
    r"(?:^|[\s(\[{])(?:"
    r"e\.g|i\.e|etc|vs|cf|al|fig|dr|mr|mrs|ms|prof|sr|jr|st|vol|no|"
    r"approx|ca|est|pp|ed|inc|ltd|co|jan|feb|mar|apr|jun|jul|aug|sep|"
    r"sept|oct|nov|dec|a\.m|p\.m|[a-z]"
    r")$",
    re.IGNORECASE,
)


def _sentence_end_offsets(
    full_text: str, span_start: int, span_end: int
) -> list[int]:
    """Offsets just past each in-span sentence boundary (post-whitespace)."""
    ends: list[int] = []
    for match in _SENTENCE_END.finditer(full_text, span_start, span_end):
        prefix = full_text[max(0, match.start() - 24) : match.start()]
        if _ABBREVIATION_TAIL.search(prefix):
            continue
        ends.append(match.end())
    return ends


def _stats_share_sentence(
    position_lists: list[list[int]],
    sentence_ends: list[int],
) -> bool:
    """True iff some sentence window contains an occurrence of every raw."""
    if not position_lists:
        return True
    index_sets = [
        {bisect.bisect_right(sentence_ends, pos) for pos in positions}
        for positions in position_lists
    ]
    return bool(set.intersection(*index_sets))


# EXP-A tuple-field gate: entity fields must appear verbatim (whitespace-
# normalized, case-sensitive) inside the claimed evidence span; direction is
# checked against the closed cue lexicon (``DIRECTION_VERBS``) because enum
# values like ``no_effect`` never literally appear in prose. Normalization
# (EntityCanonicalizer aliases) applies only after admission — matching here
# is deliberately lexical so the zero-fabrication moat holds for LLM
# proposers too.
_WS_RUN = re.compile(r"\s+")

_DIRECTION_CUES: dict[EffectDirection, tuple[str, ...]] = {
    direction: tuple(
        cue for cue, mapped in DIRECTION_VERBS.items() if mapped is direction
    )
    for direction in EffectDirection
}


def _ws_norm(text: str) -> str:
    return _WS_RUN.sub(" ", text).strip()


def _tuple_field_failures(claim: ScientificClaim) -> list[VerificationFailureReason]:
    span_text = _ws_norm(claim.evidence_span.verbatim_text)
    claim_tuple = claim.claim_tuple
    failures: list[VerificationFailureReason] = []
    for value, reason in (
        (claim_tuple.intervention, VerificationFailureReason.INTERVENTION_NOT_VERBATIM),
        (claim_tuple.condition, VerificationFailureReason.CONDITION_NOT_VERBATIM),
        (claim_tuple.outcome, VerificationFailureReason.OUTCOME_NOT_VERBATIM),
        (claim_tuple.comparator, VerificationFailureReason.COMPARATOR_NOT_VERBATIM),
    ):
        if _ws_norm(value) not in span_text:
            failures.append(reason)
    haystack = span_text.casefold()
    if not any(
        _ws_norm(cue).casefold() in haystack for cue in _DIRECTION_CUES[claim_tuple.direction]
    ):
        failures.append(VerificationFailureReason.DIRECTION_NOT_SUPPORTED)
    return failures


def verify_claim_verbatim(
    paper: Paper,
    claim: ScientificClaim,
    *,
    paper_doi_verbatim: bool | None = None,
) -> ClaimVerificationResult:
    """Verify a claim against its paper's full text.

    ``paper_doi_verbatim`` is an optional precomputed
    ``doi_is_verbatim(paper.doi, paper.full_text)`` for batch callers that
    re-verify many claims per paper (``ClaimGraph.from_dict``): the DOI
    scan is O(full_text) and its result is identical for every claim on
    the paper, since ``claim.doi == paper.doi`` is required to reach the
    attestation branch. ``None`` computes it per call as before.
    """
    failures: list[VerificationFailureReason] = []

    if claim.paper_id != paper.paper_id:
        failures.append(VerificationFailureReason.SPAN_OUT_OF_BOUNDS)

    if not DOI_PATTERN.match(claim.doi) or not DOI_PATTERN.match(paper.doi):
        failures.append(VerificationFailureReason.INVALID_DOI_FORMAT)

    if claim.doi != paper.doi:
        failures.append(VerificationFailureReason.DOI_NOT_VERBATIM_IN_SOURCE)
    elif paper.doi_provenance is DoiProvenance.PARSED and not (
        doi_is_verbatim(claim.doi, paper.full_text)
        if paper_doi_verbatim is None
        else paper_doi_verbatim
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
    stat_raws = [stats.p_value_raw, stats.sample_size_raw]
    if stats.effect_size_raw is not None:
        stat_raws.append(stats.effect_size_raw)
    claimed_norm = frozenset(
        _normalize_boundary_text(r.strip())
        for r in stat_raws
        if _EFFECT_TOKEN_PATTERN.search(r.strip())
    )

    # Positions are computed once per raw and reused for both the
    # verbatim-presence check and the TODO-11(v) same-sentence
    # co-location requirement.
    positioned: list[tuple[str, list[int]]] = [
        (
            raw,
            _raw_token_positions(
                raw,
                paper.full_text,
                span.start_char,
                span.end_char,
                claimed_norm - {_normalize_boundary_text(raw)},
            ),
        )
        for raw in stat_raws
    ]

    if not positioned[0][1]:
        failures.append(VerificationFailureReason.P_VALUE_NOT_VERBATIM)
    else:
        p_match = _P_TOKEN_PATTERN.match(stats.p_value_raw.strip())
        if p_match is None:
            failures.append(VerificationFailureReason.P_VALUE_NUMERIC_MISMATCH)
        else:
            op_raw, val_raw = p_match.group(1), p_match.group(2)
            expected_op = _parse_operator(op_raw)
            parsed_val = float(val_raw)
            if expected_op != stats.p_operator or parsed_val != stats.p_value:
                failures.append(VerificationFailureReason.P_VALUE_NUMERIC_MISMATCH)

    if not positioned[1][1]:
        failures.append(VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM)
    else:
        n_match = _N_TOKEN_PATTERN.match(stats.sample_size_raw.strip())
        if n_match is None or int(n_match.group(1)) != stats.sample_size:
            failures.append(VerificationFailureReason.SAMPLE_SIZE_NUMERIC_MISMATCH)

    if stats.effect_size_raw is not None and (
        _EFFECT_TOKEN_PATTERN.search(stats.effect_size_raw.strip()) is None
        or not positioned[2][1]
    ):
        failures.append(VerificationFailureReason.EFFECT_SIZE_NOT_VERBATIM)

    # TODO-11(v): every attested stat raw must share one sentence inside
    # the span — independent per-raw attestation anywhere in the span let
    # a multi-sentence quote recombine statistics stated in different
    # sentences. Runs only when all raws are verbatim-present so it never
    # double-reports a NOT_VERBATIM failure.
    if all(positions for _, positions in positioned) and not _stats_share_sentence(
        [positions for _, positions in positioned],
        _sentence_end_offsets(
            paper.full_text, span.start_char, span.end_char
        ),
    ):
        failures.append(VerificationFailureReason.STAT_EVIDENCE_NOT_COLOCATED)

    failures.extend(_tuple_field_failures(claim))

    return ClaimVerificationResult(
        claim_id=claim.claim_id,
        paper_id=paper.paper_id,
        verified=len(failures) == 0,
        failures=tuple(failures),
    )


def verify_paper_claims(
    paper: Paper,
    claims: Sequence[ScientificClaim],
    *,
    additional_results: Sequence[ClaimVerificationResult] = (),
    review_items: Sequence[ReviewStagingItem] = (),
) -> PaperVerificationReport:
    """Verify extracted claims; ``additional_results`` carries pre-gate
    rejections (e.g. EXP-A span-resolution failures) into the same report so
    ``rejected_claim_ids`` and the failure histogram stay complete."""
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

    if any(r.verified for r in additional_results):
        raise ValueError("additional_results must be pre-gate rejections")
    # Pre-gate rejections (span resolution etc.) are failures by construction.
    results: list[ClaimVerificationResult] = list(additional_results)
    verified_claims: list[ScientificClaim] = []
    rejected_ids: list[str] = [r.claim_id for r in additional_results]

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
        review_items=tuple(review_items),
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
