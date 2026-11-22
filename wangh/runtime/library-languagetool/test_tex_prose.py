import unittest

from tex_prose import proofread


class TexProseTest(unittest.TestCase):
    def check(self, body, newline="\n"):
        source = newline.join((
            r"\documentclass{article}",
            r"\usepackage{amsmath}",
            r"\begin{document}",
            *body.splitlines(),
            r"\end{document}",
            "",
        ))
        lints = proofread(source)
        for lint in lints:
            with self.subTest(lint=lint):
                start, end = lint["span"]["char_start"], lint["span"]["char_end"]
                self.assertLessEqual(0, start)
                self.assertLess(start, end)
                self.assertLessEqual(end, len(source))
                self.assertEqual(source[start:end], lint["matched_text"])
                self.assertEqual(lint["line"], source.count("\n", 0, start) + 1)
                self.assertEqual(lint["column"], start - source.rfind("\n", 0, start))
        return source, lints

    def assert_lint(self, result, excerpt, match, rule):
        source, lints = result
        start = source.index(excerpt) + excerpt.index(match)
        span = {"char_start": start, "char_end": start + len(match)}
        self.assertTrue(
            any(lint["span"] == span and lint["rule"] == rule for lint in lints),
            f"Expected {rule} at {match!r} in {excerpt!r}. Got {lints!r}",
        )

    def assert_clean(self, result, excerpt):
        source, lints = result
        start = source.index(excerpt)
        end = start + len(excerpt)
        self.assertEqual([
            lint for lint in lints
            if lint["span"]["char_start"] < end and lint["span"]["char_end"] > start
        ], [])

    def test_numbered_items_and_nested_table_formatting(self):
        result = self.check(r"""The 1st reading and the 2nd reading agree.
\begin{enumerate}
  \item[1.] The analysis is complete.
  \item[2)] The measurements agree.
\end{enumerate}
\begin{tabular}{rll}
1. & \textbf{\emph{SD}} & \textit{\textbf{SNR}} \\
2) & a valid sample & \textbf{\emph{We observed an decrease.}} \\
\end{tabular}
\begin{tabularx}{\linewidth}{lX}
\textbf{Voltage (V)} & \textbf{Current (A)} \\
415 \ensuremath{\mathrm{V}} & 24 \ensuremath{\mathrm{A}} \\
\end{tabularx}""")
        for excerpt in (
            "The 1st reading and the 2nd reading agree.",
            r"\item[1.] The analysis is complete.",
            r"\item[2)] The measurements agree.",
            r"1. & \textbf{\emph{SD}} & \textit{\textbf{SNR}}",
            r"\textbf{Voltage (V)} & \textbf{Current (A)}",
            r"415 \ensuremath{\mathrm{V}} & 24 \ensuremath{\mathrm{A}}",
        ):
            with self.subTest(excerpt=excerpt):
                self.assert_clean(result, excerpt)
        self.assert_lint(result, "an decrease", "an", "EN_A_VS_AN")

    def test_inline_math_and_following_prose(self):
        result = self.check(r"""The value $q = \frac{a, b}{2}$ is an valid result.
The value \(r = \frac{a, b}{3}\) is an useful result.
The ratio $S_{\rm raw}=a+b$, when bounded, improves stability.
We use $q$, and then use \(r\).""")
        for excerpt in (
            r"$q = \frac{a, b}{2}$",
            r"\(r = \frac{a, b}{3}\)",
            r"$S_{\rm raw}=a+b$,",
            r"We use $q$, and then use \(r\).",
        ):
            with self.subTest(excerpt=excerpt):
                self.assert_clean(result, excerpt)
        self.assert_lint(result, "an valid result", "an", "EN_A_VS_AN")
        self.assert_lint(result, "an useful result", "an", "EN_A_VS_AN")

    def test_figure_and_table_captions(self):
        result = self.check(r"""\begin{figure}
\caption[Baseline]{(a) Operator station. (b) The model is an useful baseline.}
\end{figure}
\begin{table}
\caption{We observed an decrease in temperature.}
\begin{tabular}{ll}
First & Second \\
\end{tabular}
\end{table}""")
        self.assert_clean(result, "(a) Operator station.")
        self.assert_lint(result, "an useful baseline", "an", "EN_A_VS_AN")
        self.assert_lint(result, "an decrease in temperature", "an", "EN_A_VS_AN")

    def test_original_unicode_and_crlf_offsets(self):
        result = self.check(
            "The analysis is complete.\n"
            "\u4e2d\u6587\U00010437 \u4e2d\u6587 We obtained an measurement ,then stopped.",
            newline="\r\n",
        )
        self.assert_lint(result, "an measurement", "an", "EN_A_VS_AN")
        self.assert_lint(result, "measurement ,then", " ,", "COMMA_PARENTHESIS_WHITESPACE")


if __name__ == "__main__":
    unittest.main()
