"""The rule book behind "Events in play" — 15 themes, written in advance.

This is the reviewed document "Events in Play — Rule Book" (14 Dec 2026,
reviewed by Jath and his coach) turned into data. Each theme has the
words that trigger it and the "If… → usually…" lines a card shows. The
lines say what USUALLY happens first, never what will happen; arrows
show direction only, not size. Nothing here is ever scored.

Three kinds of theme:

    global    moves several currencies at once (tariffs, oil, war,
              risk-off, China, gold). Lit on every card its lines name.
    bank      one per central bank, plus Japan intervention and Fed
              independence. Lit on that currency's card only.
    country   politics, debt, inflation, housing. Lit on the card of the
              country the headline names ("that currency").

Where a trigger word is ambiguous in a headline ("strike" by workers,
"mines" of a miner, "crash" of a plane, "war" in "trade war") the
pattern below narrows it. Those narrowings are marked GUARD.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..core.types import Currency

C = Currency
UP, DOWN = 1, -1
THAT = None          # "that currency": the country the headline names


def _rx(pattern: str, *, case: bool = False) -> re.Pattern:
    return re.compile(pattern, 0 if case else re.IGNORECASE)


@dataclass(frozen=True)
class Line:
    cond: str                                       # "If fighting escalates"
    moves: tuple[tuple[Currency | None, int], ...]  # (currency or THAT, UP/DOWN)
    why: str


@dataclass(frozen=True)
class Theme:
    key: str
    name: str
    scope: str                          # "global" | "bank" | "country"
    lines: tuple[Line, ...]
    trigger: re.Pattern | None = None   # matched on the HEADLINE only
    bank: Currency | None = None        # bank themes: whose bank
    needs: re.Pattern | None = None     # extra words the headline must also hold

    def currencies(self) -> frozenset[Currency]:
        return frozenset(c for ln in self.lines for c, _d in ln.moves if c is not None)


# --------------------------------------------------------------------------
# Who a headline is about
# --------------------------------------------------------------------------

_NOT_US_DOLLAR = ("australian ", "canadian ", "new zealand ", "aussie ",
                  "kiwi ", "nz ", "hong kong ", "singapore ", "taiwan ")
_DOLLAR = "".join(f"(?<!{w})" for w in _NOT_US_DOLLAR) + r"\bdollar\b"

#: (words, matched in any case) and (acronyms, matched as written).
COUNTRY: dict[Currency, tuple[re.Pattern, re.Pattern]] = {
    C.USD: (_rx(r"united states|\bamerica|\bwashington\b|white house|\btrump\b|"
                r"wall street|\btreasur(y|ies)\b|greenback|" + _DOLLAR),
            _rx(r"\bU\.S\.|\bUS\b|\bUSA\b|\bUSD\b|\bFed\b|\bFOMC\b", case=True)),
    C.EUR: (_rx(r"\beuro\b|eurozone|euro area|european|\bgerman|\bfrance\b|\bfrench\b|"
                r"\bital(y|ian)\b|\bspain\b|\bspanish\b|\bbrussels\b|lagarde"),
            _rx(r"\bEU\b|\bECB\b|\bEUR\b", case=True)),
    C.GBP: (_rx(r"\bbritain\b|\bbritish\b|\bsterling\b|\bpound\b|\bengland\b|\bgilts?\b"),
            _rx(r"\bUK\b|\bU\.K\.|\bBoE\b|\bBOE\b|\bGBP\b", case=True)),
    C.JPY: (_rx(r"\bjapan|\byen\b|\btokyo\b|\bnikkei\b"),
            _rx(r"\bBoJ\b|\bBOJ\b|\bJGBs?\b|\bJPY\b", case=True)),
    C.AUD: (_rx(r"\baustralia|\baussie\b|\bcanberra\b"),
            _rx(r"\bRBA\b|\bASX\b|\bAUD\b", case=True)),
    C.CAD: (_rx(r"\bcanad(a|ian)\b|\bloonie\b|\bottawa\b"),
            _rx(r"\bBoC\b|\bBOC\b|\bCAD\b|\bTSX\b", case=True)),
    C.NZD: (_rx(r"new zealand|\bkiwi\b|\bwellington\b|\bauckland\b"),
            _rx(r"\bNZ\b|\bRBNZ\b|\bNZD\b", case=True)),
}

#: A global theme also accepts a headline about a major market or China.
MAJOR_MARKET = _rx(r"\boil\b|\bcrude\b|\bbrent\b|\bwti\b|\bopec\b|\bgold\b|\bbullion\b|"
                   r"\bstocks?\b|\bshares\b|\bequit(y|ies)\b|\bs&p\b|\bnasdaq\b|\bdow\b|"
                   r"\bbonds?\b|\byields?\b|\bchina\b|\bchinese\b|\bpboc\b|\byuan\b")


def countries_in(title: str) -> frozenset[Currency]:
    return frozenset(c for c, (words, acr) in COUNTRY.items()
                     if words.search(title) or acr.search(title))


# --------------------------------------------------------------------------
# Housekeeping that lights nothing (matching rule 3)
# --------------------------------------------------------------------------

#: Items from a CENTRAL-BANK feed that are housekeeping, not policy.
ROUTINE = _rx(r"\baccounts\b|balance sheet|\bappoint|enforcement action|\bpayments?\b|"
              r"bank ?notes?|\bstatistic|outright purchase|\boperations?\b|"
              r"auction results|\bresults of\b|time deposit|\bconsultation|"
              r"\bfinal rules?\b|\bregulat|\bsupervis|\bfinalists?\b|\bcareers?\b|"
              r"\brecruit|tokeni[sz]ation|\bH\.4\.1\b")

#: China's daily yuan fixing, from any feed: routine every morning.
ROUTINE_ANYWHERE = _rx(r"reference rate|\bmidpoint\b|\bfixing\b.*\b(cny|yuan)\b|"
                       r"\busd/ ?cny\b")


# --------------------------------------------------------------------------
# Central-bank tone, read from the headline's own words
# --------------------------------------------------------------------------

HAWKISH = _rx(r"\bhik(e|es|ed|ing)\b|\btighten|\bhawk|too high|higher for longer|"
              r"\brais(e|es|ed|ing)\b[^.]{0,30}\brates?\b|"
              r"\b(rate|ocr)s? (rise|increase)|\b(rates?|ocr)\b[^.]{0,20}\bincreas|"
              r"\bincreas\w*\b[^.]{0,30}\b(policy|cash|interest|bank) rate")
DOVISH = _rx(r"\bcuts?\b|\bcutting\b|\beas(e|es|ed|ing)\b|\bdovish|"
             r"\blower(s|ed|ing)?\b[^.]{0,20}\brates?\b|"
             r"\breduc\w*\b[^.]{0,30}\brates?\b")


def tone(title: str) -> str | None:
    """'hawkish', 'dovish', or None when the words say neither or both."""
    h, d = bool(HAWKISH.search(title)), bool(DOVISH.search(title))
    if h and not d:
        return "hawkish"
    if d and not h:
        return "dovish"
    return None


# --------------------------------------------------------------------------
# The themes
# --------------------------------------------------------------------------

def _bank(ccy: Currency, name: str, words: str, distinct: str = "",
          common: str = "") -> Theme:
    """A central-bank theme. `words` and `distinct` names light it alone;
    `common` surnames (Lane, Bailey, Cook…) only beside a bank word, so
    Tim Cook or a Bailey bridge does not light the Fed or the BoE."""
    alone = words + (f"|{distinct}" if distinct else "")
    pattern = rf"(?:{alone})"
    if common:
        pattern += rf"|(?=.*(?:{words}))(?:.*\b(?:{common})\b)"
    return Theme(
        key=f"bank_{ccy.value.lower()}", name=name, scope="bank", bank=ccy,
        trigger=re.compile(pattern, re.IGNORECASE),
        lines=(Line("Hawkish (hike, tighten, inflation too high)", ((ccy, UP),),
                    "Higher expected rates attract money."),
               Line("Dovish (cut, ease, growth concerns)", ((ccy, DOWN),),
                    "Lower expected rates push money away.")))


THEMES: tuple[Theme, ...] = (
    # ---- global ----------------------------------------------------------
    Theme("tariffs", "Tariffs and trade war", "global",
          trigger=_rx(r"\btariffs?\b|trade war|import dut(y|ies)|export curbs?|trade deal"),
          lines=(
              Line("If new or higher US tariffs are announced",
                   ((C.JPY, UP), (C.AUD, DOWN), (C.NZD, DOWN), (C.CAD, DOWN),
                    (C.EUR, DOWN), (C.USD, DOWN)),
                   "Haven demand for JPY; exporters to China and the US lose; USD "
                   "has more often fallen than risen on big tariff news since 2025."),
              Line("If tariffs are paused, cut or a trade deal is signed",
                   ((C.AUD, UP), (C.NZD, UP), (C.CAD, UP), (C.JPY, DOWN)),
                   "Risk appetite returns to trade-exposed currencies."),
              Line("If tariffs target Canada directly", ((C.CAD, DOWN),),
                   "The US buys about three-quarters of Canada's exports."))),
    Theme("oil", "Oil price shock", "global",
          # GUARD: tanker and pipeline count only beside oil, gas or energy.
          trigger=_rx(r"\boil\b|\bcrude\b|\bbrent\b|\bwti\b|\bopec\b|"
                      r"(?=.*\b(oil|gas|energy)\b).*\b(tankers?|pipelines?)\b"),
          lines=(
              Line("If oil jumps", ((C.CAD, UP), (C.JPY, DOWN), (C.EUR, DOWN)),
                   "Canada exports oil; Japan and the euro area import it."),
              Line("If oil falls sharply", ((C.CAD, DOWN), (C.JPY, UP)),
                   "The reverse."))),
    Theme("war", "War and geopolitics", "global",
          # GUARD: not "trade/price/currency war"; "strike" only military;
          # "mines" only at sea.
          trigger=_rx(r"(?<!trade )(?<!price )(?<!currency )\bwar\b|\bmissiles?\b|"
                      r"\b(air|missile|drone|military)[ -]?strikes?\b|\bstrikes? on\b|"
                      r"\binvasion\b|\binvade|\boffensive\b|\bceasefire\b|\bsanctions?\b|"
                      r"\bhit mines\b|\b(naval|sea) mines\b"),
          lines=(
              Line("If fighting escalates or a new front opens",
                   ((C.JPY, UP), (C.USD, UP), (C.AUD, DOWN), (C.NZD, DOWN)),
                   "Money moves to havens and out of risk-sensitive currencies."),
              Line("If there is a ceasefire or de-escalation",
                   ((C.AUD, UP), (C.NZD, UP), (C.JPY, DOWN)),
                   "Havens are unwound."))),
    Theme("riskoff", "Risk-off and market stress", "global",
          # GUARD: "crash" only of a market, not a plane.
          trigger=_rx(r"sell-?off|\brisk-off\b|\bturmoil\b|bank run|bank failure|"
                      r"\bdefault(s|ed)?\b|credit event|"
                      r"(?=.*\b(stocks?|shares|markets?|equit\w+|bitcoin|crypto)\b).*\bcrash"),
          lines=(
              Line("If stocks fall hard or a bank or borrower fails",
                   ((C.JPY, UP), (C.USD, UP), (C.AUD, DOWN), (C.NZD, DOWN),
                    (C.CAD, DOWN), (C.GBP, DOWN)),
                   "Carry trades funded in JPY are closed; risk currencies are sold."),
              Line("If markets recover after the stress",
                   ((C.AUD, UP), (C.NZD, UP), (C.JPY, DOWN)),
                   "The reverse."))),
    Theme("china", "China growth and stimulus", "global",
          trigger=_rx(r"\bpboc\b|people'?s bank of china|\bchina\b.*\bstimulus\b|"
                      r"\bstimulus\b.*\bchina\b|\byuan\b|\bcny\b"),
          lines=(
              Line("If China announces stimulus or growth beats",
                   ((C.AUD, UP), (C.NZD, UP)),
                   "China is the largest buyer of Australian and New Zealand exports."),
              Line("If China data disappoints or the yuan is fixed much weaker",
                   ((C.AUD, DOWN), (C.NZD, DOWN)),
                   "Weaker demand for their exports."))),
    Theme("gold", "Gold", "global",
          trigger=_rx(r"\bgold\b|\bbullion\b|\bxau"),
          lines=(
              Line("If gold rises sharply or hits a record",
                   ((C.AUD, UP), (C.USD, DOWN), (C.JPY, UP)),
                   "Australia is a major gold producer; gold often rises when the "
                   "dollar weakens or havens are in demand."),
              Line("If gold falls sharply", ((C.AUD, DOWN), (C.USD, UP)),
                   "The reverse."))),

    # ---- central banks ---------------------------------------------------
    _bank(C.USD, "Federal Reserve", r"(?-i:\bFed\b|\bFED\b)|\bfomc\b|federal reserve",
          distinct=r"\bwarsh\b|\bpowell\b|\bkashkari\b|\bmusalem\b|\bgoolsbee\b|"
                   r"\bhammack\b|\bbostic\b|\bwaller\b|\bjefferson\b|\bbowman\b|\bmiran\b",
          common=r"cook|williams|logan|daly|collins|barr|schmid|barkin|paulson"),
    _bank(C.EUR, "European Central Bank", r"\becb\b|european central bank",
          distinct=r"\blagarde\b|\belderson\b|\bschnabel\b|\bnagel\b|\bvilleroy\b",
          common=r"lane"),
    _bank(C.GBP, "Bank of England", r"\bboe\b|bank of england|\bmpc\b",
          distinct=r"\bbreeden\b|\blombardelli\b",
          common=r"bailey|greene|mann|pill|dhingra|taylor"),
    _bank(C.JPY, "Bank of Japan", r"\bboj\b|bank of japan",
          distinct=r"\bueda\b|\bhimino\b|\buchida\b"),
    _bank(C.AUD, "Reserve Bank of Australia", r"\brba\b|reserve bank of australia",
          distinct=r"\bbullock\b|\bhauser\b"),
    _bank(C.CAD, "Bank of Canada", r"\bboc\b|bank of canada",
          distinct=r"\bmacklem\b"),
    _bank(C.NZD, "Reserve Bank of New Zealand", r"\brbnz\b|reserve bank of new zealand",
          distinct=r"\bbreman\b"),
    Theme("intervention", "Japan intervention", "bank", bank=C.JPY,
          trigger=_rx(r"\binterven\w*|\brate checks?\b|\bmimura\b"),
          needs=_rx(r"\bjapan|\byen\b|\bmof\b|ministry of finance|\btokyo\b|\bmimura\b"),
          lines=(
              Line("If Japan steps into the market or does a rate check", ((C.JPY, UP),),
                   "Direct yen buying can move USD/JPY several yen within hours."),
              Line("If officials only issue verbal warnings (often fades)", ((C.JPY, UP),),
                   "Words without action lose effect when repeated."))),
    Theme("fed_independence", "Fed independence", "bank", bank=C.USD,
          trigger=_rx(r"\bfed(eral reserve)?'?s? independence|independence of the fed|"
                      r"\bcook case\b|"
                      r"\b(fire|fires|fired|firing|remove|removal|oust\w*)\b.{0,40}"
                      r"\b(fed|powell|warsh|cook)\b"),
          lines=(
              Line("If political pressure on the Fed rises", ((C.USD, DOWN),),
                   "Investors fear rates will be set for politics, not inflation."),
              Line("If the Fed's independence is upheld", ((C.USD, UP),),
                   "The fear is removed."))),

    # ---- country ---------------------------------------------------------
    Theme("politics", "Politics and elections", "country",
          trigger=_rx(r"\belection|snap poll|government collapse|\bcollapses?\b.{0,20}"
                      r"government|\bcoalition\b|no-confidence|no confidence|"
                      r"\b(prime minister|president|chancellor|premier|leader)\b.{0,30}"
                      r"\bresign|\bresign\w*\b.{0,30}\b(prime minister|president|"
                      r"chancellor|premier|leader)\b|\bshutdown\b"),
          lines=(
              Line("If a government falls, a snap election is called or a shutdown starts",
                   ((THAT, DOWN),), "Uncertainty about policy."),
              Line("If the result is clear or the crisis ends", ((THAT, UP),),
                   "Uncertainty lifts."))),
    Theme("debt", "Debt and fiscal stress", "country",
          trigger=_rx(r"\bbudget\b|\bdeficit\b|\bfiscal\b|"
                      r"\b(government|public|national|sovereign|federal) (debt|borrowing)\b|"
                      r"debt ceiling|\b(gilts?|bonds?|jgbs?|treasur(y|ies))\b.{0,15}"
                      r"\b(sell-?off|rout|slump)|credit rating|\bdowngrade"),
          lines=(
              Line("If bonds sell off on worries about government debt", ((THAT, DOWN),),
                   "Investors leave the country's assets; here rising yields weaken "
                   "the currency, so this can disagree with the Rates score."),
              Line("If the country's credit rating is cut", ((THAT, DOWN),),
                   "The same worry, made official."),
              Line("If a budget that cuts borrowing is welcomed", ((THAT, UP),),
                   "The worry eases."))),
    Theme("inflation", "Inflation scare", "country",
          trigger=_rx(r"\binflation\b|\bcpi\b|price pressures?|\bwages? (surge|jump|soar)"),
          lines=(
              Line("If inflation is rising or sticky", ((THAT, UP),),
                   "Markets expect rates to stay high or rise."),
              Line("If inflation is cooling faster than expected", ((THAT, DOWN),),
                   "Markets expect rate cuts sooner."))),
    Theme("housing", "Housing market", "country",
          trigger=_rx(r"house prices?|home prices?|housing market|home sales|"
                      r"\bmortgages?\b|property market"),
          lines=(
              Line("If house prices fall sharply or mortgage stress rises", ((THAT, DOWN),),
                   "The central bank becomes more likely to cut; matters most for "
                   "AUD, NZD and CAD, where household debt is high."),
              Line("If housing heats up again", ((THAT, UP),),
                   "The central bank becomes more likely to keep rates high."))),
)

BY_KEY: dict[str, Theme] = {t.key: t for t in THEMES}


def card_lines(theme: Theme, ccy: Currency) -> tuple[tuple[str, str], ...]:
    """The lines this card shows: ("If oil jumps → CAD ▲", why), only those
    that move `ccy`. "That currency" becomes the card's own code."""
    out = []
    for ln in theme.lines:
        for c, d in ln.moves:
            if c is ccy or (c is THAT and theme.scope == "country"):
                out.append((f"{ln.cond} → {ccy.value} {'▲' if d == UP else '▼'}", ln.why))
                break
    return tuple(out)
