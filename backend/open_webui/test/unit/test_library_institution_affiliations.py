from open_webui.utils.library.groups import _output_institutions, affiliation_institutions
from open_webui.utils.library.institution_names import institution_localities


SHORT = "Southeast University"
NANJING = "School of Mechanical Engineering, Southeast University, Nanjing 211189, China."
DHAKA = "Department of Engineering, Southeast University, Dhaka, Bangladesh"
UNKNOWN_ID = "ambiguous:southeast university"
NANJING_ID = "https://ror.org/04ct4d772"
DHAKA_ID = "https://ror.org/00cf0ab87"


def test_look_up_localities_by_ror_id_for_identically_named_organizations():
    assert institution_localities([NANJING_ID, DHAKA_ID, NANJING_ID, UNKNOWN_ID, "https://ror.org/missing"]) == {
        NANJING_ID: "Nanjing", DHAKA_ID: "Dhaka"}


def test_same_author_uses_located_affiliation_without_reassigning_other_authors():
    bib = {"authors": [
        {"name": "A", "affiliation": [SHORT, NANJING]},
        {"name": "B", "affiliation": [SHORT]},
        {"name": "C", "affiliation": [SHORT, DHAKA]},
    ]}
    by_author, resolved = affiliation_institutions(bib)
    assert [{resolved[raw][0] for raw in names} for names in by_author] == [
        {NANJING_ID}, {UNKNOWN_ID}, {DHAKA_ID}]
    assert set(_output_institutions(bib, [{"index": 0, "name": "A"}], [])) == {UNKNOWN_ID, DHAKA_ID}


def test_same_author_keeps_short_name_when_two_located_institutions_match():
    bib = {"authors": [{"name": "A", "affiliation": [SHORT, NANJING, DHAKA]}]}
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {UNKNOWN_ID, NANJING_ID, DHAKA_ID}


def test_affiliation_ids_and_unique_printed_markers_resolve_own_author():
    bib = {"affiliations": [
        {"id": "a", "name": NANJING, "markers": ["1"]},
        {"id": "b", "name": DHAKA, "markers": ["2"]},
    ], "authors": [
        {"name": "A", "affiliation": [SHORT], "affiliation_ids": ["a"], "markers": ["2"]},
        {"name": "B", "affiliation": [SHORT], "markers": ["2", "*"]},
        {"name": "C", "affiliation": [SHORT], "markers": ["*"]},
    ]}
    by_author, resolved = affiliation_institutions(bib)
    assert [{resolved[raw][0] for raw in names} for names in by_author] == [
        {NANJING_ID}, {DHAKA_ID}, {UNKNOWN_ID}]
    bib["affiliations"][0]["markers"] = ["2"]
    by_author, resolved = affiliation_institutions(bib)
    assert {resolved[raw][0] for raw in by_author[1]} == {UNKNOWN_ID}


def test_local_affiliation_references_are_resolved_before_institution_and_author_identity():
    address = "Department of Mechanical Engineering, National University of Singapore, Queenstown, Singapore"
    bib = {"affiliations": [{"id": "aff-3", "name": address, "markers": ["3"]}], "authors": [
        {"name": "Zhiqiang Tang", "affiliation": ["aff-3"], "affiliation_ids": ["aff-3"]},
        {"name": "Another Author", "affiliation": ["aff-3", address]},
        {"name": "Missing Address", "affiliation": ["aff-9", "3M"], "affiliation_ids": ["aff-9"]},
    ]}
    by_author, resolved = affiliation_institutions(bib)
    assert by_author == [[address], [address], ["3M"]]
    assert "aff-3" not in resolved and "aff-9" not in resolved
    assert resolved[address][1] == "National University of Singapore"


def test_unique_published_affiliation_resolves_short_name_without_author_link():
    bib = {"affiliations": [
        {"id": "a", "name": NANJING},
        {"id": "b", "name": "Southeast University, Nanjing, China"},
        {"id": "c", "name": "Harbin Institute of Technology"},
    ], "authors": [{"name": "A", "affiliation": [SHORT]}]}
    by_author, resolved = affiliation_institutions(bib)
    assert [resolved[raw][0] for raw in by_author[0]] == [NANJING_ID]
    assert {key for key, _, _ in resolved.values()} == {NANJING_ID}

    bib["affiliations"].append({"id": "d", "name": DHAKA})
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {UNKNOWN_ID}

    bib["affiliations"].pop()
    bib["authors"].append({"name": "B", "affiliation": [DHAKA]})
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {UNKNOWN_ID, DHAKA_ID}


def test_attributed_quotation_supplies_location_only_in_the_institutions_own_clause():
    bib = {"affiliations": [{"name": SHORT, "evidence": [
        {"role": "affiliation", "text": "A is with Other University, Dhaka, Bangladesh, and also with the School "
                                         "of Mechanical Engineering, Southeast University, Nanjing 211189, China."},
    ]}], "authors": [{"name": "A", "affiliation": [SHORT]}]}
    _, resolved = affiliation_institutions(bib)
    assert resolved[SHORT][0] == NANJING_ID

    evidence = bib["affiliations"][0]["evidence"]
    evidence.append({"role": "affiliation", "text": "B is with Engineering, Southeast University, Dhaka, Bangladesh."})
    _, resolved = affiliation_institutions(bib)
    assert resolved[SHORT][0] == UNKNOWN_ID

    evidence[0]["text"] = "A is with Southeast University, School of Engineering, Other University, Dhaka, Bangladesh."
    evidence.pop()
    _, resolved = affiliation_institutions(bib)
    assert resolved[SHORT][0] == UNKNOWN_ID


def test_same_author_merges_the_same_department_address_with_a_location_suffix():
    without_city = ("State Key Laboratory of Digital Medical Engineering, School of Instrument Science and "
                    "Engineering, Southeast University")
    with_city = f"{without_city}, Nanjing, China"
    bib = {"authors": [{"name": "A", "affiliation": [without_city, with_city]}]}
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {NANJING_ID}


def test_published_affiliation_resolves_unpunctuated_address_with_misleading_interior_name():
    for unit, university, locality, key in (
        ("Chow Yuk Ho Technology Center for Innovative Medicine", "CUHK", "Shatin N.T. Hong Kong China",
         "https://ror.org/00t33hh48"),
        ("Hubei Collaborative Innovation Centre for Advanced Organic Chemical Materials and Ministry of Education "
         "Key Laboratory for the Green Preparation and Application of Functional Materials", "Hubei University",
         "Wuhan 430062 China", "https://ror.org/03a60m280"),
    ):
        printed = f"{unit}, {university}"
        raw = f"{unit} {university} {locality}"
        bib = {"affiliations": [{"name": printed}],
               "authors": [{"name": "A", "affiliation": [raw, university]}]}
        _, resolved = affiliation_institutions(bib)
        assert {identity for identity, _, _ in resolved.values()} == {key}
        assert raw in resolved[printed][2]

        bib["authors"][0]["affiliation"][0] = f"{unit} {university} Delhi India"
        _, resolved = affiliation_institutions(bib)
        assert printed not in resolved


def test_a_distinct_hospital_does_not_resolve_a_bare_university_name():
    hospital = "Zhongda Hospital Southeast University, Nanjing, China"
    bib = {"authors": [{"name": "A", "affiliation": [SHORT, hospital]}]}
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {UNKNOWN_ID, "https://ror.org/01k3hq685"}

    bib["affiliations"] = [{"name": SHORT}]
    _, resolved = affiliation_institutions(bib)
    assert {key for key, _, _ in resolved.values()} == {UNKNOWN_ID, "https://ror.org/01k3hq685"}
