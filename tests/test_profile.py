"""The Profile store: validation, defaults, previous values, LaTeX header."""

from __future__ import annotations

import pytest

from jobarr import profile, runs


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


JORDAN = {"full_name": "Jordan Avery", "email": "jordan.avery@example.com", "phone": "555-010-0199",
          "signoff": "Example University Computer Science",
          "links": ["https://example.com", "https://linkedin.com/in/jordan-avery",
                    "https://github.com/jordan-avery"]}

EXPECTED = r"""\begin{center}
  {\LARGE \textbf{Jordan Avery}} \\
  \small \href{https://example.com}{example.com} $|$ 555-010-0199 $|$
  \href{mailto:jordan.avery@example.com}{jordan.avery@example.com} $|$
  \href{https://linkedin.com/in/jordan-avery}{linkedin.com/in/jordan-avery} $|$
  \href{https://github.com/jordan-avery}{github.com/jordan-avery}
\end{center}"""


def refused(conn, data, field):
    with pytest.raises(profile.ProfileError) as e:
        profile.save(conn, data)
    assert e.value.field == field
    assert profile.get(conn) is None


def test_none_until_saved(conn):
    assert profile.get(conn) is None and not profile.is_complete(None)


def test_save_defaults_short_name(conn):
    new, prev = profile.save(conn, JORDAN)
    assert new["short_name"] == "Jordan" and prev is None
    assert profile.get(conn) == new and profile.is_complete(new)


def test_short_name_default_drops_punctuation(conn):
    assert profile.save(conn, {**JORDAN, "full_name": "J.R. Avery"})[0]["short_name"] == "JR"


def test_save_returns_previous(conn):
    profile.save(conn, JORDAN)
    new, prev = profile.save(conn, {**JORDAN, "phone": ""})
    assert prev["phone"] == "555-010-0199" and new["phone"] == ""


def test_empty_links_are_dropped(conn):
    assert profile.save(conn, {**JORDAN, "links": ["", "https://example.com", " "]})[0]["links"] == [
        "https://example.com"]


def test_header_matches_the_fixture_shape():
    assert profile.render_header({**JORDAN, "short_name": "Jordan"}) == EXPECTED


def test_header_without_links_or_phone():
    p = {**JORDAN, "short_name": "Jordan", "phone": "", "links": []}
    assert profile.render_header(p) == (
        "\\begin{center}\n  {\\LARGE \\textbf{Jordan Avery}} \\\\\n"
        "  \\small \\href{mailto:jordan.avery@example.com}{jordan.avery@example.com}\n\\end{center}")


def test_header_phone_without_links():
    p = {**JORDAN, "short_name": "Jordan", "links": []}
    lines = profile.render_header(p).split("\n")
    assert lines[2] == "  \\small 555-010-0199 $|$"
    assert lines[3] == "  \\href{mailto:jordan.avery@example.com}{jordan.avery@example.com}"


def test_escape():
    assert profile.tex_escape("A&B_c 50% #1 {x}") == r"A\&B\_c 50\% \#1 \{x\}"
    assert profile.tex_escape("a~b^c$") == r"a\textasciitilde{}b\textasciicircum{}c\$"


def test_escape_backslash_does_not_escape_its_own_braces():
    assert profile.tex_escape("a\\b") == r"a\textbackslash{}b"


def test_special_characters_in_name_and_signoff_are_escaped_in_the_header():
    p = {**JORDAN, "short_name": "Jordan", "full_name": "Jo & Al_x 100%", "phone": "", "links": []}
    h = profile.render_header(p)
    assert r"\textbf{Jo \& Al\_x 100\%}" in h


def test_email_text_is_escaped_but_href_is_not():
    p = {**JORDAN, "short_name": "Jordan", "email": "j_a@example.com", "phone": "", "links": []}
    assert r"\href{mailto:j_a@example.com}{j\_a@example.com}" in profile.render_header(p)


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "https://x.com/a b", "https://x.com/%7e", "ftp://x",
                                 "https://x.com/" + "a" * 120])
def test_bad_link_is_refused(conn, bad):
    refused(conn, {**JORDAN, "links": [bad]}, "links")


@pytest.mark.parametrize("bad", ["a@b@c.com", "no-at.com", "a b@c.com", "a}@c.com", "a\\@c.com",
                                 "a%@c.com", "a#@c.com", "a~@c.com", "é@c.com", "a@" + "b" * 120, ""])
def test_bad_email_is_refused(conn, bad):
    refused(conn, {**JORDAN, "email": bad}, "email")


@pytest.mark.parametrize("field", ["full_name", "signoff"])
@pytest.mark.parametrize("bad", ["two\nlines", "tab\there", "x" * 81])
def test_bad_name_or_signoff_is_refused(conn, field, bad):
    refused(conn, {**JORDAN, field: bad}, field)


def test_empty_name_is_refused(conn):
    refused(conn, {**JORDAN, "full_name": ""}, "full_name")


def test_empty_signoff_is_allowed(conn):
    assert profile.save(conn, {**JORDAN, "signoff": ""})[0]["signoff"] == ""


@pytest.mark.parametrize("bad", ["Jo rdan", "Jo-rdan", "x" * 21])
def test_bad_short_name_is_refused(conn, bad):
    refused(conn, {**JORDAN, "short_name": bad}, "short_name")


@pytest.mark.parametrize("bad", ["555-0100;", "call me", "1" * 31])
def test_bad_phone_is_refused(conn, bad):
    refused(conn, {**JORDAN, "phone": bad}, "phone")


def test_four_links_refused(conn):
    refused(conn, {**JORDAN, "links": ["https://example.com/%d" % i for i in range(4)]}, "links")


def test_failed_save_keeps_the_old_profile(conn):
    good, _ = profile.save(conn, JORDAN)
    with pytest.raises(profile.ProfileError):
        profile.save(conn, {**JORDAN, "email": "bad"})
    assert profile.get(conn) == good


def test_is_complete_needs_three_fields():
    assert not profile.is_complete({"full_name": "A", "short_name": "A", "email": ""})
    assert profile.is_complete({"full_name": "A", "short_name": "A", "email": "a@b.c"})


def test_link_text():
    assert profile.link_text("https://example.com/") == "example.com"
    assert profile.link_text("http://github.com/jordan-avery") == "github.com/jordan-avery"


def test_footer_path_is_in_the_resume_dir(cfg):
    from jobarr import resume_store
    assert profile.footer_path(cfg) == resume_store.resume_dir(cfg) / "footer.png"


@pytest.mark.parametrize("field", ["full_name", "signoff"])
@pytest.mark.parametrize("bad", ["a\x00b", "a\x0bb", "a\x0cb", "a b", "a b"])
def test_control_characters_are_refused(conn, field, bad):
    refused(conn, {**JORDAN, field: bad}, field)


def test_ordinary_spaces_stay_allowed(conn):
    assert profile.save(conn, {**JORDAN, "full_name": "Jordan  Q Avery"})[0]["full_name"] == "Jordan  Q Avery"


def test_escape_maps_bar_and_angle_brackets():
    assert profile.tex_escape("a|b<c>d") == r"a\textbar{}b\textless{}c\textgreater{}d"
    assert r"\textbf{A\textbar{}B}" in profile.render_header(
        {**JORDAN, "short_name": "Jordan", "full_name": "A|B", "phone": "", "links": []})


@pytest.mark.parametrize("typed", [
    "+15550100199", "15550100199", "5550100199", "(555) 010-0199", "555.010.0199",
    "555 010 0199", "+1 (555) 010-0199", "  555-010-0199  ",
])
def test_format_phone_north_american(typed):
    assert profile.format_phone(typed) == "555-010-0199"


@pytest.mark.parametrize("typed", [
    "", "010-0199", "+44 20 7946 0958", "25550100199", "+155501001991", "555-010-0199 x12", "+1 555 010",
])
def test_format_phone_left_alone(typed):
    assert profile.format_phone(typed) == typed.strip()


def test_save_stores_and_returns_formatted_phone(conn):
    new, _ = profile.save(conn, {**JORDAN, "phone": "+15550100199"})
    assert new["phone"] == "555-010-0199" and profile.get(conn)["phone"] == "555-010-0199"
    _, prev = profile.save(conn, {**JORDAN, "phone": "(555) 010-0199"})
    assert prev["phone"] == "555-010-0199"


def test_validate_stores_nothing(conn):
    assert profile.validate(JORDAN)["short_name"] == "Jordan"
    assert profile.get(conn) is None
    with pytest.raises(profile.ProfileError) as e:
        profile.validate({**JORDAN, "email": "nope"})
    assert e.value.field == "email"


# ------------------------------------------------- application form details (all optional)
FORM = {"city": "Toronto", "state": "ON", "country": "Canada", "postal_code": "M5V 2T6",
        "school": "Example University", "degree": "BSc Computer Science", "school_start": "Sep 2022", "grad_date": "May 2026",
        "major": "Computer Science", "education_level": "Bachelor's", "gpa": "3.8 / 4.0",
        "start_date": "May 2027", "hear_about": "LinkedIn",
        "work_auth_ca": "yes", "sponsorship_ca": "no", "work_auth_us": "no", "sponsorship_us": "yes",
        "eeo_default": "decline"}
COMMON = {"current_employer": "Acme Co", "current_title": "Developer", "salary_expectation": "$25/hr",
          "years_experience": "3", "notice_period": "2 weeks", "pronouns": "they/them",
          "onsite_ok": "Yes", "relocate": "No", "previously_employed": "", "age_18": "Yes",
          "non_compete": "No", "ai_policy_ack": "Yes", "consent_ack": "No"}


def test_form_details_round_trip(conn):
    new, _ = profile.save(conn, {**JORDAN, **FORM})
    assert {k: new[k] for k in FORM} == FORM
    assert {k: profile.get(conn)[k] for k in FORM} == FORM


def test_form_details_default_blank_and_are_never_required(conn):
    new, _ = profile.save(conn, JORDAN)
    assert all(new[k] == "" for k in profile.FORM_FIELDS)
    assert profile.is_complete(new)


def test_a_profile_saved_before_the_form_details_still_reads(conn):
    import json
    from jobarr import settings
    old = {"full_name": "Jordan Avery", "short_name": "Jordan", "email": "j@example.com",
           "phone": "", "signoff": "", "links": []}
    settings.ensure_table(conn)
    settings.set_value(conn, profile.KEY, json.dumps(old))
    got = profile.get(conn)
    assert got["city"] == "" and got["eeo_default"] == "" and got["work_auth_us"] == ""
    assert profile.is_complete(got)
    # and the old shape re-validates, so a later save needs nothing new
    assert profile.validate(old)["country"] == ""


def test_form_details_are_trimmed_and_yes_no_is_case_insensitive():
    v = profile.validate({**JORDAN, "city": "  Ottawa ", "work_auth_ca": "Yes", "eeo_default": None})
    assert v["city"] == "Ottawa" and v["work_auth_ca"] == "yes" and v["eeo_default"] == ""


@pytest.mark.parametrize("field,value", [
    ("work_auth_ca", "maybe"), ("sponsorship_ca", "y"), ("work_auth_us", "true"),
    ("sponsorship_us", 1), ("eeo_default", "yes"), ("eeo_default", "male"),
    ("city", "x" * 61), ("postal_code", "x" * 13), ("school", "a\nb"), ("grad_date", ["May"]), ("school_start", "x" * 31), ("school_start", ["Sep"]),
    ("major", "x" * 101), ("education_level", "x" * 61), ("gpa", "x" * 21),
    ("start_date", "x" * 41), ("hear_about", "a\nb"),
])
def test_bad_form_details_are_refused_with_the_field(conn, field, value):
    refused(conn, {**JORDAN, field: value}, field)


def test_common_questions_round_trip_and_default_blank(conn):
    new, _ = profile.save(conn, {**JORDAN, **COMMON})
    assert {k: profile.get(conn)[k] for k in COMMON} == COMMON == {k: new[k] for k in COMMON}
    assert all(k in profile.FORM_FIELDS for k in COMMON)
    assert profile.validate({**JORDAN, "relocate": " yes "})["relocate"] == "Yes"
    assert profile.validate(JORDAN)["consent_ack"] == ""


@pytest.mark.parametrize("field,value", [
    ("onsite_ok", "maybe"), ("relocate", "y"), ("age_18", 1), ("consent_ack", "true"),
    ("current_employer", "x" * 101), ("current_title", "a\nb"), ("salary_expectation", "x" * 101),
    ("years_experience", "x" * 21), ("notice_period", "x" * 61), ("pronouns", "x" * 41),
])
def test_bad_common_questions_are_refused_with_the_field(conn, field, value):
    refused(conn, {**JORDAN, field: value}, field)
