"""Proof that a proposed source span is safe to tag, still exact at decision time and buildable."""
import json
import shutil
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import run_pt, snapshot  # noqa: E402
from isolated import environment  # noqa: E402
from papertracked import UsageError, apply, decide, record, tex, version  # noqa: E402
from test_integrity import Case, TAIL, choice, edit, older_copy, source_pair  # noqa: E402
from test_record import proposed  # noqa: E402

# The original and final text of each pair are independently valid. A tag can still break the intermediate PDF.
TABLE = r"\begin{tabular}{ll}Alpha & Bravo\\Gamma & Delta\end{tabular}"
BREAK = r"Left Alpha\\[12pt]Bravo Right."
# Each formula has an editable interior and adjacent prose, separated only by its active closing tokens.
MATH_ENDS = (
    "\\begin{equation}\nx^2+y=1\n\\end{equation}\nAfter text.",
    "\\begin{equation}\n% \\end{equation}\nx^2+y=1\n\\end{equation}\nAfter text.",
    "\\(\n% \\)\nx^2+y=1\n\\)\nAfter text.",
    "\\begin% opening name next\n{equation}\nx^2+y=1\n\\end{equation}\nAfter text.",
    "\\begin{equation}\nx^2+y=1\n\\end% closing name next\n{equation}\nAfter text.",
    "\\begin{eqnarray}\na &=& 1\\\\end{eqnarray}+x^2 &=& 2\n\\end{eqnarray}\nAfter text.",
)
SAFE = (
    *((body, "After", "Later") for body in MATH_ENDS),
    *((body, "x^2", "z^3") for body in MATH_ENDS),
    (r"Left $x^2+y$ Right.", "x^2", "z^3"),
    (r"Left \(x^2+y\) Right.", "x^2", "z^3"),
    (r"Left \[x^2+y\] Right.", "x^2", "z^3"),
    (r"Left $$x^2+y$$ Right.", "x^2", "z^3"),
    (r"Left \ensuremath{x^2+y} Right.", "x^2", "z^3"),
    (r"Left $x^{2}$ Right.", "2", "3"),
    (r"Left $x_{7}$ Right.", "7", "8"),
    (r"Left $\left. x^2 \right.$ Right.", "x^2", "z^3"),
    (r"Left $\left. x^2 \right.$ Right.", r"\left. x^2 \right.", r"\left[z^3\right]"),
    (r"Left $a$$b$ After.", "After", "Later"),
    ("Left Alpha Right.", "Alpha", "Bravo"),
    (r"Plain [3pt] and 25\% \& text.", r"[3pt] and 25\% \& text", r"[5pt] and 30\% \& words"),
    (r"Left $x^2$ Right.", r"$x^2$", r"$z^3$"),
    (TABLE, "Alpha", "North"),
    ("Left Alpha [0,1) Right.", "Alpha [0,1)", "Bravo [1,2)"),
    (r"Left \(x^2\) Right.", r"\(x^2\)", r"\(z^3\)"),
    (r"Left \$5 and 50\% Right.", r"\$5 and 50\%", r"\$8 and 80\%"),
)
UNSAFE = (
    # Endpoints cross the true closer, even when a lookalike earlier in the formula is inactive.
    *((body, body[body.index("x^2"):], body[body.index("x^2"):].replace("x^2", "z^3")) for body in MATH_ENDS),
    (r"Left $x^2+y$ Right.", r"x^2+y$ Right", r"z^3+y$ Right"),
    (r"Left $x^2+y$ Right.", "$x^2", "$z^3"),
    (r"Left \(x^2+y\) Right.", r"\(x^2", r"\(z^3"),
    (TABLE, "Alpha & Bravo", "North & South"),
    (r"Left \[x^2\] Right.", r"\[x^2\]", r"\[z^3\]"),
    (r"Left $$x^2$$ Right.", r"$$x^2$$", r"$$z^3$$"),
    (BREAK, r"Alpha\\[12pt]Bravo", r"North\\[12pt]South"),
    (BREAK, "[12pt]", "[2pt]"),
    (BREAK, "12pt", "2pt"),
    (r"Left Alpha\\ [12pt]Bravo Right.", r"Alpha\\ [12pt]Bravo", r"North\\ [12pt]South"),
    (r"Left Alpha\\Bravo Right.", "Alpha\\\\", "North\\\\"),
)


class Passages(Case):
    def test_blank_line_inside_minipage_keeps_the_enclosing_display_protected(self):
        body = (r"\[\begin{minipage}{3cm}First." + "\n\n" +
                r"Second.\end{minipage}+\frac{A}{B}\]" + "\n\nLater prose.")
        p = self.fixture("display", body)
        main = p / "main.tex"
        original = main.read_bytes()
        message = self.refuse(p, apply.apply, [edit("{A}", "{C}")])
        self.assertIn(r"cuts \frac from its math argument", message)
        apply.apply(p, [edit("Later", "Following")])
        self.assertEqual(main.read_bytes(), original.replace(b"Later", br"\chg{C1}{Later}{Following}"))
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
        decide.decide(p, [choice()], "Author")
        self.assertEqual(main.read_bytes(), original.replace(b"Later", b"Following"))

    def test_literal_dollars_in_alltt_and_a_stringified_begin_leave_prose_editable(self):
        block = r"\begin{alltt}$\end{alltt}"
        for n, (body, old) in enumerate((
                (block + " Between " + block + " After.", "Between"),
                (block + " Between " + block + " After.", "After"),
                (r"$\string\begin\{Key\}$ After.", "After"))):
            with self.subTest(body=body, old=old):
                p, original = self.header_paper(n, r"\usepackage{alltt}", body)
                # A complete inline formula is a prose replacement, not nested math.
                apply.apply(p, [edit(old, "Here $x$")])
                tag = (r"\chg{C1}{" + old + "}{Here $x$}").encode()
                self.assertEqual((p / "main.tex").read_bytes(), original.replace(old.encode(), tag))
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice()], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original.replace(old.encode(), b"Here $x$"))

    def fixture(self, name, body):
        p = self.paper(name)
        path = p / "main.tex"
        raw = path.read_bytes().replace(("Alpha" + TAIL).encode(), body.encode())
        path.write_bytes(raw)
        return p

    def header_paper(self, n, preamble, body):
        p = self.paper(str(n))
        original = ("\\documentclass{article}\n\\usepackage{amsmath}\n\\usepackage{tracked}\n"
                    + preamble + "\n\\begin{document}\n" + body + "\n\\end{document}\n").encode()
        (p / "main.tex").write_bytes(original)
        return p, original

    def test_partial_headers_in_preamble_aliases_leave_prose_and_math_editable(self):
        for n, alias in enumerate((
                r"\def\ba{\begin{array}}",
                r"\newcommand{\bt}{\begin{tabular}}",
                r"\newcommand{\bt}{\begin{tabular*}}",
                r"\newcommand{\bt}{\begin{tabular*}{\linewidth}}",
                r"\newenvironment{tab}{\begin{tabular}}{\end{tabular}}",
                r"\def\startpairs{\begin{alignat}}",
                "\\def\\startrow{\\begin{array}[t]% columns supplied later\n}")):
            with self.subTest(alias=alias):
                p, original = self.header_paper(n, alias, "Later prose and $x^2+y$.")
                apply.apply(p, [edit("Later", "First"), edit("x^2", "z^3")])
                expected = original.replace(b"Later", br"\chg{C1}{Later}{First}")
                self.assertEqual((p / "main.tex").read_bytes(), expected.replace(b"x^2", br"\chg{C2}{x^2}{z^3}"))
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                decide.decide(p, [choice("C1", "rejected"), choice("C2", "rejected")], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original)
                message = self.refuse(p, apply.apply, [edit("Later", "First"), edit("x^2+y$", "z$")])
                self.assertIn("Edit 2", message)

    def test_partial_headers_in_selected_text_and_replacements_are_unsafe(self):
        for n, header in enumerate((r"\begin{array}", r"\begin{alignat}", r"\begin{tabular}",
                                    r"\begin{tabular*}", r"\begin{tabular*}{\linewidth}")):
            with self.subTest(header=header):
                alias = r"\def\starter{" + header + "}"
                p, _ = self.header_paper(f"alias-{n}", alias, "Intro and $x+y$.")
                self.refuse(p, apply.apply, [edit(header, "plain")])
                p, original = self.header_paper(n, "", "Intro and $x+y$.")
                for bad in (header, "{" + header + "}"):
                    message = self.refuse(p, apply.apply, [edit("Intro", "First"), edit("x+y", bad)])
                    self.assertIn("Edit 2", message)
                self.assertEqual(record.read_events(p), [])
                apply.apply(p, [edit("x+y", "z")])
                self.refuse(p, apply.apply, [edit(None, header, replaces="C1")])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice("C1", "rejected")], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original)

    def test_complete_headers_protect_their_specifications_but_allow_cell_edits(self):
        for n, (body, spec, replacement) in enumerate((
                (r"\begin{tabular}[t]{ll}Value&Next\end{tabular}", "ll", "lr"),
                (r"\begin{tabular*}{\linewidth}[b]{lr}Value&Next\end{tabular*}", r"\linewidth", r"\textwidth"),
                ("\\begin{tabular*}{\\linewidth}[t]% columns\n{lr}Value&Next\\end{tabular*}", "lr", "rr"),
                (r"$\begin{array}[b]{cc}Value&y\end{array}$", "cc", "cl"),
                (r"\begin{alignat*}{2}Value&=x&y&=z\end{alignat*}", "{2}", "{3}"))):
            with self.subTest(body=body):
                p, original = self.header_paper(n, "", "Intro " + body)
                left, right = body.split(spec)
                edits = [edit("Intro", "First"), edit(spec, replacement, before=left, after=right)]
                message = self.refuse(p, apply.apply, edits)
                self.assertIn("Edit 2", message)
                self.assertIn("smaller", message)
                self.assertEqual(record.read_events(p), [])
                apply.apply(p, [edit("Value", "Result")])
                expected = original.replace(b"Value", br"\chg{C1}{Value}{Result}")
                self.assertEqual((p / "main.tex").read_bytes(), expected)
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice("C1", "rejected")], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original)

    def test_row_break_options_cannot_take_a_closing_bracket_from_beyond_a_boundary(self):
        # A late ] must not make the intervening text part of the break.
        for n, body in enumerate((
                r"Left\\ [Value,1) \\ other ]",
                r"\begin{tabular}{ll}A&B\\ [Value,1) & other ]\end{tabular}",
                r"Left\\ [Value,1) $a+b$ other ]",
                r"\caption{Left\\ [Value,1)} other ]",
                r"\begin{center}Left\\ [Value,1) \end{center} other ]",
                "Left\\\\ [Value,1)\n\nother ]",
                "Left\\\\ [Value,1)\r\n  \t\r\nother ]",
                r"Left\\ [Value,1) % not ]" + "\r\n" + r"\\ other ]")):
            with self.subTest(body=body):
                p = self.fixture(str(n), body + " Later.")
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit("Value", "Result"), edit("Later", "After")])
                expected = original.replace(b"Value", br"\chg{C1}{Value}{Result}")
                self.assertEqual(path.read_bytes(), expected.replace(b"Later", br"\chg{C2}{Later}{After}"))
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                decide.decide(p, [choice("C1", "rejected"), choice("C2", "rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_row_break_intervals_leave_the_caption_and_later_passages_editable(self):
        for n, body in enumerate((
                r"\caption{A word \\ [0,1) more}",
                r"\fbox{$\begin{aligned} a &= b \\ [0,1) &= c \end{aligned}$}",
                r"\begin{align} a &= b \\ [0,1) &= c \end{align}")):
            with self.subTest(body=body):
                p = self.fixture(str(n), body + "\nLater prose.")
                path = p / "main.tex"
                original = path.read_bytes()
                old = "word" if "word" in body else "Later"
                apply.apply(p, [edit(old, "First")])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice()], "Author")
                self.assertEqual(path.read_bytes(), original.replace(old.encode(), b"First"))

    def test_row_break_spacing_ends_only_at_an_active_unbraced_bracket(self):
        # Lexical controls include nested and escaped lookalikes, independent
        # of whether a particular macro expansion would yield a dimension.
        for n, spacing in enumerate((
                r"\\[12pt]", r"\\* [12pt]", r"\\[{\dimexpr 12pt\relax}]",
                r"\\[{{]}}12pt]", r"\\[{\\ & $ \end{itemize}}12pt]",
                r"\\[\] \& \$ \} \% \endline 12pt]",
                "\\\\% break\r\n[1% ] & $ } \\end \\\\\r\n12pt]",
                "\\\\[1% comment\n% second line\n12pt]")):
            with self.subTest(spacing=spacing):
                p = self.fixture(str(n), "Intro " + spacing + "Later.")
                message = self.refuse(p, apply.apply, [edit("Intro", "First"), edit("12pt", "3pt")])
                self.assertIn("Edit 2", message)
                self.assertRegex(message, "break|spacing")
                self.refuse(p, apply.apply, [edit("", "3", before="1", after="2pt")])
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit("Later", "After")])
                self.assertEqual(path.read_bytes(), original.replace(b"Later", br"\chg{C1}{Later}{After}"))
                decide.decide(p, [choice(decision="rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_row_break_intervals_after_partial_alias_definitions_preserve_the_header_slot(self):
        for n, header in enumerate((r"\begin{array}[t]", r"\begin{alignat}", r"\begin{tabular*}{\linewidth}")):
            with self.subTest(header=header):
                alias = r"\def\starter{" + header + "}"
                p, original = self.header_paper(n, alias, r"\caption{A word \\ [0,1) more} Later.")
                self.refuse(p, apply.apply, [edit("", "{2}", before=header, after="}")])
                apply.apply(p, [edit("word", "phrase"), edit("Later", "After")])
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                decide.decide(p, [choice("C1", "rejected"), choice("C2", "rejected")], "Author")
                self.assertEqual((p / "main.tex").read_bytes(), original)

    def test_infix_fractions_need_one_enclosing_group_on_both_sides_of_a_change(self):
        for n, operator in enumerate((
                r"\over", r"\atop", r"\above 1pt", r"\choose", r"\brack", r"\brace",
                r"\overwithdelims()", r"\atopwithdelims[]", r"\abovewithdelims.. 1pt")):
            bare = "x " + operator + " y"
            for side, old, new in (("old", bare, "z"), ("new", "x", bare)):
                with self.subTest(operator=operator, side=side):
                    p = self.fixture(f"{side}-{n}", "Intro ${1+" + old + "}$")
                    message = self.refuse(p, apply.apply, [edit("Intro", "First"), edit(old, new)])
                    self.assertIn("Edit 2", message)
                    self.assertRegex(message, r"(?i)group|braces")
            with self.subTest(operator=operator, side="grouped"):
                old, new = "{" + bare + "}", "{{a} " + operator + " {b}}"
                p = self.fixture(str(n), "Intro ${1+" + old + "}$")
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit(old, new)])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice()], "Author")
                self.assertEqual(path.read_bytes(), original.replace(old.encode(), new.encode()))

    def test_infix_fractions_cannot_use_two_unrelated_braces_or_a_superseded_tag_as_the_group(self):
        for n, bare in enumerate((r"{x} \over {y}", r"{{x}} \atop {{y}}", r"{x}+{y} \choose {z}")):
            for side, old, new in (("old", bare, "z"), ("new", "x", bare)):
                with self.subTest(bare=bare, side=side):
                    p = self.fixture(f"{side}-{n}", "${1+" + old + "}$")
                    self.refuse(p, apply.apply, [edit(old, new)])
        p = self.fixture("supersede", "${1+x}$")
        original = (p / "main.tex").read_bytes()
        apply.apply(p, [edit("x", "z")])
        self.refuse(p, apply.apply, [edit(None, r"x \over y", replaces="C1")])
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
        apply.apply(p, [edit(None, r"{x \over y}", replaces="C1")])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        decide.decide(p, [choice("C2", "rejected")], "Author")
        self.assertEqual((p / "main.tex").read_bytes(), original)

    def test_infix_fraction_in_a_legacy_old_argument_cannot_be_carried_into_a_new_tag(self):
        old = r"x \over y"
        tag = r"\chg{C1}{x \over y}{z}"
        p = self.fixture("legacy-fraction", "${1+" + tag + "}$")
        record.write_op(p, "apply", "Author", [proposed(1, before=old, after=tag)])
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
        self.refuse(p, apply.apply, [edit(None, "w", replaces="C1")])
        decide.decide(p, [choice(decision="rejected")], "Author")
        self.assertIn("${1+" + old + "}$", (p / "main.tex").read_text(encoding="utf-8"))

    def test_infix_fractions_travel_with_their_formula_group_or_delimiter_pair(self):
        for n, (body, old, new) in enumerate((
                (r"Ratio $a \over b$ here.", r"$a \over b$", r"$\frac{a}{b}$"),
                (r"Ratio \(a \over b\) here.", r"\(a \over b\)", r"\(c \over d\)"),
                (r"The rate ${1 \over 2}$ is large.", r"rate ${1 \over 2}$ is", r"value ${1 \over 2}$ was"),
                (r"$1+{a \over b}$", r"{a \over b}", r"\frac{a}{b}"),
                (r"$1+x$", "x", r"2{x \over y}"),
                (r"$1+\left(a \over b\right)$", r"\left(a \over b\right)", r"\left[c \over d\right]"),
                (r"$e^{-E \over kT}$", r"^{-E \over kT}", r"^{-E/kT}"),
                (r"$x^2$", "x^2", r"x^{a \over b}"),
                (r"$1+x$", "x", r"\begin{matrix} a \over b & c \end{matrix}"),
                (r"$1+x$", "x", r"\mbox{$a \over b$}"),
                (r"$a \over b$", "a", "c"))):
            for decision, kept in (("accepted", new), ("rejected", old)):
                with self.subTest(body=body, new=new, decision=decision):
                    p = self.fixture(f"{n}-{decision}", body)
                    path = p / "main.tex"
                    original = path.read_bytes()
                    left, right = body.split(old)
                    apply.apply(p, [edit(old, new, before=left, after=right)])
                    self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                    tag, = tex.find_tags(path.read_text(encoding="utf-8"))
                    self.assertEqual((tag.old, tag.new), (old, new))
                    decide.decide(p, [choice("C1", decision)], "Author")
                    expected = original.replace(body.encode(), (left + kept + right).encode())
                    self.assertEqual(path.read_bytes(), expected)
                    self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_infix_fraction_without_its_surrounding_tokens_stays_out_of_a_new_proposal(self):
        # Even a complete numerator and denominator do not include their surrounding group.
        for n, body in enumerate((r"$a \over b$", r"\[ a \over b \]", r"$e^{a \over b}$",
                                  r"$\left(a \over b\right)$", r"\begin{align} a \over b &= c \end{align}")):
            with self.subTest(body=body):
                p = self.fixture(str(n), "Intro " + body)
                message = self.refuse(p, apply.apply, [edit("Intro", "First"), edit(r"a \over b", r"\frac{a}{b}")])
                self.assertIn("Edit 2", message)
                self.assertIn(r"\over", message)
                self.assertRegex(message, r"(?i)group|braces|formula")
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_infix_fraction_on_a_legacy_accept_is_checked_only_in_the_new_text(self):
        bare = r"x \over y"
        for side, old, new in (("old", bare, "z"), ("new", "x", bare),
                               ("grouped", r"{x \over y}", r"{a \over b}")):
            for decision in ("accepted", "rejected"):
                with self.subTest(side=side, decision=decision):
                    tag = r"\chg{C1}{" + old + "}{" + new + "}"
                    p = self.fixture(f"{side}-{decision}", "${1+" + tag + "}$")
                    path = p / "main.tex"
                    marked = path.read_bytes()
                    proposal = proposed(1, before=old, after=tag, line=4, before_plain=tex.plain(old),
                                        after_plain=tex.plain(new), context_before="article tracked document $1+",
                                        context_after="$ document")
                    record.write_op(p, "apply", "agent", [proposal])
                    before = snapshot(p)
                    found = decide.check(p)
                    self.assertEqual(snapshot(p), before)
                    self.assertEqual(found["pending"], ["C1"])
                    if side == "new":
                        warning = " ".join(found["problems"])
                        self.assertIn("C1", warning)
                        self.assertIn(r"\over", warning)
                        if decision == "accepted":
                            message = self.refuse(p, decide.decide, [choice()], "Author")
                            self.assertIn("C1", message)
                            self.assertIn(r"\over", message)
                            self.assertEqual(decide.check(p), found)
                            decision = "rejected"
                    else:
                        self.assertEqual(found["problems"], [])
                    decide.decide(p, [choice("C1", decision)], "Author")
                    kept = new if decision == "accepted" else old
                    self.assertEqual(path.read_bytes(), marked.replace(tag.encode(), kept.encode()))
                    self.assertEqual(decide.check(p), {"pending": [], "problems": []})
                    decisions = [row["decision"] for row in record.read_events(p) if row["event"] == "decided"]
                    self.assertEqual(decisions, [decision])

    def test_infix_fraction_desk_accept_keeps_the_author_words_and_needs_a_fresh_choice(self):
        from papertracked import page
        from test_desk import event

        tag = r"\chg{C1}{x}{x \over y}"
        p = self.fixture("desk", "${1+" + tag + "}$")
        path = p / "main.tex"
        marked = path.read_bytes()
        record.write_op(p, "apply", "agent", [proposed(1, before="x", after=tag)])
        actions = {}

        def receive(number, change, decision, note):
            item = event(number, "decision", change, decision=decision, note=note)
            actions[item["id"]] = item["data"]
            self.assertEqual(page.drain(p, actions, "Author")["written"], 1)
            return page.pending(p, actions)["decisions"]

        words = "Keep the fraction beside the constant."
        offered = receive(1, "C1", "accepted", words)
        message = self.refuse(p, decide.decide, offered, "Author")
        self.assertIn("C1", message)
        self.assertRegex(message, r"(?i)braces|group")
        self.assertNotRegex(message, r"(?i)withdraw|clear the accept|clear it first")
        self.assertRegex(message, r"(?i)supersede|replac")
        safe = r"{x \over y}"
        apply.apply(p, [edit(None, safe, replaces="C1")])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        grouped = r"\chg{C2}{x}{" + safe + "}"
        self.assertEqual(path.read_bytes(), marked.replace(tag.encode(), grouped.encode()))
        self.assertEqual(page.pending(p, actions), {"notes": [], "decisions": [], "late_actions": []})
        self.refuse(p, decide.decide, offered, "Author")
        old, = [e for e in record.read_events(p) if e["event"] == "decided"]
        self.assertEqual((old["change"], old["decision"], old["replaced_by"]), ("C1", "superseded", "C2"))
        self.assertEqual((old["note"], old["seen_actions"]), (words, offered[0]["seen_actions"]))
        self.assertEqual(receive(2, "C1", "rejected", "Late reply on the first version."), [])
        late, = page.pending(p, actions)["late_actions"]
        self.assertEqual((late["target"], late["event"]), ("C1", list(actions)[1]))
        fresh = receive(3, "C2", "accepted", "The grouping is right.")
        self.assertEqual(fresh[0]["seen_actions"], [list(actions)[2]])
        decide.decide(p, fresh, "Author")
        self.assertEqual(path.read_bytes(), marked.replace(tag.encode(), safe.encode()))
        self.assertEqual(decide.check(p), {"pending": [], "problems": []})
        history = record.read_events(p)
        self.assertEqual(record.author_events(history), actions)
        self.assertEqual([e["note"] for e in history if e["event"] == "decided"], [words, "The grouping is right."])

    def test_infix_fraction_replacement_cannot_overrule_a_reject_or_an_executable_accept(self):
        from papertracked import page
        from test_desk import event

        for n, (new, answer) in enumerate(((r"x \over y", "rejected"), (r"{x \over y}", "accepted"))):
            with self.subTest(new=new, answer=answer):
                tag = r"\chg{C1}{x}{" + new + "}"
                p = self.fixture(str(n), "${1+" + tag + "}$")
                record.write_op(p, "apply", "agent", [proposed(1, before="x", after=tag)])
                item = event(1, "decision", "C1", decision=answer, note="Please apply this decision.")
                events = {item["id"]: item["data"]}
                page.drain(p, events, "Author")
                message = self.refuse(p, apply.apply, [edit(None, r"\frac{x}{y}", replaces="C1")])
                self.assertRegex(message, r"(?i)apply.*decision|decide.*first")
                decide.decide(p, page.pending(p, events)["decisions"], "Author")
                self.assertEqual(decide.check(p), {"pending": [], "problems": []})
                self.assertEqual(record.export(p)[0]["state"], answer)

    def test_infix_fraction_names_must_be_active_whole_control_words(self):
        for n, (old, new) in enumerate((
                (r"\overline{x}", r"\overbrace{y}"),
                (r"\bracevert", r"\bracketing"),
                ("x% \\over y\n+z", "y% \\atop z\n+x"),
                (r"\frac{x}{y}", r"\binom{a}{b}"),
                ("over", "choose"))):
            with self.subTest(old=old):
                p = self.fixture(str(n), "$" + old + "$")
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit(old, new)])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice(decision="rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_a_blank_line_ends_stray_math_but_not_the_protection_inside_a_paragraph(self):
        for i, earlier in enumerate((r"\lstinline|$HOME|", r"\mintinline{bash}|$HOME|",
                                     "\\begin{alltt}\n$ echo\n\\end{alltt}",
                                     "\\begin{comment}\n$5\n\\end{comment}", r"\iffalse $5 \fi",
                                     r"\begin{comment}\begin{equation}\end{comment}")):
            for gap in ("\n\n", "\r\n \t\r\n"):
                with self.subTest(earlier=earlier, gap=gap):
                    p = self.fixture(str(i) + "-" + str(len(gap)), r"\input{extra}")
                    path = p / "extra.tex"
                    source = (earlier + gap + "The red shock moves.").encode()
                    path.write_bytes(source)
                    apply.apply(p, [edit("red", "blue", file="extra.tex")])
                    self.assertEqual(path.read_bytes(), source.replace(b"red", rb"\chg{C1}{red}{blue}"))
                    decide.decide(p, [choice(decision="rejected")], "Author")
                    self.assertEqual(path.read_bytes(), source)
        p = self.fixture("same", r"\input{extra}")
        for gap in ("\n", "\n% comment only\n"):
            (p / "extra.tex").write_bytes(("$x" + gap + "The red shock moves.").encode())
            self.refuse(p, apply.apply, [edit("red", "blue", file="extra.tex")])

    def test_brace_groups_end_local_math_before_a_later_prose_edit(self):
        for n, earlier in enumerate((
                r"\newcommand{\be}{\begin{equation}}",
                r"\newenvironment{eq}{\begin{equation}}{\end{equation}}",
                r"\def\m{$}",
                r"\begin{tabularx}{\textwidth}{>{$}c<{$}}x\end{tabularx}",
                r"{{\(\alpha} nested}")):
            with self.subTest(earlier=earlier):
                p = self.fixture(str(n), earlier + "\nLater prose and $a+b$.")
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit("Later prose", r"Revised $x$"), edit("$a+b$", "$a-b$")])
                expected = original.replace(b"Later prose", br"\chg{C1}{Later prose}{Revised $x$}")
                self.assertEqual(path.read_bytes(), expected.replace(b"$a+b$", br"\chg{C2}{$a+b$}{$a-b$}"))
                self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
                decide.decide(p, [choice("C1", "rejected"), choice("C2", "rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_brace_groups_do_not_hide_an_earlier_unpaired_opener_or_its_line(self):
        for n, opener in enumerate((r"\iffalse $ \fi", "$x", r"\(x", r"\[x", r"\begin{equation}",
                                    "\\begin% name on next line\n{equation}")):
            for sep in ("\n", "\r\n"):
                with self.subTest(opener=opener, newline=sep):
                    p = self.fixture(f"{n}-{len(sep)}", "Intro\n" + r"\input{section}")
                    # The escaped and commented dollars precede the real opener on line 3.
                    source = "Price \\$5.\n% $ ignored\n" + opener + "\n{group}\nUnrelated\nLater prose."
                    (p / "section.tex").write_bytes(source.replace("\n", sep).encode())
                    edits = [edit("Intro", "First"), edit("Later prose", "Revised", file="section.tex")]
                    message = self.refuse(p, apply.apply, edits)
                    self.assertIn("section.tex", message)
                    self.assertRegex(message, r"\bline 3\b")
                    self.assertRegex(message, rf"\bline {len(source.splitlines())}\b")
                    self.assertEqual(record.read_events(p), [])

    def test_brace_groups_restore_math_text_delimiters_and_cell_ownership(self):
        pair = r"\left[x+y\right]"
        inner = r"\begin{aligned}r&=s\\t&=u\end{aligned}"
        body = (r"\begin{align}a&=\left(\text{\def\m{$} word}+q\right)+" + pair + "+" + inner
                + r"\\b&=v\end{align}")
        p = self.fixture("outer", body)
        path = p / "main.tex"
        original = path.read_bytes()
        for old, new in (("q", "$z$"), (r"q\right)", "z"), (r"x+y\right]", "z"),
                         ("r&=s", "z"), (r"s\\t", "z"), ("b&=v", "z")):
            with self.subTest(refused=old):
                self.refuse(p, apply.apply, [edit(old, new)])
        self.assertEqual(record.read_events(p), [])
        for n, (left, old, right, new) in enumerate((
                (" ", "word", "}", "$w$"), ("+", "q", r"\right)", "z"),
                ("+", pair, "+", r"\left.z\right|"), ("+", inner, r"\\b", "z"),
                ("r&=", "s", r"\\t", "z"), ("x", "", "+y", "+z")), 1):
            with self.subTest(allowed=old):
                change = f"C{n}"
                apply.apply(p, [edit(old, new, before=left, after=right)])
                tag = r"\chg{" + change + "}{" + old + "}{" + new + "}"
                self.assertEqual(path.read_bytes(), original.replace((left + old + right).encode(),
                                                                     (left + tag + right).encode()))
                self.assertEqual(decide.check(p), {"pending": [change], "problems": []})
                decide.decide(p, [choice(change, "rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_brace_groups_cannot_discard_unpaired_math_owned_by_a_change(self):
        for n, bad in enumerate((r"{unclosed $}", r"{{\(broken}}", r"{\begin{equation}}")):
            with self.subTest(bad=bad):
                p = self.fixture(f"old-{n}", "Intro " + bad + " End.")
                self.refuse(p, apply.apply, [edit("Intro", "First"), edit(bad, "Fixed")])
                p = self.fixture(f"new-{n}", "Intro passage.")
                self.refuse(p, apply.apply, [edit("passage", bad)])
                apply.apply(p, [edit("passage", "change")])
                self.refuse(p, apply.apply, [edit(None, bad, replaces="C1")])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                tag = r"\chg{C1}{" + bad + "}{change}"
                p = self.fixture(f"retained-{n}", "Intro " + tag + " End.")
                record.write_op(p, "apply", "Author", [proposed(1, before=bad, after=tag)])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                self.refuse(p, apply.apply, [edit(None, "Fixed", replaces="C1")])

    def test_insertions_inside_math_stay_inside_the_same_formula(self):
        for n, (left, right) in enumerate((
                (r"Left $x", r"+y$ Right."), (r"Left \(x", r"+y\) Right."),
                (r"Left \[x", r"+y\] Right."), (r"\begin{equation}x", r"+y\end{equation}"),
                (r"Left \ensuremath{x", "+y} Right."))):
            with self.subTest(left=left):
                p = self.fixture(str(n), left + right)
                main = p / "main.tex"
                original = main.read_bytes()
                apply.apply(p, [edit("", "Z", before=left, after=right)])
                self.assertEqual(main.read_bytes(), original.replace((left + right).encode(),
                                 (left + r"\chg{C1}{}{Z}" + right).encode()))
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice(decision="rejected")], "Author")
                self.assertEqual(main.read_bytes(), original)

    def test_protected_math_cells_and_breaks_also_reject_zero_length_insertions(self):
        for n, (left, right) in enumerate((
                (r"Left $x^", "2+y$ Right."), (r"Left \(x_", r"u+y\) Right."),
                (r"Left \[x^", r"{2}\] Right."), (r"\begin{equation}x_", r"{u}\end{equation}"),
                (r"Left \ensuremath{\left", r"(x+y\right)} Right."),
                (r"Left Alpha\\", "[12pt]Bravo"),
                (r"Left Alpha\\*", " [12pt]Bravo"), ("Left Alpha\\\\% break\n", "[12pt]Bravo"),
                (r"Left Alpha\\[1", "2pt]Bravo"), (r"Left \verb|x", "y| Right."))):
            with self.subTest(left=left):
                p = self.fixture(str(n), left + right)
                self.refuse(p, apply.apply, [edit("", "Z", before=left, after=right)])
                self.assertEqual(record.read_events(p), [])

    def test_a_script_operator_requires_its_argument_before_a_tag_can_start(self):
        for n, (op, old, new) in enumerate((("^", "2", "3"), ("_", "u", "v"))):
            for i, gap in enumerate(("", " ", "% comment\n")):
                with self.subTest(operator=op, gap=gap):
                    prefix = "Left $x" + op + gap
                    right = "$ Right."
                    p = self.fixture(f"bare-{n}-{i}", prefix + old + right)
                    self.refuse(p, apply.apply, [edit("Left", "First"),
                                                 edit(old, new, before=prefix, after=right)])
                    self.assertEqual(record.read_events(p), [])
                    p = self.fixture(f"group-{n}-{i}", prefix + "{" + old + "}" + right)
                    path = p / "main.tex"
                    original = path.read_bytes()
                    apply.apply(p, [edit(old, new, before=prefix + "{", after="}" + right)])
                    self.assertIn((prefix + r"{\chg{C1}{" + old + "}{" + new + "}}" + right).encode(),
                                  path.read_bytes())
                    self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                    decide.decide(p, [choice()], "Author")
                    self.assertEqual(path.read_bytes(), original.replace((prefix + "{" + old + "}").encode(),
                                     (prefix + "{" + new + "}").encode()))

    def test_equal_delimiter_counts_do_not_identify_the_same_pair_or_cell(self):
        for n, (body, span) in enumerate((
                (r"$\left(a+b\right)+\left[c+d\right]$", r"b\right)+\left[c"),
                (r"$\left.a\right|+\left.b\right.$", r"a\right|+\left.b"),
                (r"$\left.a+b\right.$", r"\left.a"),
                (r"$\left.a+b\right.$", r"b\right."),
                (r"$\left.a+b\right.$", r"\left"),
                (r"$\left.a+b\right.$", r"\right"),
                (r"$\left(a+\left[b\right]\right)$", r"\left(a+\left[b\right]"),
                (r"\begin{align}a&=b\\[4pt]c&=d\end{align}", r"b\\[4pt]c"),
                (r"\begin{align}a&=b\\[4pt]c&=d\end{align}", "4pt"),
                (r"\begin{align}a&=b\\[4pt]c&=d\end{align}", "a&=b"),
                (r"\[\begin{aligned}x&=a\\y&=b\end{aligned}\]", r"a\\y"),
                (r"\[\begin{aligned}x&=a\\y&=b\end{aligned}\]", r"\begin{aligned}x"),
                (r"\[\begin{aligned}x&=a\\y&=b\end{aligned}\]", r"b\end{aligned}"),
                (r"\[\begin{aligned}x&=a\end{aligned}+\begin{aligned}y&=b\end{aligned}\]",
                 r"a\end{aligned}+\begin{aligned}y"),
                (r"Outside $a+b$ between $c+d$ end.", r"b$ between $c"),
                (r"Outside \(a+b\) between \(c+d\) end.", r"b\) between \(c"))):
            with self.subTest(span=span, body=body):
                p = self.fixture(str(n), "Intro " + body)
                text = (p / "main.tex").read_text(encoding="utf-8")
                self.assertEqual(text.count(span), 1)
                self.refuse(p, apply.apply, [edit("Intro", "First"), edit(span, "z")])
                self.assertEqual(record.read_events(p), [])

    def test_the_proposal_and_a_supersession_must_fit_the_original_math_cell(self):
        formula = r"\begin{align}a&=\left[x^2+y\right]\\b&=z\end{align}"
        bad = (r"x\right]+\left[y", r"\left.x", r"y\right.", "x&=y", r"x\\y", r"\[x\]",
               r"$x$", r"\begin{aligned}a&=b", r"a\end{aligned}", r"z\label{here}", r"y\tag{1}",
               r"\frac", r"\frac{1}")
        p = self.fixture("proposal", "Intro " + formula)
        original = (p / "main.tex").read_bytes()
        for new in bad:
            with self.subTest(stage="initial", new=new):
                self.refuse(p, apply.apply, [edit("Intro", "First"), edit("x^2", new)])
        self.assertEqual(record.read_events(p), [])
        apply.apply(p, [edit("x^2", "z^3")])
        for new in bad:
            with self.subTest(stage="supersede", new=new):
                self.refuse(p, apply.apply, [edit(None, new, replaces="C1")])
        self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
        apply.apply(p, [edit(None, r"\left.z\right|", replaces="C1")])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        decide.decide(p, [choice("C2", "rejected")], "Author")
        self.assertEqual((p / "main.tex").read_bytes(), original)

    def test_math_headers_arguments_and_delimiter_symbols_cannot_be_detached(self):
        # The @ signs mark the two cuts, including when the selected text occurs elsewhere.
        for n, (marked, new) in enumerate((
                (r"$\left@\langle@ x \right\rangle$", r"\lbrace"),
                (r"$@\left@\langle x \right\rangle$", r"\left "),
                (r"$\left\langle x \right@\rangle@$", r"\rbrace"),
                (r"$\left( x @\middle@| y \right)$", r"\middle "),
                (r"$\left( x \middle@|@ y \right)$", "/"),
                (r"$\left( x @\middle|@ y \right)$", r"\middle/"),
                (r"$\left( @x \middle| y@ \right)$", r"x \middle/ y"),
                ("$@\\left( x % \\right)\n + y@ \\right)$", r"\left( z"),
                (r"\[\begin{array}{@cc@}a&x\\b&y\end{array}\]", "lr"),
                (r"\[\begin{array}@{cc}@a&x\\b&y\end{array}\]", "{lr}"),
                (r"\[\begin{aligned}[@t@]a&=x\\b&=y\end{aligned}\]", "b"),
                (r"\[\begin{aligned}@[t]@a&=x\\b&=y\end{aligned}\]", "[b]"),
                (r"\begin{alignat}{@2@}a&=x& c&=y\end{alignat}", "3"),
                (r"\begin{alignat}@{2}@a&=x& c&=y\end{alignat}", "{3}"),
                (r"\begin{equation}a=b\label{@eq:abc@}\end{equation}", "eq:xyz"),
                (r"\begin{equation}a=b\tag{@mark@}\end{equation}", "name"),
                (r"$@\frac@{1}{2}$", r"\dfrac"),
                (r"$@\frac{1}@{2}$", r"\frac{3}"),
                (r"$@\frac@ {1} {2}$", r"\dfrac"),
                (r"$@\frac {1}@ {2}$", r"\frac {3}"),
                (r"$@a$$b@$", "c$$d"))):
            with self.subTest(marked=marked):
                left, old, right = marked.split("@")
                p = self.fixture(str(n), "Intro " + left + old + right + " End.")
                edits = [edit("Intro", "First"), edit(old, new, before=left, after=right + " End.")]
                message = self.refuse(p, apply.apply, edits)
                self.assertIn("main.tex", message)
                self.assertIn("smaller", message)
                self.assertEqual(record.read_events(p), [])

    def test_math_cells_braced_operands_and_whole_inner_blocks_keep_their_surroundings(self):
        for n, (marked, new) in enumerate((
                (r"$@\left\langle x \middle| y \right\rangle@$", r"\left(x+y\right)"),
                (r"$\left\langle @x+y@ \right\rangle$", "x-y"),
                ("$\\left( @x % \\right)\n + y@ \\right)$", "x-y"),
                ("$@\\left( x % \\right)\n + y \\right)@$", "z"),
                (r"\[\begin{array}{cc}a&@x@\\b&y\end{array}\]", "z"),
                (r"\[\begin{aligned}[t]a&=@x@\\b&=y\end{aligned}\]", "z"),
                (r"\begin{alignat}{2}a&=@x@& c&=y\end{alignat}", "z"),
                (r"\begin{equation}a=@b@\label{eq:bc}\end{equation}", "c"),
                (r"\begin{equation}a=@b@\tag{mark}\end{equation}", "d"),
                (r"$@\frac{1}{2}@$", r"\frac{3}{2}"),
                (r"$\frac{@1@}{2}$", "3"),
                (r"$\frac {1} {@2@}$", "4"),
                (r"$@x@+y$", r"\frac{1}{2}"),
                (r"\[@\begin{array}{cc}a&b\\c&d\end{array}@\]", "x"),
                (r"\[@\begin{aligned}[t]a&=b\\c&=d\end{aligned}@\]", "z"),
                (r"\begin{equation}\begin{aligned}u&=\left[@\begin{aligned}[t]a&=b\\c&=d\end{aligned}@"
                 r"\right]\end{aligned}\end{equation}", "z"),
                (r"\[f=@\begin{cases}a&x\\b&y\end{cases}@\]", "x"),
                (r"$a$$@b@$", "c"))):
            with self.subTest(marked=marked):
                left, old, right = ("Intro " + marked + " End.").split("@")
                passage = left + old + right
                p = self.fixture(str(n), passage)
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit(old, new, before=left, after=right)])
                tag = r"\chg{C1}{" + old + "}{" + new + "}"
                self.assertEqual(path.read_bytes(), original.replace(passage.encode(), (left + tag + right).encode()))
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                decide.decide(p, [choice(decision="rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_unsafe_original_proposal_or_replacement_refuses_the_entire_batch(self):
        for i, (body, old, new) in enumerate(UNSAFE):
            with self.subTest(old=old, body=body):
                p = self.fixture(str(i), "Intro " + body)
                message = self.refuse(p, apply.apply, [edit("Intro", "First"), edit(old, new)])
                self.assertIn("main.tex", message)
                self.assertIn("line", message)
                self.assertIn("smaller", message)
                self.assertRegex(message, r"math|table|alignment|break|spacing")
                self.assertEqual(record.read_events(p), [])
        p = self.paper("replacement")
        for new in ("$x", r"\[x\]", "$$x$$", "One & two", r"New\\", r"New\\[12pt]pair", r"Line\newline Next"):
            with self.subTest(new=new):
                self.refuse(p, apply.apply, [edit(new=new)])
        apply.apply(p, [edit()])
        self.refuse(p, apply.apply, [edit(None, r"New\\[3pt]pair", replaces="C1")])
        self.assertEqual(decide.check(p)["pending"], ["C1"])

    def test_whole_inline_and_escaped_text_still_allow_ordinary_edits_and_rejection(self):
        for n, (body, old, new) in enumerate(SAFE):
            with self.subTest(body=body):
                p = self.fixture(str(n), body)
                path = p / "main.tex"
                original = path.read_bytes()
                apply.apply(p, [edit(old, new)])
                self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
                tag, = tex.find_tags(path.read_text(encoding="utf-8"))
                self.assertEqual((tag.old, tag.new), (old, new))
                decide.decide(p, [choice(decision="rejected")], "Author")
                self.assertEqual(path.read_bytes(), original)

    def test_superseding_a_legacy_broken_tag_cannot_leave_unsafe_old_text(self):
        for n, (old, bad) in enumerate(((r"Alpha\\[12pt]Bravo", "Agreed"), ("Alpha", r"Bad\\[2pt]span"))):
            p = self.paper(str(n))
            path = p / "main.tex"
            tag = r"\chg{C1}{" + old + "}{" + bad + "}"
            path.write_bytes(path.read_bytes().replace(b"Alpha", tag.encode()))
            record.write_op(p, "apply", "Author", [proposed(1, before=old, after=tag)])
            self.assertEqual(decide.check(p), {"pending": ["C1"], "problems": []})
            self.refuse(p, apply.apply, [edit(None, "Narrower", replaces="C1")])
            decide.decide(p, [choice(decision="rejected")], "Author")
            self.assertIn(old, path.read_text(encoding="utf-8"))
            apply.apply(p, [edit("Alpha", "North")])
            self.assertEqual(decide.check(p)["pending"], ["C2"])

    @unittest.skipUnless(shutil.which("pdflatex") and shutil.which("pdftotext"), "pdfLaTeX and pdftotext are needed")
    def test_real_original_and_final_layouts_and_the_permitted_tagged_builds(self):
        env = environment(self.root / "tex")

        def render(p, tagged=False):
            for _ in range(2 if tagged else 1):
                built = subprocess.run(["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                                        "main.tex"], cwd=p, env=env, capture_output=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stdout[-1300:])
            if tagged:
                self.assertEqual(version.version(p, exit_code=built.returncode)["errors"], [])
            data = subprocess.run(["pdftotext", "-bbox", "main.pdf", "-"], cwd=p, env=env, check=True,
                                  capture_output=True, timeout=30).stdout
            return [(w.text, float(w.attrib["yMin"])) for w in ET.fromstring(data).iter() if w.tag.endswith("}word")]

        for n, (body, old, new) in enumerate(SAFE + UNSAFE):
            with self.subTest(body=body, old=old):
                p = self.fixture(str(n), body)
                path = p / "main.tex"
                # CMEX10 uses slots 2 and 3 for large square brackets. Without a ToUnicode
                # map pdfTeX can leave these as control bytes in the extracted XHTML.
                mapping = (b"\\pdfgentounicode=1\n\\pdfglyphtounicode{bracketleftbig}{005B}\n"
                           b"\\pdfglyphtounicode{bracketrightbig}{005D}\n")
                path.write_bytes(path.read_bytes().replace(b"\\usepackage{tracked}", mapping + b"\\usepackage{tracked}"))
                original = path.read_bytes()
                self.assertEqual(original.count(old.encode()), 1)
                before = render(p)
                path.write_bytes(original.replace(old.encode(), new.encode()))
                after = render(p)
                self.assertNotEqual(before, after)
                path.write_bytes(original)
                if body == BREAK:
                    positions = dict(before)
                    self.assertGreater(positions["Bravo"] - positions["Alpha"], 18)
                    if old in ("[12pt]", "12pt"):
                        shorter = dict(after)
                        self.assertAlmostEqual(positions["Bravo"] - shorter["Bravo"], 10, delta=0.3)
                if (body, old, new) in UNSAFE:
                    self.refuse(p, apply.apply, [edit(old, new)])
                else:
                    apply.apply(p, [edit(old, new)])
                    tagged = render(p, tagged=True)
                    self.assertIn("C1", dict(tagged))
                    if new == r"\left[z^3\right]":
                        for words in (after, tagged):
                            text = "".join(word for word, _ in words)
                            self.assertEqual((text.count("["), text.count("]")), (1, 1))
                    decide.decide(p, [choice(decision="rejected")], "Author")
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(render(p), before)


class ExactTags(Case):
    def test_a_mutation_of_either_argument_blocks_every_choice_and_supersede(self):
        for index, (old, new) in enumerate((("Other", "Gamma"), ("Alpha", "Unreviewed"),
                                            ("Alpha ", "Gamma"), ("Alpha", " Gamma"))):
            p = self.paper(str(index))
            path = p / "main.tex"
            apply.apply(p, [edit(), edit("outstanding", "remaining")])
            original = record.export(p)[0]["proposed"]["after_tex"]
            altered = r"\chg{C1}{" + old + "}{" + new + "}"
            path.write_bytes(path.read_bytes().replace(original.encode(), altered.encode()))
            before = snapshot(p)
            problems = " ".join(decide.check(p)["problems"])
            self.assertIn("C1", problems)
            self.assertIn("proposal", problems)
            self.assertRegex(problems, r"(?i)restore.*recorded")
            self.assertRegex(problems, r"(?i)wording.*new change")
            self.assertEqual(snapshot(p), before)
            for decision in ("accepted", "rejected"):
                with self.subTest(old=old, new=new, choice=decision):
                    self.refuse(p, decide.decide, [choice("C2"), choice("C1", decision)], "Author")
            self.refuse(p, apply.apply, [edit(None, "Fresh", replaces="C1")])
            self.refuse(p, apply.apply, [edit(altered + " 012", "Fresh 012")])
            self.assertEqual(record.export(p)[0]["proposed"]["after_tex"], original)
            self.assertEqual(len(record.read_events(p)), 2)

    def test_only_line_endings_normalize_and_surrounding_edits_are_preserved(self):
        for action in ("accepted", "rejected", "replaced"):
            p = self.paper(action)
            path = p / "main.tex"
            path.write_bytes(path.read_bytes().replace(b"Alpha", b"Alpha\nBeta"))
            apply.apply(p, [edit("Alpha\nBeta", "Gamma\nDelta")])
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n").replace(b"outstanding", b"author's"))
            self.assertEqual(decide.check(p)["problems"], [])
            if action == "replaced":
                apply.apply(p, [edit(None, "Fresh", replaces="C1")])
                self.assertEqual(decide.check(p)["pending"], ["C2"])
                decide.decide(p, [choice("C2", "rejected")], "Author")
            else:
                decide.decide(p, [choice(decision=action)], "Author")
            expected = b"Gamma\r\nDelta" if action == "accepted" else b"Alpha\r\nBeta"
            self.assertIn(expected + b" 012", path.read_bytes())
            self.assertIn(b"author's final sentence", path.read_bytes())

    def test_comment_only_is_not_a_removed_tag_and_uncommenting_restores_the_pending_choice(self):
        for answer, kept in (("accepted", b"Gamma"), ("rejected", b"Alpha")):
            p = self.paper(answer)
            path = p / "main.tex"
            apply.apply(p, [edit()])
            original = path.read_bytes()
            tag = rb"\chg{C1}{Alpha}{Gamma}"
            path.write_bytes(original.replace(tag, b"% " + tag))
            report = decide.check(p)
            self.assertEqual(report["pending"], [])
            self.assertIn("comment", " ".join(report["problems"]).lower())
            self.refuse(p, decide.decide, [choice(decision=answer)], "Author")
            path.write_bytes(original.replace(tag, tag + b" % " + tag))
            self.assertTrue(decide.check(p)["problems"])
            self.refuse(p, decide.decide, [choice(decision=answer)], "Author")
            path.write_bytes(original)
            self.assertEqual(decide.check(p)["pending"], ["C1"])
            path.write_bytes(original.replace(tag, kept))
            before = path.read_bytes()
            self.assertTrue(decide.check(p)["problems"])
            result, = decide.decide(p, [choice(decision=answer)], "Author")
            self.assertIsNone(result["file"])
            self.assertEqual(path.read_bytes(), before)
            self.assertIsNone(record.export(p)[0]["decided"]["text_as_decided_plain"])
            self.assertEqual(decide.check(p), {"pending": [], "problems": []})
            self.assertEqual(record.raw_events(p)[-1].get("sources"), {"main.tex": source_pair(before, before)})


class DamagedTags(Case):
    chapter = "sections/results/part.tex"
    original = rb"\chg{C1}{Before}{After}"

    def pair(self, name, newline):
        p = self.paper(name)
        main = p / "main.tex"
        main.write_bytes(main.read_bytes().replace(b"Alpha", rb"\input{sections/results/part.tex}" + b"\nAlpha"))
        path = p / self.chapter
        path.parent.mkdir(parents=True)
        path.write_bytes(newline.join((b"Heading", b"", b"% draft", b"Result: Before.", b"")))
        apply.apply(p, [edit("Before", "After", file=self.chapter), edit()])
        self.assertEqual(decide.check(p), {"pending": ["C1", "C2"], "problems": []})
        self.assertEqual(path.read_bytes().count(self.original), 1)
        return p, path

    def assert_damage(self, message, file, line):
        self.assertIn("damaged", message.lower())
        self.assertIn(r"\chg", message)
        self.assertIn(file, message.replace("\\", "/"))
        self.assertRegex(message, rf"(?:\bline |:){line}\b")
        self.assertNotIn("removed it by hand", message)

    def test_active_commands_must_parse_even_without_a_recorded_proposal(self):
        p = self.paper()
        main = p / "main.tex"
        main.write_bytes(main.read_bytes().replace(b"Alpha", rb"\input{part.tex} Alpha"))
        part = p / "part.tex"
        source = b"Intro\n\nResult: "
        for fragment in (rb"\chg", rb"\chg text", rb"\chg{", rb"\chg{C1", rb"\chg{C1}", rb"\chg{C1}text",
                         rb"\chg{C1}{old", rb"\chg{C1}{old}", rb"\chg{C1}{old}new", rb"\chg{C1}{old}{new",
                         rb"\chg{C1}{old}{new\}", rb"\chg{C1}{old}{new%}", rb"\chg{}{old}{new}",
                         rb"\chg{N1}{old}{new}", rb"\chg{C1x}{old}{new}", rb"\chg{C 1}{old}{new}",
                         rb"\\\chg{C1}", rb"\% \chg", b"\\chg \n {C1}\n {old}\n {new"):
            with self.subTest(fragment=fragment):
                part.write_bytes(source + fragment)
                before = snapshot(p)
                report = decide.check(p)
                self.assertEqual(snapshot(p), before)
                self.assertEqual(report["pending"], [])
                self.assertEqual(len(report["problems"]), 1, report)
                self.assert_damage(report["problems"][0], "part.tex", 3)

    def test_a_damaged_id_even_in_a_comment_never_authorizes_hand_removal(self):
        fragments = (rb"\chg{C1}{Before}{After", rb"% \chg{C1", rb"% \chg{C1}", rb"% \chg {C1} {Before}",
                     rb"% \chg{C1}{Before}{After", rb"\chg{N1}{Before}{After}")
        for index, fragment in enumerate(fragments):
            for newline in (b"\n", b"\r\n"):
                with self.subTest(fragment=fragment, newline=newline):
                    p, path = self.pair(f"{index}-{len(newline)}", newline)
                    original = path.read_bytes()
                    path.write_bytes(original.replace(self.original, fragment))
                    for answer in ("accepted", "rejected"):
                        message = self.refuse(p, decide.decide, [choice("C2"), choice("C1", answer)], "Author")
                        self.assert_damage(message, self.chapter, 4)
                    self.assertEqual(len(record.read_events(p)), 2)
                    path.write_bytes(original)
                    decide.decide(p, [choice("C2"), choice("C1", "rejected")], "Author")
                    self.assertEqual(path.read_bytes(), original.replace(self.original, b"Before"))
                    self.assertEqual(decide.check(p), {"pending": [], "problems": []})

    def test_a_stray_command_between_valid_tags_blocks_changes_until_the_source_is_fixed(self):
        p, path = self.pair("stray", b"\n")
        apply.apply(p, [edit("Heading", "Title", file=self.chapter)])
        valid = path.read_bytes()
        path.write_bytes(valid.replace(b"\n\n", b"\n\\chg\n"))
        self.assert_damage(self.refuse(p, decide.decide, [choice("C2"), choice("C1")], "Author"), self.chapter, 2)
        edits = [edit("outstanding", "remaining"), edit(None, "Revised", file=self.chapter, replaces="C1")]
        self.assert_damage(self.refuse(p, apply.apply, edits), self.chapter, 2)
        path.write_bytes(valid)
        apply.apply(p, edits)
        self.assertEqual(decide.check(p), {"pending": ["C2", "C3", "C4", "C5"], "problems": []})
        self.assertIn(rb"\chg{C3}{Heading}{Title}", path.read_bytes())

    def test_cli_refuses_damage_before_inspection_or_otherwise_valid_writes(self):
        edits, choices = self.root / "edits.json", self.root / "choices.json"
        edits.write_text(json.dumps([edit("outstanding", "remaining")]), encoding="utf-8")
        choices.write_text(json.dumps([choice("C2"), choice("C1")]), encoding="utf-8")
        for index, fragment in enumerate((b"\\chg\r\n{C1}{Before}{After", rb"% \chg{C1}{Before}")):
            for cmd, args in (("check", []), ("repair", []), ("apply", ["--edits", edits]),
                              ("decide", ["--decisions", choices, "--by", "Author"])):
                with self.subTest(fragment=fragment, command=cmd):
                    p, path = self.pair(f"{cmd}-{index}", b"\r\n")
                    path.write_bytes(path.read_bytes().replace(self.original, fragment))
                    before = snapshot(p)
                    result = run_pt(cmd, "--paper", p, *args)
                    self.assertEqual(snapshot(p), before)
                    if cmd == "check":
                        self.assertEqual(result.returncode, 1, result.stderr)
                        message, = json.loads(result.stdout)["problems"]
                    else:
                        self.assertEqual(result.returncode, 2, result.stdout)
                        self.assertEqual(result.stdout, "")
                        message = result.stderr
                    self.assert_damage(message, self.chapter, 4)

    def test_an_escaped_command_that_names_the_change_blocks_both_decisions_at_its_actual_site(self):
        for n, fragment in enumerate((rb"\\chg{C1}", rb"\\\\chg{C1}{old}", rb"\\chg {C1}{Before}{Edited}",
                                      rb"% \\chg{C1}{Before}{After}", rb"\\chg{C1{Before}{After}",
                                      rb"\\chg" + b"\r\n" + rb" {C1}")):
            with self.subTest(fragment=fragment):
                p, path = self.pair(str(n), b"\r\n")
                path.write_bytes(path.read_bytes().replace(self.original, b"Before"))
                moved = path.with_name("moved.tex")
                moved.write_bytes(b"Heading\r\n" + fragment + b" Keep this suffix.\r\n")
                before = snapshot(p)
                proposal = record.raw_events(p)[0]
                report = older_copy(self, p, proposal, name=self.chapter, pending=["C2"], other=["moved.tex"])
                self.assertEqual(snapshot(p), before)
                problem, = [s for s in report["problems"] if "moved.tex" in s]
                self.assertEqual(report["pending"], ["C2"])
                messages = [problem]
                for answer in ("accepted", "rejected"):
                    messages.append(self.refuse(p, decide.decide, [choice("C2"), choice("C1", answer)], "Author"))
                for message in messages:
                    self.assertIn("C1", message)
                    self.assertIn("sections/results/moved.tex", message.replace("\\", "/"))
                    self.assertRegex(message, r"\bline 2\b")
                    self.assertNotIn("removed it by hand", message)
                    self.assertRegex(message, r"(?i)recorded.*only")
                    self.assertRegex(message, r"(?i)keep.*after")
                    self.assertRegex(message, r"(?i)record.*reject")
                    if fragment.startswith(b"%"):
                        self.assertRegex(message, r"(?i)delete.*copy")
                moved.write_bytes(moved.read_bytes().replace(fragment, b""))
                result, = decide.decide(p, [choice("C1", "rejected")], "Author")
                self.assertIsNone(result["file"])
                self.assertEqual(moved.read_bytes(), b"Heading\r\n Keep this suffix.\r\n")
                data = path.read_bytes()
                self.assertEqual(record.raw_events(p)[-1].get("sources"), {self.chapter: source_pair(data, data)})
                self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})

    def test_only_mentions_and_other_change_numbers_remain_after_a_genuine_hand_removal(self):
        p, path = self.pair("removed", b"\r\n")
        kept = path.read_bytes().replace(self.original, b"After")
        kept += (rb"\\chg{C10} \\\\chg{C12}{old} \chgExample{C1} \chg@helper{C1} % mention \chg here" + b"\r\n")
        path.write_bytes(kept)
        report = decide.check(p)
        self.assertEqual(report["pending"], ["C2"])
        problem, = report["problems"]
        self.assertIn("C1", problem)
        self.assertIn("removed it by hand", problem)
        result, = decide.decide(p, [choice()], "Author")
        self.assertIsNone(result["file"])
        self.assertEqual(path.read_bytes(), kept)
        self.assertIsNone(record.export(p)[0]["decided"]["text_as_decided_plain"])
        self.assertEqual(decide.check(p), {"pending": ["C2"], "problems": []})
        self.refuse(p, decide.decide, [choice()], "Author")


class LogEvidence(Case):
    def test_contextual_box_echoes_are_not_file_errors_but_adjacent_genuine_errors_remain_fatal(self):
        p = self.paper()
        output = "\nOutput written on main.pdf (1 page, 123 bytes).\n"
        box = "Overfull \\hbox (42.0pt too wide) in paragraph at lines 10--12\n"
        font = "\\OT1/cmtt/m/n/10 main.tex:12: words in a manuscript"
        (p / "main.pdf").write_bytes(b"%PDF-1.5 test")
        log = p / "main.log"
        for good in (box + font, box + "    main.tex:12: words in a manuscript",
                     "    part one.tex:2: echoed words", "./part one.tex:2: LaTeX Warning: normal warning",
                     "./part one.tex:2: Package natbib Info: normal info"):
            log.write_bytes((good + output).encode())
            self.assertEqual(version.version(p, exit_code=0)["errors"], [])
        for bad in ("! Undefined control sequence.", "./part one.tex:2: Undefined control sequence.",
                    "part one.tex:2: Undefined control sequence.",
                    "./part one.tex:2: Package tracked Error: Warning: this is fatal."):
            for prefix in ("", box, box + font + "\n"):
                with self.subTest(line=bad, prefix=prefix):
                    log.write_bytes((prefix + bad + output).encode())
                    self.assertIn(bad, self.refuse(p, version.version, exit_code=0))
        self.assertEqual(len(record.read_events(p)), 1)

    @unittest.skipUnless(shutil.which("pdflatex"), "pdfLaTeX is needed")
    def test_a_real_box_echo_and_a_real_error_inside_a_filename_with_spaces(self):
        env = environment(self.root / "tex")
        for label, body, marker in (("box", r"\hbox to 1pt{\ttfamily main.tex:12: words in a manuscript}",
                                     b"main.tex:12:"),
                                    ("spaces", r"\input{part one.tex}", b"part one.tex:2:"),
                                    ("plain", r"\UnknownExampleCommand", b"! Undefined control sequence.")):
            with self.subTest(label=label):
                p = self.paper(label)
                path = p / "main.tex"
                path.write_bytes(path.read_bytes().replace(b"Alpha", body.encode()))
                flags = []
                if label == "spaces":
                    flags = ["-file-line-error"]
                    (p / "part one.tex").write_bytes(b"Ordinary.\n\\UnknownExampleCommand\nAfter.\n")
                result = subprocess.run(["pdflatex", "-no-shell-escape", "-interaction=nonstopmode",
                                         *flags, "main.tex"], cwd=p, env=env, timeout=60, capture_output=True)
                log = (p / "main.log").read_bytes()
                self.assertIn(marker, log)
                self.assertTrue((p / "main.pdf").is_file())
                if label == "box":
                    self.assertIn(rb"Overfull \hbox", log)
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(version.version(p, exit_code=result.returncode)["version"], "v1")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    for code in (result.returncode, 0):
                        self.assertIn(marker.decode(), self.refuse(p, version.version, exit_code=code))
                    self.assertEqual(record.read_events(p), [])


if __name__ == "__main__":
    unittest.main()
