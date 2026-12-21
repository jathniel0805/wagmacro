"""The pinned jump bar: a slim copy of the strip, pinned to the top."""

from __future__ import annotations

import re
import unittest
from datetime import datetime

from wagmacro.render import html, viewmodel


def _page() -> tuple[str, object]:
    from wagmacro.cli import run
    board, live, banner, _ = run(datetime(2026, 10, 13).date(), sample=True)
    view = viewmodel.build(board, live=live, banner=banner)
    return html.render(view), view


class JumpBar(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.page, cls.view = _page()
        m = re.search(r'<nav class="jump off" id="jump".*?</nav>', cls.page, re.S)
        cls.nav = m.group(0) if m else ""

    def test_starts_hidden(self):
        # Hidden until the script shows it, so without the script the
        # page is exactly as it was.
        self.assertTrue(self.nav)
        self.assertIn(".jump.off{transform:translateY(-100%); visibility:hidden",
                      html.STYLE)

    def test_same_currencies_order_and_bands_as_the_strip(self):
        strip = re.search(r'<div class="strip">(.*?)</div>', self.page, re.S).group(1)
        strip_links = re.findall(r'<a class="chip ([\w-]+)" href="#(\w+)"', strip)
        bar_links = re.findall(r'<a class="([\w-]+)" href="#(\w+)" data-c="(\w+)"', self.nav)
        self.assertEqual(len(bar_links), len(self.view.currencies))
        self.assertEqual([(b, h) for b, h, _ in bar_links], strip_links)
        for _, href, data in bar_links:
            self.assertEqual(href, data)
            self.assertIn(f'<section class="row" id="{href}">', self.page)
        for c in self.view.currencies:
            self.assertIn(f'<span class="s mono">{c.total_display}</span>', self.nav)

    def test_watch_only_cards_are_not_in_the_bar(self):
        # The bar is built from the scored currencies only. (The sample
        # board has no watch cards, so check the wiring, not the output.)
        import inspect
        src = inspect.getsource(html.render)
        self.assertIn("{_jump(view.currencies)}", src)
        self.assertNotIn("_jump(view.watch_cards", src)
        for code in ("chf", "cnh", "sgd"):
            self.assertNotIn(f'href="#{code}"', self.nav)

    def test_cards_land_below_the_bar(self):
        self.assertIn(".row{scroll-margin-top:calc(var(--jumph, 48px) + 12px)}",
                      html.STYLE)
        self.assertIn('setProperty("--jumph"', html._JUMP_JS)

    def test_script_shows_bar_only_past_the_strip(self):
        js = html._JUMP_JS
        self.assertEqual(js.count("<script>"), 1)
        self.assertIn('getBoundingClientRect().bottom<0', js)
        self.assertIn('classList.toggle("off",!on)', js)
        self.assertIn('aria-current', js)
        self.assertIn("requestAnimationFrame", js)
        # The script runs after the cards exist: it is at the end of the page.
        self.assertGreater(self.page.index(js), self.page.rindex('<section class="row'))

    def test_fits_a_phone_and_respects_reduced_motion(self):
        s = html.STYLE
        self.assertIn(".jump-r{grid-auto-columns:minmax(0,1fr)}", s)
        self.assertIn("@media (prefers-reduced-motion: reduce){ .jump{transition:none} }", s)
        self.assertIn("padding-top:env(safe-area-inset-top, 0px)", s)

    def test_every_colour_is_a_token(self):
        block = html.STYLE[html.STYLE.index("/* ---- pinned jump bar"):
                           html.STYLE.index("/* ---- back to top")]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,6}\b", block))


if __name__ == "__main__":
    unittest.main()
