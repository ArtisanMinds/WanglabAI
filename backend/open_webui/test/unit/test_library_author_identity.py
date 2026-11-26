"""Author graph identities use only the papers supplied to the resolver."""
from open_webui.utils.library.author_identity import resolve_authors


ADA = "0000-0002-1825-0097"
OTHER = "0000-0001-5109-3700"


def paper(paper_id, *authors):
    return {"id": paper_id, "bib": {"authors": [
        {"name": author} if isinstance(author, str) else author for author in authors
    ]}}


def affiliations(*paper_ids):
    return {paper_id: [{"https://ror.org/04ct4d772"}] for paper_id in paper_ids}


def test_orcid_normalizes_verified_variants_and_uses_best_public_name():
    papers = [
        paper("b", {"name": "A. Lovelace (ada@example.org)", "orcid": "https://orcid.org/" + ADA}),
        paper("a", {"name": "Ada Lovelace", "orcid": ADA.replace("-", "")}),
        paper("c", {"name": "Ada Lovelace", "orcid": "0000-0002-1825-0098"}),
    ]
    identities = resolve_authors(papers, {})
    assert identities["a", 0] == identities["b", 0]
    assert identities["a", 0].id == "author:orcid:" + ADA
    assert identities["a", 0].name == "Ada Lovelace"
    assert identities["a", 0].aliases == ("A. Lovelace",)
    assert identities["c", 0].id == "author:c:0"


def test_ORCID_conflict_is_not_bridged_by_an_author_without_an_id():
    papers = [
        paper("a", {"name": "Ada Lovelace", "orcid": ADA, "email": "ada@example.org"}),
        paper("b", {"name": "Ada Lovelace", "email": "ada@example.org"}),
        paper("c", {"name": "Ada Lovelace", "orcid": OTHER, "email": "ada@example.org"}),
    ]
    identities = resolve_authors(papers, affiliations("a", "b", "c"))
    assert len({entry.id for entry in identities.values()}) == 3


def test_duplicate_ORCID_and_duplicate_name_on_one_byline_stay_distinct():
    author = {"name": "Ada Lovelace", "orcid": ADA}
    papers = [paper("a", author, author), paper("b", author)]
    identities = resolve_authors(papers, {"a": [{"ror"}, {"ror"}], "b": [{"ror"}]})
    assert len({entry.id for entry in identities.values()}) == 3


def test_author_email_can_link_abbreviations_but_shared_mailboxes_cannot():
    def author(name, email):
        return {"name": name, "email": email}

    papers = [
        paper("a", author("Ada Lovelace", "Ada@example.org"), author("Grace Hopper", "office@example.org")),
        paper("b", author("A. Lovelace", "ada@example.org"), author("Grace Hopper", "office@example.org")),
        paper("c", author("Katherine Johnson", "papers@example.org"), author("Dorothy Vaughan", "papers@example.org")),
        paper("d", author("Katherine Johnson", "papers@example.org")),
    ]
    identities = resolve_authors(papers, {})
    assert identities["a", 0] == identities["b", 0]
    assert identities["a", 1] != identities["b", 1]
    assert identities["c", 0] != identities["d", 0]
    assert all("@" not in repr(identity) for identity in identities.values())


def test_same_name_needs_institution_or_coauthor_and_handles_name_order():
    papers = [
        paper("a", "García Márquez, Gabriel"),
        paper("b", {"name": "Gabriel Garcia Marquez", "given": "Gabriel", "family": "Garcia Marquez"}),
        paper("c", "Gabriel Garcia Marquez"),
        paper("d", "Xin Wang"),
        paper("e", "Wang Xin"),
        paper("f", "王欣"),
        paper("g", "王 欣"),
    ]
    identities = resolve_authors(papers, affiliations("a", "b", "d", "e", "f", "g"))
    assert identities["a", 0] == identities["b", 0]
    assert identities["a", 0] != identities["c", 0]
    assert identities["d", 0] == identities["e", 0]
    assert identities["f", 0] == identities["g", 0]


def test_conflicting_full_names_make_a_shared_initial_ambiguous():
    papers = [paper("a", "Alex Smith"), paper("b", "A. Smith"), paper("c", "Anthony Smith")]
    identities = resolve_authors(papers, affiliations("a", "b", "c"))
    assert len({entry.id for entry in identities.values()}) == 3
    assert resolve_authors(reversed(papers), affiliations("a", "b", "c")) == identities


def test_selected_group_bylines_link_public_name_across_institutions_and_name_orders():
    roster = [("account", ("林晓宁",))]
    papers = [paper("a", "Xiaoning Lin"), paper("b", "Lin Xiaoning"), paper("c", "林晓宁"),
              paper("unselected", "Xiaoning Lin")]
    for item in papers[:3]:
        item["member_authors"] = [{"index": 0, "name": item["bib"]["authors"][0]["name"]}]
    resolved = resolve_authors(papers, {}, roster=roster)
    author = resolved["a", 0]
    assert author == resolved["b", 0] == resolved["c", 0]
    assert {"林晓宁", "晓宁林", "Xiaoning Lin", "Lin Xiaoning"} <= {author.name, *author.aliases}
    assert author != resolved["unselected", 0]
    assert "account" not in repr(author)
    ambiguous = resolve_authors(papers, {}, roster=[*roster, ("second", ("林小宁",))])
    assert ambiguous["a", 0] != ambiguous["b", 0]
    assert not ambiguous["a", 0].aliases


def test_coauthor_disambiguates_shared_initial_with_the_same_institution():
    collaborator = {"name": "Diana Thomas", "orcid": ADA}
    papers = [
        paper("a", "Alex Smith", collaborator),
        paper("b", "A. Smith", collaborator),
        paper("c", "Anthony Smith", "Grace Hopper"),
    ]
    identities = resolve_authors(papers, affiliations("a", "b", "c"))
    assert identities["a", 0] == identities["b", 0]
    assert identities["a", 0] != identities["c", 0]


def test_one_shared_coauthor_and_a_full_name_do_not_merge_homonyms():
    collaborator = {"name": "Diana Thomas", "orcid": ADA}
    papers = [paper("a", "Alex Smith", collaborator), paper("b", "Alex Smith", collaborator)]
    identities = resolve_authors(papers, {})
    assert identities["a", 0] != identities["b", 0]
    assert identities["a", 1] == identities["b", 1]


def test_two_independently_identified_coauthors_corroborate_a_full_name_or_initials():
    collaborators = [{"name": "Diana Thomas", "orcid": ADA}, {"name": "Grace Hopper", "orcid": OTHER}]
    papers = [
        paper("a", "Alex Smith", *collaborators),
        paper("b", "Alex Smith", *collaborators),
        paper("c", "A. Smith", *collaborators),
    ]
    identities = resolve_authors(papers, {})
    assert identities["a", 0] == identities["b", 0] == identities["c", 0]


def test_initials_at_the_same_institution_alone_stay_separate():
    papers = [paper("a", "Alex Smith"), paper("b", "A. Smith")]
    identities = resolve_authors(papers, affiliations("a", "b"))
    assert identities["a", 0] != identities["b", 0]


def test_middle_given_and_family_name_conflicts_are_not_compound_variants():
    papers = [
        paper("a", "Alex James Smith", "Maria Garcia Lopez", "Gabriel Garcia Marquez"),
        paper("b", "Alex Jordan Smith", "Maria Lopez", "Gabriel Garcia"),
        paper("c", "Alex Smith", {"name": "Maria Garcia Lopez", "given": "Maria Garcia", "family": "Lopez"}),
        paper("d", {"name": "Maria Garcia Lopez", "given": "Maria", "family": "Garcia Lopez"}),
    ]
    institutions = {"a": [{"ror"}] * 3, "b": [{"ror"}] * 3, "c": [{"ror"}] * 2, "d": [{"ror"}]}
    identities = resolve_authors(papers, institutions)
    assert len({identities[paper_id, 0] for paper_id in "abc"}) == 3
    assert identities["a", 1] != identities["b", 1]
    assert identities["a", 2] != identities["b", 2]
    assert identities["c", 1] != identities["d", 0]


def test_ordered_compound_surnames_and_single_names_with_corroboration():
    papers = [
        paper("a", {"name": "Gabriel García Márquez", "given": "Gabriel", "family": "García Márquez"}, "Sukarno"),
        paper("b", "Garcia Marquez Gabriel", "Sukarno"),
    ]
    identities = resolve_authors(papers, {"a": [{"ror"}, {"ror"}], "b": [{"ror"}, {"ror"}]})
    assert identities["a", 0] == identities["b", 0]
    assert identities["a", 1] == identities["b", 1]


def test_coauthor_with_conflicting_ORCID_does_not_corroborate_a_name():
    papers = [
        paper("a", "Alex Smith", {"name": "Diana Thomas", "orcid": ADA}),
        paper("b", "Alex Smith", {"name": "Diana Thomas", "orcid": OTHER}),
    ]
    identities = resolve_authors(papers, {})
    assert identities["a", 0] != identities["b", 0]


def test_excluded_papers_cannot_supply_identity_evidence_or_aliases():
    alice, shared, private = [
        paper("a", "Alex Smith"),
        paper("b", "Smith, Alex"),
        paper("c", {"name": "Alex Smith", "orcid": ADA}),
    ]
    full = resolve_authors([alice, shared, private], affiliations("a", "b", "c"))
    assert full["a", 0] == full["b", 0] == full["c", 0]
    visible = resolve_authors([alice, shared], affiliations("a", "b", "c"))
    assert visible["a", 0] == visible["b", 0]
    assert visible["b", 0].id == "author:a:0"
    isolated = resolve_authors([shared], affiliations("a", "b", "c"))
    assert isolated["b", 0].name == "Smith, Alex"
    assert isolated["b", 0].aliases == ()
