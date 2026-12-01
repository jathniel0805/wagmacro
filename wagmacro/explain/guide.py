"""The event guide: what each kind of release usually does to a currency.

THIS IS A REVIEWED TABLE, NOT A PREDICTION.

Each entry says how a currency USUALLY reacts when a release comes in
above or below forecast, and one short reason why. Markets do not always
follow the textbook — a hot inflation print does little if the central
bank has already said it will not move — so the board labels these
"usual reaction", never "will happen".

Three rules keep it honest:

  1. Matching is substring, case-insensitive, FIRST MATCH WINS, so the
     table runs specific-before-general and tone events come first
     ("Rate Statement" must not be read as a rate decision).

  2. Where the scorer's own CALENDAR_DIRECTION table also knows an
     indicator, the two MUST agree on direction. `test_explain.py`
     checks every entry, so the card can never say "higher is good"
     while the score treats it as bad.

  3. An event title that matches nothing gets NO impact line. A missing
     line is visible and harmless; a guessed one is neither.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..core.types import Currency

COUNTRY: dict[Currency, str] = {
    Currency.AUD: "Australia",
    Currency.CAD: "Canada",
    Currency.EUR: "the eurozone",
    Currency.GBP: "the UK",
    Currency.JPY: "Japan",
    Currency.NZD: "New Zealand",
    Currency.USD: "the US",
}

#: Shown beside the code in a card header.
NAME: dict[Currency, str] = {
    Currency.AUD: "Australia",
    Currency.CAD: "Canada",
    Currency.EUR: "Eurozone",
    Currency.GBP: "United Kingdom",
    Currency.JPY: "Japan",
    Currency.NZD: "New Zealand",
    Currency.USD: "United States",
}

#: For "Japanese interest rates", "US data" — reads better than
#: "the US's interest rates".
ADJ: dict[Currency, str] = {
    Currency.AUD: "Australian",
    Currency.CAD: "Canadian",
    Currency.EUR: "Eurozone",
    Currency.GBP: "UK",
    Currency.JPY: "Japanese",
    Currency.NZD: "New Zealand",
    Currency.USD: "US",
}

CENTRAL_BANK: dict[Currency, str] = {
    Currency.AUD: "the RBA",
    Currency.CAD: "the Bank of Canada",
    Currency.EUR: "the ECB",
    Currency.GBP: "the Bank of England",
    Currency.JPY: "the Bank of Japan",
    Currency.NZD: "the RBNZ",
    Currency.USD: "the Fed",
}


class Kind(str, Enum):
    DATA = "data"        # a number vs a forecast
    POLICY = "policy"    # an interest-rate decision
    VOTES = "votes"      # how a committee split
    TONE = "tone"        # speeches, statements, minutes — words, not numbers


@dataclass(frozen=True, slots=True)
class Guide:
    needle: str
    kind: Kind
    #: For DATA: does an above-forecast print USUALLY lift the currency?
    #: None for the word-driven kinds, where there is no "above".
    higher_bullish: bool | None
    #: One short reason, written for the above-forecast case. May use
    #: {cb} for the currency's central bank.
    why: str


# --------------------------------------------------------------------------
# The table. Order matters — see rule 1.
# --------------------------------------------------------------------------

_TONE_WHY = "words about future rates move the currency more than any number"

GUIDE: tuple[Guide, ...] = (
    # ---- words, not numbers — checked first --------------------------------
    Guide("speaks", Kind.TONE, None, _TONE_WHY),
    Guide("testifies", Kind.TONE, None, _TONE_WHY),
    Guide("press conference", Kind.TONE, None, _TONE_WHY),
    Guide("minutes", Kind.TONE, None,
          "shows how close {cb} came to changing rates"),
    Guide("statement", Kind.TONE, None, _TONE_WHY),
    Guide("policy summary", Kind.TONE, None, _TONE_WHY),
    Guide("policy report", Kind.TONE, None, _TONE_WHY),
    Guide("outlook report", Kind.TONE, None, _TONE_WHY),
    Guide("votes", Kind.VOTES, None,
          "shows which way {cb} is leaning for the next meeting"),

    # ---- interest-rate decisions -------------------------------------------
    Guide("rate decision", Kind.POLICY, True, "higher rates attract money"),
    Guide("cash rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("official bank rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("federal funds rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("main refinancing rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("deposit facility rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("policy rate", Kind.POLICY, True, "higher rates attract money"),
    Guide("overnight rate", Kind.POLICY, True, "higher rates attract money"),

    # ---- jobs that run backwards: higher is WORSE ---------------------------
    Guide("unemployment rate", Kind.DATA, False, "more people out of work"),
    Guide("unemployment claims", Kind.DATA, False,
          "more people filing for jobless benefits"),
    Guide("jobless claims", Kind.DATA, False,
          "more people filing for jobless benefits"),
    Guide("continuing claims", Kind.DATA, False,
          "more people staying on jobless benefits"),
    Guide("claimant count", Kind.DATA, False,
          "more people claiming jobless benefits"),

    # ---- wages — before inflation, "wage price index" is about pay ---------
    Guide("average hourly earnings", Kind.DATA, True,
          "rising pay feeds inflation, so {cb} keeps rates higher"),
    Guide("average earnings", Kind.DATA, True,
          "rising pay feeds inflation, so {cb} keeps rates higher"),
    Guide("wage price index", Kind.DATA, True,
          "rising pay feeds inflation, so {cb} keeps rates higher"),
    Guide("employment cost index", Kind.DATA, True,
          "rising pay feeds inflation, so {cb} keeps rates higher"),
    Guide("labor cost", Kind.DATA, True,
          "rising pay feeds inflation, so {cb} keeps rates higher"),

    # ---- inflation ---------------------------------------------------------
    Guide("core cpi", Kind.DATA, True,
          "hotter prices push {cb} to keep rates high or raise them"),
    Guide("cpi", Kind.DATA, True,
          "hotter prices push {cb} to keep rates high or raise them"),
    Guide("core pce", Kind.DATA, True,
          "hotter prices push {cb} to keep rates high or raise them"),
    Guide("pce", Kind.DATA, True,
          "hotter prices push {cb} to keep rates high or raise them"),
    Guide("ppi", Kind.DATA, True,
          "rising factory prices usually reach shoppers later"),
    Guide("inflation", Kind.DATA, True,
          "hotter prices push {cb} to keep rates high or raise them"),

    # ---- jobs --------------------------------------------------------------
    Guide("non-farm employment", Kind.DATA, True, "more jobs, stronger economy"),
    Guide("employment change", Kind.DATA, True, "more jobs, stronger economy"),
    Guide("payrolls", Kind.DATA, True, "more jobs, stronger economy"),
    Guide("job openings", Kind.DATA, True, "firms still hiring"),

    # ---- growth and activity -----------------------------------------------
    Guide("gdp", Kind.DATA, True, "faster growth supports higher rates"),
    Guide("pmi", Kind.DATA, True,
          "businesses busier (above 50 means growing)"),
    Guide("ism", Kind.DATA, True,
          "businesses busier (above 50 means growing)"),
    Guide("tankan", Kind.DATA, True, "big Japanese firms more confident"),
    Guide("ifo", Kind.DATA, True, "German businesses more confident"),
    Guide("zew", Kind.DATA, True, "investors more upbeat on the economy"),
    Guide("business confidence", Kind.DATA, True, "businesses more upbeat"),
    Guide("business climate", Kind.DATA, True, "businesses more upbeat"),
    Guide("retail sales", Kind.DATA, True, "shoppers spending more"),
    Guide("consumer confidence", Kind.DATA, True, "households more upbeat"),
    Guide("consumer sentiment", Kind.DATA, True, "households more upbeat"),
    Guide("industrial production", Kind.DATA, True, "factories busier"),
    Guide("manufacturing production", Kind.DATA, True, "factories busier"),
    Guide("factory orders", Kind.DATA, True, "more orders for factories"),
    Guide("durable goods", Kind.DATA, True, "more orders for big-ticket goods"),
    Guide("building permits", Kind.DATA, True, "more homes about to be built"),
    Guide("building approvals", Kind.DATA, True, "more homes about to be built"),
    Guide("housing starts", Kind.DATA, True, "more homes being built"),
    Guide("home sales", Kind.DATA, True, "housing market stronger"),

    # ---- money flowing in and out ------------------------------------------
    Guide("trade balance", Kind.DATA, True,
          "more money flowing into the country than out"),
    Guide("current account", Kind.DATA, True,
          "more money flowing into the country than out"),
)


def lookup(title: str) -> Guide | None:
    """First matching entry for an event title, or None."""
    lowered = title.lower()
    for entry in GUIDE:
        if entry.needle in lowered:
            return entry
    return None


@dataclass(frozen=True, slots=True)
class Impact:
    """The two lines shown under an event."""

    up: str     # what lifts the currency
    down: str   # what drops it


def impact_for(title: str, currency: Currency) -> Impact | None:
    """The usual-reaction lines for one event, or None if unrecognised."""
    entry = lookup(title)
    if entry is None:
        return None

    cb = CENTRAL_BANK[currency]
    why = entry.why.format(cb=cb)
    code = currency.value

    if entry.kind is Kind.TONE:
        return Impact(
            up=f"Hawkish (hints at higher rates) → {code} ▲",
            down=f"Dovish (hints at cuts) → {code} ▼  · {why}",
        )
    if entry.kind is Kind.VOTES:
        return Impact(
            up=f"More votes to raise rates → {code} ▲",
            down=f"More votes to cut → {code} ▼  · {why}",
        )
    if entry.kind is Kind.POLICY:
        return Impact(
            up=f"Hike, or a tougher message than expected → {code} ▲",
            down=f"Cut, or a softer message than expected → {code} ▼  · "
                 f"if the rate matches forecast, the statement's tone decides",
        )

    # DATA
    if entry.higher_bullish:
        return Impact(
            up=f"Above forecast → {code} ▲  ({why})",
            down=f"Below forecast → {code} ▼",
        )
    return Impact(
        up=f"Below forecast → {code} ▲",
        down=f"Above forecast → {code} ▼  ({why})",
    )


def is_rate_decision(title: str) -> bool:
    entry = lookup(title)
    return entry is not None and entry.kind is Kind.POLICY
