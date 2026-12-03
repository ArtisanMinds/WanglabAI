import pymupdf
import pytest

from open_webui.utils.library import guide
from open_webui.utils.library.citation_style import (
    anchored_citation_source,
    citation_sequence,
    citation_styles,
    correct_printed_citations,
    numeric_citations,
    printed_citation_lines,
    recover_printed_citations,
    verified_pdf_source,
)


def _recovery_pdf(tmp_path, *pages):
    path = tmp_path / "printed.pdf"
    with pymupdf.open() as pdf:
        for lines in pages:
            page = pdf.new_page()
            for index, line in enumerate(lines):
                page.insert_text((40, 70 + index * 15), line)
        pdf.save(path)
    return path


def _native_paragraph(path, text, *, page_index=0):
    with pymupdf.open(path) as pdf:
        page = pdf[page_index]
        lines = [
            {
                "text": "".join(span["text"] for span in line["spans"]),
                "bbox": [value / (page.rect.height if axis % 2 else page.rect.width)
                         for axis, value in enumerate(line["bbox"])],
            }
            for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
        ]
    return {"kind": "paragraph", "text": text, "page_index": page_index,
            "meta": {"bbox_source": "text_layer", "source_lines": lines}}


def test_verified_pdf_source_reopens_bounded_native_lines_and_corrects_bylines(tmp_path):
    printed = "Native flow studies used different assumptions (Guo et al., 2000; Giannokostas et al., 2021)."
    recognized = printed.replace("2000", "2006").replace("Giannokostas", "Giannakostas")
    path = _recovery_pdf(tmp_path, [printed], ["Unrelated text elsewhere in the PDF."])
    block = _native_paragraph(path, recognized)
    styles = ("author-year", "parenthesized")
    assert verified_pdf_source(path, block, styles) == printed
    assert verified_pdf_source(path, {**block, "page_index": 1}, styles) is None
    assert verified_pdf_source(path, {**block, "text": "A completely different paragraph."}, styles) is None


def test_verified_pdf_source_preserves_latex_and_a_recognized_equation_number(tmp_path):
    text = "After applying the relevant boundary condition, the measured result at t = 8 follows from Eqns (4) and (5)."
    path = _recovery_pdf(tmp_path, [text])
    source = text.replace("Eqns", "Eqs").replace("t = 8", "$t = 8$")
    corrected = verified_pdf_source(path, _native_paragraph(path, source), ("parenthesized",))
    assert corrected == text.replace("t = 8", "$t = 8$")


def test_verified_pdf_source_preserves_printed_citations_when_restoring_inline_math(tmp_path):
    lines = [
        "Figure 8. Deformation and transformation control of liquid metal-based machines.",
        "The liquid metal robot manipulates droplets in narrow space and splits for cooperative",
        "manipulation under magnetic guidance. Adapted with permission.[156] Copyright 2022.",
        "A scalable conductor.[134] A leech-inspired conductor.[150] Magnetic navigation.[133]",
        "A liquid metal-based machine for robotic applications.[112] Measured at t = 8.",
    ]
    path = _recovery_pdf(tmp_path, lines)
    printed = " ".join(lines)
    recognized = printed.replace("narrow space", "narrow spaces").replace("t = 8", "$t = 8$")
    for number, ocr_number in [(156, 15), (134, 14), (150, 8), (133, 13), (112, 12)]:
        recognized = recognized.replace(f"[{number}]", "$^{[" + str(ocr_number) + "]}$")
    block = {**_native_paragraph(path, recognized), "kind": "caption"}
    assert verified_pdf_source(path, block, ("bracketed",)) == printed.replace("t = 8", "$t = 8$")


def test_verified_pdf_source_restores_symbol_only_charge_at_its_printed_position(tmp_path):
    printed = "The measurements indicate the coexistence of Cu+ and Cu2+ (26, 27) across all samples in this experiment."
    source = printed.replace("Cu+", "Cu$^+$").replace("Cu2+", "Cu$^{2+}$")
    path = _recovery_pdf(tmp_path, [printed])
    assert verified_pdf_source(path, _native_paragraph(path, source), ("parenthesized",)) == source
    assert verified_pdf_source(path, _native_paragraph(path, source.replace("$^+$", "$^-$")), ("parenthesized",)) is None


def test_verified_pdf_source_corrects_citation_digits_before_prose_similarity(tmp_path):
    printed = "Polymer networks prevent repulsion [39, 40] and maintain stable delivery."
    source = printed.replace("[39, 40]", "[9, 10, 14]")
    path = _recovery_pdf(tmp_path, [printed])
    assert verified_pdf_source(path, _native_paragraph(path, source), ("bracketed",)) == printed.replace("39, 40", "39,40")


def test_printed_citation_at_line_start_uses_baseline_when_pdf_flag_is_missing():
    from open_webui.utils.library.citation_style import _printed_span_text

    spans = [{"text": "29,30", "size": 5, "flags": 4, "origin": (40, 96)},
             {"text": ". The structure remains stable.", "size": 8.2, "flags": 4, "origin": (55, 100)}]
    assert _printed_span_text(spans) == "²⁹,³⁰. The structure remains stable."
    spans[0]["origin"] = (40, 100)
    assert _printed_span_text(spans) == "²⁹,³⁰. The structure remains stable."
    spans[0]["origin"] = (40, 102)
    assert _printed_span_text(spans) == "29,30. The structure remains stable."


@pytest.mark.parametrize("citation", ["$^5$", "$^{56}$"])
def test_native_math_fonts_do_not_block_correction_of_real_neighboring_citations(citation):
    source = (r"Then, $\mathbf{Z}$ is encoded by layers and fed into the feature transform" + citation
              + r" module, generating $\gamma_i \in \mathbb{R}^1$, $\beta_i \in \mathbb{R}^1$, and finally outputting $\{\mathbf{e}_i^1\}_{i=1}^4$.")
    native = ("Then, Z is encoded by layers and fed into the feature transform⁶⁷ module, generating "
              "γi 2 R¹, βi 2 R¹, and finally outputting fe¹ ig⁴ i = 1.")
    draft = "特征变换" + citation + r"生成 $\gamma_i \in \mathbb{R}^1$ 和 $\beta_i \in \mathbb{R}^1$。"
    region = {"region_id": "math", "kind": "paragraph", "text": source, "translation": draft,
              "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    checked, quality = guide.check_page_citations([region], ("superscript",))
    assert quality["citation_issues"] == []
    assert checked[0]["text"] == source.replace(citation, "$^{67}$")
    assert checked[0]["translation"] == draft.replace(citation, "$^{67}$")


def test_native_sum_and_terminal_formula_exponents_are_not_paper_citations():
    source = (r"The total loss is $\mathcal{L}_{total} = \sum_{i=1}^{4}\mathcal{L}_i$. "
              r"The final prediction combines the outputs $\{\mathbf{p}_i\}_{i=1}^4$.")
    native = "The total loss is Ltotal = P⁴ i = 1Li. The final prediction combines the outputs fpig⁴ i = 1."
    region = {"region_id": "sum", "kind": "paragraph", "text": source, "translation": "对各级损失求和并合并预测。",
              "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    checked, quality = guide.check_page_citations([region], ("superscript",))
    assert quality["citation_issues"] == []
    assert checked[0]["translation"] == region["translation"]
    assert citation_sequence(r"The power $x^5$ is a formula.", ("superscript",)) == ()


@pytest.mark.parametrize("punctuation", [".", ",", ";", ":", "。", "，"])
def test_superscript_citation_after_punctuation_keeps_its_number(punctuation):
    source = f"The observed arteries{punctuation}³⁵–³⁸ Further evidence."
    assert citation_sequence(source, ("superscript",)) == (("superscript", "35-38"),)
    assert citation_sequence(source.replace("³⁸", "³⁹"), ("superscript",)) != citation_sequence(source, ("superscript",))
    assert citation_sequence("Density 1060 kg·m⁻³.⁴⁸", ("superscript",)) == (("superscript", "48"),)


def test_parenthesized_algorithm_citation_matches_chinese_prose():
    assert citation_sequence("An A* path search algorithm (57) finds a path.", ("parenthesized",)) == (("parenthesized", "57"),)
    assert citation_sequence("使用 A* 路径搜索算法 (57) 寻找路径。", ("parenthesized",)) == (("parenthesized", "57"),)
    assert citation_sequence("见算法 (2)，由公式 (3) 求解。", ("parenthesized",)) == ()


def test_parenthesized_citation_can_follow_translated_introductory_punctuation():
    source = "Similarly, the learning-based approach in (16) lacks safety considerations."
    translated = "类似地，(16) 中基于学习的方法未将安全考量纳入其控制策略。"
    expected = (("parenthesized", "16"),)
    assert citation_sequence(source, ("parenthesized",)) == expected
    assert citation_sequence(translated, ("parenthesized",)) == expected
    assert citation_sequence(translated.replace("(16)", "(17)"), ("parenthesized",)) != expected


def test_citation_after_a_translated_number_preserves_unity_reference():
    assert citation_sequence("The ratio is close to unity²⁹.", ("superscript",)) == (("superscript", "29"),)
    assert citation_sequence("该比值接近 1²⁹ 时相关。", ("superscript",)) == (("superscript", "29"),)
    assert citation_sequence(r"The power $1^{29}$ and area mm² are formulas.", ("superscript",)) == ()


@pytest.mark.parametrize("marker,number", [("³,³⁵", "3,35"), ("³–³⁵", "3-35"), ("<sup>3,35</sup>", "3,35")])
def test_superscript_citation_list_after_a_unit_is_not_a_unit_power(marker, number):
    assert citation_sequence(f"The lumen decreases to 1 mm{marker}.", ("superscript",)) == (("superscript", number),)
    assert citation_sequence("The volume is 1 mm³ and the area is 2 mm².", ("superscript",)) == ()


@pytest.mark.parametrize("glyph", ["\ue233", " ", "#"])
def test_inline_math_uses_only_a_printed_private_font_glyph(glyph):
    from difflib import SequenceMatcher
    from open_webui.utils.library.citation_style import _restore_inline_math
    from open_webui.utils.library.geometry import _key

    source = r"We find the path $\mathcal{G}$ connecting both points. From a point of $\mathcal{G}$, we follow it to the goal."
    native = source.replace(r"$\mathcal{G}$", glyph)
    aligned = SequenceMatcher(None, _key(source), _key(native), autojunk=False)
    restored = _restore_inline_math(source, native, aligned)
    assert restored == (source if glyph == "\ue233" else None)


def test_author_year_missing_printed_closer_does_not_swallow_following_prose(tmp_path):
    printed = "For instance, an insect-style robot (Chukewad et al., 2021 is parachute stable."
    draft_source = printed.replace("2021 is", "2021) is")
    path = _recovery_pdf(tmp_path, [printed])
    verified = verified_pdf_source(path, _native_paragraph(path, draft_source), ("author-year",))
    assert verified == printed
    assert citation_sequence(verified, ("author-year",)) == citation_sequence(draft_source, ("author-year",))
    from open_webui.utils.library.translation_recovery import _protect
    protected, values, _ = _protect(verified, ("author-year",), "paragraph")
    assert list(values.values()) == ["(Chukewad et al., 2021"]
    assert protected.endswith(" is parachute stable.")
    assert citation_sequence("(Received in 2021 is the publication record.", ("author-year",)) == ()


def test_verified_pdf_source_composes_a_printed_accent_across_a_hyphenated_name(tmp_path):
    path = _recovery_pdf(tmp_path, [
        "Previous flight studies follow Iriarte-",
        "D´iaz et al. (2011) and the published description of the inertial dynamics.",
    ])
    source = "Previous flight studies follow Iriarte-Diaz et al. (2011) and the published description of the inertial dynamics."
    verified = verified_pdf_source(path, _native_paragraph(path, source), ("author-year",))
    assert "Iriarte-Díaz et al. (2011)" in verified
    assert citation_sequence(verified, ("author-year",)) == (("author-year", "iriarte-diazetal.(2011)"),)
    assert citation_sequence(verified, ("author-year",)) == citation_sequence(source, ("author-year",))
    assert citation_sequence(verified, ("author-year",)) != citation_sequence(source.replace("Diaz", "Dias"), ("author-year",))


def test_verified_pdf_source_joins_a_short_capitalized_author(tmp_path):
    path = _recovery_pdf(tmp_path, [
        "The marker is removed with the image inpainting model Su-",
        "vorov et al. (2021) to avoid visual shortcuts.",
    ])
    source = "The marker is removed with the image inpainting model Suvorov et al. (2021) to avoid visual shortcuts."
    verified = verified_pdf_source(path, _native_paragraph(path, source), ("author-year",))
    assert verified == source
    assert citation_sequence(verified, ("author-year",)) == (("author-year", "suvorovetal.(2021)"),)


@pytest.mark.parametrize("phrase", ["通过式", "根据式", "利用式", "采用式"])
def test_equation_reference_after_chinese_verbs_is_not_a_citation(phrase):
    region = {"region_id": "equation-prose", "kind": "paragraph",
              "text": "The shape is transferred by Equation (8).",
              "translation": f"形状{phrase}（8）进行转换。"}
    checked, quality = guide.check_page_citations([region], ("parenthesized",))
    assert checked[0]["translation"] == region["translation"]
    assert quality["citation_issues"] == []
    assert citation_sequence("另一种模式（8）仍有效。", ("parenthesized",)) == (("parenthesized", "8"),)


def test_author_year_citations_keep_latin_diacritics_and_publisher_punctuation():
    assert citation_sequence(
        "Prior work (Żuk et al., 2021; Guo et al., 2000). Nieuwdorp et al., (2008) agrees.",
        ("author-year",),
    ) == (("author-year", "(zuketal.,2021;guoetal.,2000)"), ("author-year", "nieuwdorpetal.,(2008)"))


@pytest.mark.parametrize(("printed", "translated"), [
    ("COLMAP (Sch¨onberger et al., 2016)", "COLMAP（Schönberger 等，2016）"),
    ("NRGBD (Azinovi´c et al., 2022)", "NRGBD（Azinović等，2022）"),
    ("FLARE (Zhang et al., 2025; Ling et al., 2024)", "FLARE（Zhang 等，2025；Ling 等，2024）"),
    ("Jang et al. (2025)", "Jang 等（2025）"),
])
def test_author_year_printed_accents_and_translated_coauthors(printed, translated):
    styles = ("author-year",)
    expected = citation_sequence(printed, styles)
    assert expected
    assert citation_sequence(translated, styles) == expected
    assert citation_sequence(translated.replace("20", "19"), styles) != expected
    from open_webui.utils.library.translation_recovery import _protect
    protected, values, _ = _protect(printed, styles, "paragraph")
    assert len(values) == len(expected)
    assert all(value in printed for value in values.values())
    assert "⟪formula:" in protected


def test_cached_author_year_draft_recovers_without_accepting_wrong_year(tmp_path):
    printed = "Prior guidance follows COLMAP (Sch¨onberger et al., 2016) for reconstruction."
    source = printed.replace("Sch¨onberger", "Schönberger")
    draft = "先验引导遵循 COLMAP（Schönberger 等，2016）进行重建。"
    path = _recovery_pdf(tmp_path, [printed])
    block = _native_paragraph(path, source)
    region = {"region_id": "prior-guidance", "kind": "paragraph", "text": source,
              "translation": "", "citation_draft": draft, **block["meta"]}
    previous = [{"region_id": region["region_id"], "status": "source_unconfirmed"}]
    checked, quality = guide.check_page_citations([region], ("author-year",), previous)
    assert quality["citation_issues"] == []
    assert checked[0]["translation"] == draft
    checked, quality = guide.check_page_citations(
        [{**region, "text": source.replace("2016", "2024")}], ("author-year",), previous)
    assert quality["citation_issues"] == previous
    assert checked[0]["translation"] == ""


def test_parenthesized_citations_after_et_al_pass_translation_check(tmp_path):
    source = "Previous studies agreed (27). Wang et al. (28) applied imaging."
    translated = "既有研究结论一致（27）。Wang 等（28）使用了成像。"
    styles = ("parenthesized",)
    path = _recovery_pdf(tmp_path, [source])
    region = {"kind": "paragraph", "region_id": "example", "text": source, "translation": translated}

    assert citation_sequence(source, styles) == (("parenthesized", "27"), ("parenthesized", "28"))
    assert recover_printed_citations(path, 0, source, translated, styles) == (source, translated)
    checked, quality = guide.check_page_citations([region], styles)
    assert checked == [region]
    assert quality["citation_issues"] == []


@pytest.mark.parametrize(("source", "translation", "number"), [
    ("The threshold was measured at 300 Hz (35).", "阈值在300 Hz下测得（35）。", "35"),
    ("Magnetic resonance systems with field strengths up to 8 T (1).", "场强高达 8 T 的磁共振系统 (1)。", "1"),
    ("A magnetic field strength of approximately 1.5 T (31).", "最低磁场强度约为 1.5 T (31)。", "31"),
    ("The increased length at that specific time t (74).", "该特定时间 t 的增长长度 (74)。", "74"),
    ("Prototypes had diameters from 0.1 to 1 m (53).", "样机直径为0.1到1米（53）。", "53"),
    ("Absorption was minimal at 780 nm (52).", "在780纳米处吸收极小（52）。", "52"),
    ("Interaction speeds reached 3.0 m/s (4).", "交互速度达到3.0米每秒（4）。", "4"),
    ("Encapsulated materials are released at ~41.7°C (29).", "在约41.7°C时释放包封材料 (29)。", "29"),
    ("Encapsulated materials are released at ~41.7℃ (29).", "在约41.7℃时释放包封材料 (29)。", "29"),
    ("The sample remains stable at 98.6 °F (29).", "样本在98.6 °F下保持稳定 (29)。", "29"),
    ("Some groups used metal- (36) or polymer-tipped cannulas.", "一些组使用金属（36）或聚合物尖端套管。", "36"),
    ("Motion changes across two bifurcation points (118).", "运动跨越两个分岔点后发生变化（118）。", "118"),
    ("Copper valence is between +1 and +2 (28).", "铜的价态介于+1和+2之间（28）。", "28"),
])
def test_parenthesized_citations_after_units_numbers_and_prose(source, translation, number):
    from open_webui.utils.library.translation_recovery import _protect

    styles = ("parenthesized",)
    expected = (("parenthesized", number),)
    assert citation_sequence(source, styles) == citation_sequence(translation, styles) == expected
    _, values, protected = _protect(source, styles, "paragraph")
    assert [value for token, value in values.items() if token in protected] == [f"({number})"]
    region = {"region_id": "paragraph", "kind": "paragraph", "text": source, "translation": "",
              "citation_draft": translation, "bbox_source": "text_layer", "source_lines": [{"text": source}]}
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["translation"] == translation
    assert quality["citation_issues"] == []
    wrong = {**region, "citation_draft": translation.replace(number, "99")}
    assert guide.check_page_citations([wrong], styles)[0][0]["translation"] == ""


@pytest.mark.parametrize("translation", [
    "它们通过自推进 (4)、捕获食物 (5, 6) 等功能，对生物系统[包括人类 (3)]的生存至关重要。",
    "它们通过自推进 (4)、捕获食物 (5, 6) 等功能，对生物系统的生存至关重要。",
    "它们通过自推进 (4)、捕获食物 (5, 6) 等功能，对人类 (3) 和其他人类 (3) 的生存至关重要。",
    "它们通过自推进 (4)、捕获食物 (5, 7) 等功能，对人类 (3) 的生存至关重要。",
    "它们通过自推进 (4)、捕获食物 (5)(6) 等功能，对人类 (3) 的生存至关重要。",
    "它们通过自推进及捕获食物 (4, 5, 6) 等功能，对人类 (3) 的生存至关重要。",
])
def test_translation_citations_allow_clause_order_but_preserve_groups_and_counts(translation):
    source = "They are crucial to biological systems [including human beings (3)] by performing self-propulsion (4) and food capture (5, 6)."
    region = {"region_id": "cilia", "kind": "paragraph", "text": source, "translation": translation,
              "bbox_source": "text_layer", "source_lines": [{"text": source}]}
    checked, quality = guide.check_page_citations([region], ("parenthesized",))
    valid = "生物系统[包括人类" in translation
    assert bool(checked[0]["translation"]) is valid
    assert bool(quality["citation_issues"]) is not valid


def test_source_citations_still_follow_original_pdf_order():
    source = "First result (Smith et al., 2001) and second result (Jones et al., 2002)."
    native = "Second result (Jones et al., 2002) and first result (Smith et al., 2001)."
    region = {"region_id": "original", "kind": "paragraph", "text": source, "translation": source,
              "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    assert guide.check_page_citations([region], ("author-year",))[1]["citation_issues"] == [
        {"region_id": "original", "status": "source_unconfirmed"}]


@pytest.mark.parametrize("native_marker", ["(2)", "(3)"])
def test_page_excludes_explicit_math_parentheses_with_damaged_font_glyphs(native_marker):
    source = r"We recover the $\mathrm{SE}(2)$ state of any point along the path, as previously reported (2)."
    native = f"We recover the 핊피 {native_marker} state of any point along the path, as previously reported (2)."
    draft = r"我们恢复路径上任意点的 $\mathrm{SE}(2)$ 状态，如先前报道 (2)。"
    region = {"region_id": "state", "kind": "paragraph", "text": source, "translation": "",
              "citation_draft": draft, "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    checked, quality = guide.check_page_citations([region], ("parenthesized",))
    if native_marker == "(2)":
        assert checked[0]["translation"] == draft
        assert quality["citation_issues"] == []
    else:
        assert checked[0]["translation"] == ""
        assert quality["citation_issues"] == [{"region_id": "state", "status": "source_unconfirmed"}]


def test_native_math_parentheses_need_matching_prose_and_keep_missing_real_citations():
    from open_webui.utils.library.citation_style import native_citation_text

    source = r"Use the $\mathrm{SE}(2)$ state of a point as previously reported (2)."
    native = "Use the 핊피 (2) elsewhere with no matching prose as previously reported (2)."
    assert native_citation_text(source, native) == native
    native = "Use the 핊피 (2) state of a point as previously reported (2)."
    draft = r"采用点的 $\mathrm{SE}(2)$ 状态。"
    region = {"region_id": "state", "kind": "paragraph", "text": source, "translation": draft,
              "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    checked, quality = guide.check_page_citations([region], ("parenthesized",))
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [{"region_id": "state", "status": "translation_mismatch"}]


@pytest.mark.parametrize("text", [
    "Substituting Eqn (9) into Eqns (4) and (5) yields the result.",
    "The transform acts on Eqs. (17), (18), and (19).",
    "方程 (17, 18) 和 (19) 给出结果。此前已报告该结果 (29)。",
    "式 (17)、(18) 及 (19) 给出结果。此前已报告该结果 (29)。",
    "由式(17)、(18)及(19)给出结果。此前已报告该结果 (29)。",
    "结果见式（17）和（18）。此前已报告该结果 (29)。",
    "如式(17)及(18)所示。此前已报告该结果 (29)。",
    "公式(17)、方程式(18)给出结果。此前已报告该结果 (29)。",
])
def test_numeric_citations_exclude_equation_lists(text):
    expected = (("parenthesized", "29"),) if "(29)" in text else ()
    assert citation_sequence(text, ("parenthesized",)) == expected


@pytest.mark.parametrize("word", ["范式", "方式", "模式", "样式"])
def test_parenthesized_citations_after_chinese_prose_ending_in_shi(word):
    source = "Most strategies require a simplified motion paradigm (35, 36) or a discrete motion process (37–41)."
    draft = f"大多数策略需要显著简化的运动{word} (35, 36) 或离散运动过程 (37–41)。"
    region = {"region_id": "motion", "kind": "paragraph", "text": source, "translation": "",
              "citation_draft": draft, "bbox_source": "text_layer", "source_lines": [{"text": source}]}
    styles = ("parenthesized",)
    assert citation_sequence(draft, styles) == citation_sequence(source, styles)
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["text"] == source and checked[0]["translation"] == draft
    assert quality["citation_issues"] == []
    missing = {**region, "citation_draft": draft.replace("(35, 36)", "")}
    assert guide.check_page_citations([missing], styles)[1]["citation_issues"] == [
        {"region_id": "motion", "status": "translation_mismatch"}]


@pytest.mark.parametrize(("source", "native", "translation", "number"), [
    ("They combine machine learning techniques with the genetic algorithm [35].",
     "They combine machine learning techniques with the genetic algorithm [35].",
     "该方法将机器学习技术与遗传算法相结合 [35]。", "35"),
    ("It tracks magnetic resonance navigation from the start point to the ending point [21].",
     "It tracks magnetic resonance navigation from the start point to the ending point [21].",
     "它跟踪从起点到终点的磁共振导航 [21]。", "21"),
    (r"Set the parameters as $B \in [1, 7]$ and $f \in [0, 3]$ (see Fig. [2] and Algorithm 1) [16].",
     "Set the parameters as B ∈[1, 7] and f ∈[0, 3] (see Fig. [2] and Algorithm 1) [16].",
     r"将参数设置为 $B \in [1, 7]$ 与 $f \in [0, 3]$（见图 [2] 与算法 1）[16]。", "16"),
    ("See Algorithm [1] and Point (2) for an implementation [9].",
     "See Algorithm [1] and Point (2) for an implementation [9].",
     "关于这一实现见算法 [1] 和步骤 (2) [9]。", "9"),
    ("The simulations were based on a laminar flow model, governed by the Navier-Stokes equations.[47]",
     "The simulations were based on a laminar flow model, governed by the Navier-Stokes equations.[47]",
     "仿真基于层流模型，受Navier-Stokes方程控制。[47]", "47"),
    ("See Eq. [47] and Section 2 for the calculation [16].",
     "See Eq. [47] and Section 2 for the calculation [16].",
     "见方程 [47] 和第 2 节所述的计算过程 [16]。", "16"),
    ("See Equation [47] and Section [2] for the calculation [16].",
     "See Equation [47] and Section [2] for the calculation [16].",
     "见方程 [47] 和第 [2] 节所述的计算过程 [16]。", "16"),
])
def test_guide_validates_bracketed_citations_after_prose_and_beside_intervals(source, native, translation, number):
    from open_webui.utils.library.translation_recovery import _protect

    styles = ("bracketed", "parenthesized")
    marker = f"[{number}]"
    expected = (("bracketed", number),)
    assert citation_sequence(source, styles) == citation_sequence(native, styles) == expected
    _, protected_values, protected_citations = _protect(native, styles, "paragraph")
    assert [value for token, value in protected_values.items() if token in protected_citations] == [marker]
    if "∈" in native:
        assert "∈[1, 7]" in protected_values.values()
    region = {"region_id": "paragraph", "kind": "paragraph", "text": source, "translation": "",
              "citation_draft": translation, "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["translation"] == translation
    assert quality["citation_issues"] == []
    wrong = {**region, "citation_draft": translation.replace(marker, "[99]")}
    checked, quality = guide.check_page_citations([wrong], styles)
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


@pytest.mark.parametrize(("source", "translation", "numbers"), [
    ("They cannot perceive human intent [8], [9].", "它们无法感知人类意图 [8], [9]。", ("8", "9")),
    ("Infer user intent from gaze [23]–[25].", "从注视行为中推断用户意图 [23]–[25]。", ("23", "25")),
    ("See Fig. [2] and Table [3]. The list [11] was used.",
     "见图 [2]，参见表 [3]。采用了该列表 [11]。", ("11",)),
    ("The Pisa/IIT SoftHand uses a single actuator to drive 19 joints [26]. "
     "The Yale OpenHand Model T combines elastic couplings and underactuated structures [31].",
     "Pisa/IIT SoftHand 使用单个驱动器驱动 19 个关节 [26]。"
     "Yale OpenHand Model T 将弹性耦合和欠驱动结构相结合 [31]。", ("26", "31")),
    ("See Section [2], Section [3] and Section [4] for the design [16].",
     "见章节 [2]、第 [3] 节和小节 [4] 所述的设计 [16]。", ("16",)),
])
def test_chinese_compounds_keep_bracketed_citations(source, translation, numbers):
    from open_webui.utils.library.translation_recovery import _citation_spans

    styles = ("bracketed",)
    expected = tuple(("bracketed", number) for number in numbers)
    region = {"region_id": "paragraph", "kind": "paragraph", "text": source, "translation": "",
              "citation_draft": translation, "bbox_source": "text_layer", "source_lines": [{"text": source}]}
    assert citation_sequence(translation, styles) == expected
    assert [translation[start:end] for start, end in _citation_spans(translation, styles)] == [f"[{n}]" for n in numbers]
    assert guide.check_page_citations([region], styles)[0][0]["translation"] == translation
    wrong = {**region, "citation_draft": translation.replace(f"[{numbers[0]}]", "[99]")}
    _, quality = guide.check_page_citations([wrong], styles)
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


def test_offline_recovery_requires_unique_prose_and_respects_page_boundaries(tmp_path):
    lines = [
        "The preceding study reached this conclusion.[19] Independent long-term",
        "experiments [34,35] supported the revised interpre-",
        "tation and documented all of the relevant",
    ]
    path = _recovery_pdf(tmp_path, lines, ["measurements [36] in the appendix."], [*lines, *lines])
    source = "Independent long-term experiments¹³⁴,¹³⁵ supported the revised interpretation and documented all of the relevant"
    draft = "独立的长期实验¹³⁴,¹³⁵支持修订后的解释，并记录了所有相关的"
    styles = ("bracketed",)
    assert recover_printed_citations(path, 0, source, draft, styles) == (
        source.replace("¹³⁴,¹³⁵", "[34,35]"), draft.replace("¹³⁴,¹³⁵", "[34,35]"),
    )
    assert recover_printed_citations(path, 0, source + " measurements", draft, styles) is None
    assert recover_printed_citations(path, 2, source, draft, styles) is None
    assert recover_printed_citations(path, 0, source.replace("documented", "discarded"), draft, styles) is None


def test_offline_recovery_inserts_printed_bracket_only_where_words_agree(tmp_path):
    path = _recovery_pdf(tmp_path, [
        "The circular flow is measured during rigid body rotation [36], after the initial pulse.",
    ])
    source = "The circular flow is measured during rigid body rotation, after the initial pulse."
    draft = "圆周流动是在初始脉冲后的刚体旋转中测量的。"
    styles = ("bracketed",)
    assert recover_printed_citations(path, 0, source, draft, styles) == (
        source.replace("rotation,", "rotation [36],"), "",
    )


def test_offline_recovery_replaces_raised_ranges_and_preserves_inline_math(tmp_path):
    path = tmp_path / "raised.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_htmlbox(pymupdf.Rect(40, 45, 540, 150), (
            "Independent field experiments supported the conclusion.<sup>3–6</sup> "
            "The value Re<sup>2</sup> is shown in Eq. (8)."
        ))
        pdf.save(path)
    source = "Independent field experiments supported the conclusion.⁶⁻⁸ The value $Re^{2}$ is shown in Eq. (8)."
    draft = "独立的现场实验支持该结论。⁶⁻⁸ 数值 $Re^{2}$ 见式（8）。"
    assert recover_printed_citations(path, 0, source, draft, ("superscript", "parenthesized")) == (
        source.replace("⁶⁻⁸", "³⁻⁶"), draft.replace("⁶⁻⁸", "³⁻⁶"),
    )


def test_offline_recovery_distinguishes_equation_lists_from_author_year_citations(tmp_path):
    path = _recovery_pdf(tmp_path, [
        "We solve the system specified by Eqns (17), (18), and (19),",
        "following methods introduced by Bai and Wang (2012).",
    ])
    source = "We solve the system specified by Eqns (17), (18), and (19), following methods introduced by Bai and Wang (2012)."
    draft = "按照 Bai and Wang (2012) 提出的方法，求解式（17）、（18）和（19）指定的系统。"
    styles = ("author-year", "parenthesized")
    assert recover_printed_citations(path, 0, source, draft, styles) == (source, draft)
    assert recover_printed_citations(path, 0, source, draft.replace("2012", "2013"), styles) == (source, "")


@pytest.mark.parametrize(("lines", "expected"), [
    (["Several teams investigated these questions (1-3).", "Other models give consistent predictions (4, 5)."], ("parenthesized",)),
    (["The authors tested several candidate devices [ 1 ].", "Subsequent studies replicated the findings [ 2-5 ]."], ("bracketed",)),
    (["Similar results were reported by Smith et al. (2019).", "The same effect was measured earlier (Wang, 2017)."], ("author-year",)),
    (["We identified two features: (1) cancellation and (2) reversal.",
      "Their values can be found in Fig. (1). See also equation (2)."], ()),
])
def test_document_profile_uses_repeated_body_evidence(tmp_path, lines, expected):
    path = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for index, line in enumerate(lines):
            page.insert_text((50, 80 + index * 40), line)
        pdf.save(path)
    assert citation_styles(str(path), "source") == expected


def test_paragraph_flag_is_typed_and_attached_only_to_its_own_recognized_block():
    source = {"regions": [
        {"kind": "paragraph", "text": "continues", "translation": "续文", "paragraph_start": False},
        {"kind": "paragraph", "text": "A new idea.", "translation": "新段", "paragraph_start": True},
        {"kind": "paragraph", "text": "Unclear.", "translation": "不确定", "paragraph_start": "false"},
        {"kind": "footnote", "text": "A note.", "translation": "注释", "paragraph_start": True},
    ]}
    regions = guide.page_regions(source, [0, 0, 1, 1])
    result = guide.recognized({"id": "doc", "user_id": "reader"}, {1: {"regions": regions}}, "vision")
    assert [block["meta"].get("paragraph_start") for block in result["blocks"]] == [False, True, None, None]


def test_numeric_citations_compare_this_papers_markers_without_counting_math():
    styles = ("parenthesized",)
    assert numeric_citations("The result (4、5) follows $x=(28)$.", styles) == {"4,5": 1}
    assert numeric_citations("The result (4, 5) follows $x=(28)$.", styles) == {"4,5": 1}


def test_native_source_repairs_an_ocr_changed_citation_number():
    region = {
        "text": "The simulation agrees with earlier work (28).",
        "meta": {"source_lines": [{"text": "The simulation agrees with earlier work (18)."}]},
    }
    assert anchored_citation_source(region, ("parenthesized",)) == "The simulation agrees with earlier work (18)."


def test_native_source_does_not_replace_unrelated_text_or_chinese_comma_translation():
    region = {
        "text": "The groups were social insects (4、5).",
        "meta": {"source_lines": [{"text": "The groups were social insects (4, 5)."}]},
    }
    assert anchored_citation_source(region, ("parenthesized",)) == region["text"]


def test_source_corrects_adjacent_citations_and_preserves_figure_and_equation_markers():
    source = r"See Fig. (1) and equation (3). The evidence (28)(6) supports $x=(28)$."
    native = r"See Fig. (1) and equation (3). The evidence (18)(6) supports $x=(28)$."
    translation = "见图（1）和公式（3）。证据（28）（6）支持 $x=(28)$。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (
        native, "见图（1）和公式（3）。证据（18）（6）支持 $x=(28)$。"
    )


def test_source_number_correction_requires_matching_text_between_markers():
    source = "The regression (28) confirms the field experiments (6)."
    native = "The regression (18) corroborates the laboratory trials (6)."
    translation = "回归结果（28）证实了现场实验（6）。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (source, translation)


@pytest.mark.parametrize("source,draft,citations", [
    ("In 2007, Clarke et al.⁶ demonstrated endoscopic implantation.",
     "2007年，Clarke等⁶证明了内镜植入的可行性。", (("superscript", "6"),)),
    ("Diagnostic capabilities⁹ were demonstrated. In 2025, Srinivasan et al.¹⁰ reported a multimodal fibre.",
     "诊断能力⁹已获证明。2025年，Srinivasan等¹⁰报道了一种多模态纤维。",
     (("superscript", "9"), ("superscript", "10"))),
])
def test_superscript_after_et_al_recovers_the_matching_paid_translation(source, draft, citations):
    box = [0, 0, 1, .1]
    plain = source.translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789"))
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer",
              "text": source, "translation": "", "citation_draft": draft,
              "source_lines": [{"bbox": box, "text": plain}]}
    issues = [{"region_id": "paragraph", "status": "translation_mismatch"}]
    assert citation_sequence(source, ("superscript",)) == citations
    checked, quality = guide.check_page_citations([region], ("superscript",), issues,
                                                 printed_lines=[(box, plain, source)])
    assert quality == {"citation_issues": []}
    assert checked[0]["translation"] == draft
    bad = {**region, "citation_draft": draft.replace("⁶", "⁵").replace("¹⁰", "¹¹")}
    checked, quality = guide.check_page_citations([bad], ("superscript",), issues,
                                                 printed_lines=[(box, plain, source)])
    assert checked[0]["translation"] == ""
    assert quality == {"citation_issues": issues}


def test_source_correction_cannot_guess_where_to_restore_a_missing_adjacent_translation_marker():
    source = "Prior evidence (28)(28) supports this conclusion."
    native = "Prior evidence (18)(28) supports this conclusion."
    translation = "既有证据（28）支持这一结论。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (native, translation)


def test_superscript_after_prose_diagram_and_algorithm_is_not_a_local_figure_number():
    styles = ("superscript",)
    source = "Design schematic³¹ and an evolutionary algorithm⁶⁴ describe the method."
    translated = "设计示意图³¹和进化算法⁶⁴描述了该方法。"
    expected = (("superscript", "31"), ("superscript", "64"))
    assert citation_sequence(source, styles) == citation_sequence(translated, styles) == expected
    for structural in ("图4展示结构。", "图⁴展示结构。", "如图⁴所示。", "参见图⁴。", "Figure⁴ shows the structure.",
                       "见算法⁶⁴。", "Algorithm⁶⁴ describes the method."):
        assert citation_sequence(structural, styles) == ()


@pytest.mark.parametrize("style,marker", [("superscript", "⁸²"), ("bracketed", "[82]"), ("parenthesized", "(82)")])
def test_named_scientific_tables_can_carry_citations(style, marker):
    source = f"Descriptions of crystals inspired by Wyckoff tables{marker}."
    assert citation_sequence(source, (style,)) == ((style, "82"),)
    for structural in (f"Table{marker} shows the results.", f"See tables{marker}.",
                       f"The results are in Tables{marker}.", f"The supplementary tables{marker} show the results."):
        assert citation_sequence(structural, (style,)) == ()


@pytest.mark.parametrize("citation", [False, True])
def test_page_ignores_native_math_exponents_and_keeps_neighboring_citations(citation):
    box = [0, 0, 1, .1]
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer",
              "text": "The Reynolds number $Re^{2}$" + ("²" if citation else "") + " matters.",
              "translation": "雷诺数 $Re^{2}$" + ("<sup>2</sup>" if citation else "") + " 很重要。",
              "source_lines": [{"bbox": box, "text": "The Reynolds number Re" + ("22" if citation else "2") + " matters."}]}
    printed = [(box, region["source_lines"][0]["text"],
                "The Reynolds number Re" + ("²²" if citation else "²") + " matters.")]
    checked, quality = guide.check_page_citations([region], ("superscript",), printed_lines=printed)
    assert checked == [region]
    assert quality == {"citation_issues": []}

    if citation:
        bad = {**region, "translation": "雷诺数 $Re^{2}$ 很重要。"}
        checked, quality = guide.check_page_citations([bad], ("superscript",), printed_lines=printed)
        assert checked[0]["translation"] == ""
        assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


@pytest.mark.parametrize("translation", [
    "结果见¹，现场见²，补充说明。",
    "结果见［1］，现场见²，补充说明见¹。",
    "结果见¹，现场见²，补充说明见¹²。",
])
def test_page_rejects_changed_citation_count_and_style(translation):
    region = {"region_id": "paragraph", "kind": "paragraph",
              "text": "The result¹, the field observation², and the additional detail¹.",
              "translation": translation}
    checked, quality = guide.check_page_citations([region], ("bracketed", "superscript"))
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


def test_citations_keep_delimiters_and_accept_equivalent_typography():
    styles = ("bracketed", "parenthesized", "superscript", "author-year")
    source = "Evidence [12–14] and reports¹,³ (Smith et al., 2020; Jones & Ng, 2021a)."
    faithful = "证据［12—14］及报告<sup>1、3</sup>（Smith et al.，2020；Jones & Ng，2021a）。"
    expected = (("bracketed", "12-14"), ("superscript", "1,3"),
                ("author-year", "(smithetal.,2020;jones&ng,2021a)"))
    assert citation_sequence(source, styles) == citation_sequence(faithful, styles) == expected
    assert citation_sequence(faithful.replace("［12—14］", "（12—14）"), styles) != expected
    assert citation_sequence(faithful.replace("12—14", "12，14"), styles) != expected
    assert citation_sequence(faithful.replace("2021a", "2021b"), styles) != expected
    assert citation_sequence("模型见图（12），公式（3），$x=(5)$。", styles) == ()
    assert citation_sequence("Evidence<sup>3</sup>^{3}.", styles) == (("superscript", "3"),) * 2


def test_publisher_issue_dates_do_not_count_as_author_year_citations(tmp_path):
    from open_webui.utils.library.translation_recovery import _citation_spans

    lines = ["Physics of Fluids (October 2022)", "Physics of Fluids (August 2024)",
             "Physics of Fluids (December 2025)", "Available online (May 2022)"]
    styles = ("author-year",)
    text = "\n".join(lines)
    translation = "《流体物理》2022 年 10 月、2024 年 8 月、2025 年 12 月。2022 年 5 月上线。"
    path = _recovery_pdf(tmp_path, lines)
    region = {**_native_paragraph(path, text), "region_id": "related", "translation": "",
              "citation_draft": translation}
    region.update(region.pop("meta"))

    inferred = citation_styles(str(path), "related-articles")
    assert inferred == ()
    assert citation_sequence(text, styles) == citation_sequence(" ".join(lines), styles) == ()
    assert _citation_spans(text, styles) == []
    issue = {"region_id": "related", "status": "translation_mismatch"}
    checked, quality = guide.check_page_citations([region], inferred, [issue])
    assert checked[0]["translation"] == translation
    assert quality["citation_issues"] == []
    checked, quality = guide.check_page_citations([{**region, "bbox_source": "model"}], inferred, [issue])
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [issue]
    checked, quality = guide.check_page_citations([{**region, "citation_draft": f"{translation} (May 2020)"}], inferred, [issue])
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [issue]


@pytest.mark.parametrize("citation", ["(May 2020)", "(March, 2020)", "(June et al., 2020)",
                                     "(March 2020; June 2021)", "May et al. (2020)"])
def test_month_names_still_count_as_authors_in_citations(citation):
    from open_webui.utils.library.translation_recovery import _citation_spans

    styles = ("author-year",)
    text = f"Previous studies {citation} support these findings."
    start, end = _citation_spans(text, styles)[0]
    assert text[start:end] == citation
    assert len(citation_sequence(text, styles)) == 1
    region = {"region_id": "paper", "kind": "paragraph", "text": text,
              "translation": f"既有研究 {citation.replace('2020', '2022')} 支持该发现。"}
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [{"region_id": "paper", "status": "translation_mismatch"}]


def test_page_preserves_latex_wrapped_superscript_citations_and_inline_math():
    box = [0, 0, 1, .1]
    plain = "Prior work35 reports the Reynolds number Re2. Other studies28,37 confirm it."
    printed = "Prior work³⁵ reports the Reynolds number Re². Other studies²⁸,³⁷ confirm it."
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer",
              "text": r"Prior work$^{35}$ reports the Reynolds number $Re^{2}$. Other studies\({}^{28,37}\) confirm it.",
              "translation": "既有研究³⁵报告了雷诺数 $Re^{2}$。其他研究$^{28,37}$证实了这一结果。",
              "source_lines": [{"bbox": box, "text": plain}]}
    checked, quality = guide.check_page_citations([region], ("superscript",), printed_lines=[(box, plain, printed)])
    assert checked == [region]
    assert quality == {"citation_issues": []}


@pytest.mark.parametrize(("clipped", "source"), [
    ("A published result [ 81", "A published result [81]."),
    ("164, 165, 202 ]. Several follow-up studies confirm this.", "[164, 165, 202]. Several follow-up studies confirm this."),
])
def test_saved_fragment_recovers_only_brackets_present_on_its_original_pdf_line(tmp_path, clipped, source):
    path = tmp_path / "citations.pdf"
    full = ("A published result [ 81 ]." if clipped.startswith("A published")
            else "[ 164, 165, 202 ]. Several follow-up studies confirm this.")
    styles = ("bracketed",)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 80), full)
        pdf.save(path)
    glyphs = printed_citation_lines(path, 0, styles)
    (bbox, _, _), = glyphs
    draft = next(number for _, number in citation_sequence(source, styles))
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer", "text": source,
              "translation": "", "citation_draft": f"已发表的证据 [{draft}]。",
              "source_lines": [{"text": clipped, "bbox": bbox}]}
    checked, quality = guide.check_page_citations([region], styles, printed_lines=glyphs)
    assert checked[0]["translation"] == region["citation_draft"] and not quality["citation_issues"]
    region["source_lines"][0]["bbox"] = [0, .5, 1, .6]
    checked, quality = guide.check_page_citations([region], styles, printed_lines=glyphs)
    assert not checked[0]["translation"]
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "source_unconfirmed"}]


@pytest.mark.parametrize("wrapper", ("$^{[49]}$", "$^{49}$", "^{49}", "^49", "⁴⁹", "<sup>49</sup>"))
def test_bracketed_citation_restores_printed_notation_without_rewriting_equations(wrapper):
    source = f"Evidence supports the conclusion.{wrapper} The value $Re^{{2}}$ matters."
    printed = "Evidence supports the conclusion.[49] The value Re2 matters."
    translation = f"证据支持此结论。{wrapper} 数值 $Re^{{2}}$ 很重要。"
    region = {"region_id": "paragraph", "kind": "paragraph", "text": source, "translation": "",
              "bbox_source": "text_layer", "citation_draft": translation, "source_lines": [{"text": printed}]}
    styles = ("bracketed",)
    checked, quality = guide.check_page_citations([region], styles)
    assert not quality["citation_issues"]
    assert checked[0]["text"] == source.replace(wrapper, "[49]")
    assert checked[0]["translation"] == translation.replace(wrapper, "[49]")

    region["source_lines"][0]["text"] = "Evidence supports the conclusion. The value Re2 [49] matters."
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["text"] == source and not checked[0]["translation"]
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "source_unconfirmed"}]


def test_verified_source_reads_same_baseline_fragments_before_joining_hyphens(tmp_path):
    path = tmp_path / 'fragmented-reference.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=720, height=720)
        page.insert_text((40, 70), 'The material will expand or con-')
        page.insert_text((350, 90), '170] allowing the material to adjust.')
        page.insert_text((40, 90), 'tract upon contact with a solvent,[169,')
        pdf.save(path)
    source = 'The material will expand or contract upon contact with a solvent,[169, 170] allowing the material to adjust.'
    block = _native_paragraph(path, source)
    block['meta']['source_lines'].sort(key=lambda line: (line['bbox'][1], -line['bbox'][0]))
    assert verified_pdf_source(path, block, ('bracketed',)) == source


def test_native_citation_digits_split_by_font_spacing_remain_one_reference(tmp_path):
    source = 'The coated microparticles [4 8 ] will be expelled from the body through metabolic processes.'
    path = _recovery_pdf(tmp_path, [source])
    corrected = verified_pdf_source(path, _native_paragraph(path, source.replace('[4 8 ]', '[48]')), ('bracketed',))
    assert citation_sequence(corrected, ('bracketed',)) == (('bracketed', '48'),)
    assert citation_sequence('微粒[48]经代谢排出。', ('bracketed',)) == (('bracketed', '48'),)


def test_verified_source_restores_latex_zeta_from_native_greek(tmp_path):
    path = tmp_path / 'native-zeta.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_htmlbox(pymupdf.Rect(40, 60, 550, 120), 'The damping ratio ζ controls the relaxation time of the system [12].')
        pdf.save(path)
    source = r'The damping ratio $\zeta$ controls the relaxation time of the system [12].'
    assert verified_pdf_source(path, _native_paragraph(path, source), ('bracketed',)) == source
