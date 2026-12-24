"""Locating the source passage of a note from the PDF text it marks."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROUND1, paper_copy  # noqa: E402
from papertracked import apply, locate  # noqa: E402


class Locate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-locate-"))
        self.paper = paper_copy(self.tmp / "paper")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_quote_with_math_and_a_citation_as_the_pdf_shows_them(self):
        # PDF text uses math italic letters and prints the citation as names and a year.
        place = locate.locate(self.paper, quote="temperature 𝑇(𝑥, 𝑡) of a rod with thermal diffusivity",
                              before="In one dimension the ", after=" α obeys")
        self.assertEqual((place["outcome"], place["file"], place["line_start"]), ("found", "main.tex", 22))

    def test_a_repeated_phrase_is_placed_by_its_context(self):
        # "the" heads many places. The context after it picks the one in the discussion.
        place = locate.locate(self.paper, quote="the temperature", before="when the conductivity does not depend on ",
                              after=". Carslaw and Jaeger")
        self.assertEqual((place["outcome"], place["line_start"]), ("found", 36))

    def test_a_tie_is_returned_as_a_question(self):
        place = locate.locate(self.paper, quote="the", before="", after="")
        self.assertEqual(place["outcome"], "ambiguous")
        self.assertGreater(len(place["candidates"]), 1)

    def test_a_quote_that_is_not_in_the_source(self):
        self.assertEqual(locate.locate(self.paper, quote="a cold sphere")["outcome"], "not_found")

    def test_struck_and_new_text_of_a_pending_change_are_both_searched(self):
        apply.apply(self.paper, ROUND1[:1])
        for quote in ("this process", "heat flow in solids"):
            with self.subTest(quote):
                place = locate.locate(self.paper, quote=quote, before="Fourier gave the law that governs ")
                self.assertEqual(place["outcome"], "found")

    def test_an_input_file_is_searched_in_reading_order(self):
        main = self.paper / "main.tex"
        text = main.read_text(encoding="utf-8").replace("\\section{Discussion}", "\\input{sections/discussion}")
        main.write_text(text, encoding="utf-8")
        (self.paper / "sections").mkdir()
        (self.paper / "sections" / "discussion.tex").write_text("\\section{Discussion}\nA spherical case differs.\n",
                                                               encoding="utf-8")
        place = locate.locate(self.paper, quote="spherical case")
        self.assertEqual((place["outcome"], place["file"]), ("found", "sections/discussion.tex"))

    def test_text_switched_off_is_not_searched(self):
        main = self.paper / "main.tex"
        text = main.read_text(encoding="utf-8").replace("\\section{Discussion}",
                                                        "\\iffalse A hidden remark. \\fi\n\\section{Discussion}")
        main.write_text(text, encoding="utf-8")
        self.assertEqual(locate.locate(self.paper, quote="hidden remark")["outcome"], "not_found")


if __name__ == "__main__":
    unittest.main()
