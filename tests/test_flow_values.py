# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Values of the type system at run time: type checks, text form, string templates, and the
mask of the texts of secrets."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from alyvix.flow import Secret, TypeMismatch, convert, masker, render, to_text

NOON = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "wanted", "result"),
    [
        (True, "boolean", True),
        (3, "integer", 3),
        (3, "float", 3.0),
        (250, "duration", 250.0),
        ("text", "string", "text"),
        (NOON, "datetime", NOON),
        (Secret("s"), "secret", Secret("s")),
        ([1, 2], "list<float>", [1.0, 2.0]),
        ({"a": 1}, "map<string,integer>", {"a": 1}),
        (None, "any", None),
        ({"deep": [1, "x"]}, "any", {"deep": [1, "x"]}),
        # A type variable and the types of later tasks take every value.
        ("anything", "T", "anything"),
        ([1, "x"], "list<T>", [1, "x"]),
        ({"x": 1, "y": 2}, "point", {"x": 1, "y": 2}),
    ],
)
def test_a_value_of_the_right_type_is_given_in_the_form_of_the_type(
    value: object, wanted: str, result: object
) -> None:
    converted = convert(value, wanted)
    assert converted == result
    assert type(converted) is type(result)


@pytest.mark.parametrize(
    ("value", "wanted"),
    [
        (1, "boolean"),
        (True, "integer"),
        (True, "float"),
        (1.5, "integer"),
        (10**400, "float"),
        (5, "string"),
        (None, "string"),
        ("2026-12-07T12:00:00Z", "datetime"),
        (NOON.replace(tzinfo=None), "datetime"),
        ("text", "secret"),
        (Secret("s"), "string"),
        (Secret("s"), "any"),
        ("not a list", "list<string>"),
        ([1, "two"], "list<integer>"),
        ({1: "x"}, "map<string,string>"),
        ({"a": "x"}, "map<string,integer>"),
    ],
)
def test_a_value_of_another_type_is_refused(value: object, wanted: str) -> None:
    with pytest.raises(TypeMismatch) as raised:
        convert(value, wanted)
    # The message names the type that was needed: of the value, or of the item that is wrong.
    assert f"where {wanted} is needed" in str(raised.value) or isinstance(value, list | dict)


def test_a_literal_date_and_a_literal_secret_are_texts() -> None:
    assert convert("2026-12-07T13:00:00+01:00", "datetime", literal=True) == NOON
    assert convert(["2026-12-07T12:00:00Z"], "list<datetime>", literal=True) == [NOON]
    assert convert("s", "secret", literal=True) == Secret("s")
    for text in ("yesterday", "2026-12-07T12:00:00"):
        with pytest.raises(TypeMismatch):
            convert(text, "datetime", literal=True)


def test_the_message_of_a_refusal_names_the_types_and_not_the_value() -> None:
    with pytest.raises(TypeMismatch) as raised:
        convert("hunter2", "integer")
    assert str(raised.value) == "a value of type string was given where integer is needed"


def test_a_secret_never_shows_its_text() -> None:
    hidden = Secret("hunter2")
    assert "hunter2" not in f"{hidden} {hidden!r} {[hidden]}"
    assert hidden.reveal() == "hunter2"
    assert hidden == Secret("hunter2")
    assert hidden != Secret("other")
    assert hidden != "hunter2"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("as it is", "as it is"),
        (True, "true"),
        (7, "7"),
        (2.0, "2.0"),
        (None, "null"),
        (["a", 1], '["a", 1]'),
        ({"é": NOON}, '{"é": "2026-12-07T12:00:00.000Z"}'),
        (NOON.astimezone(timezone(timedelta(hours=2))), "2026-12-07T12:00:00.000Z"),
    ],
)
def test_every_value_but_a_secret_has_a_text(value: object, text: str) -> None:
    assert to_text(value) == text


def test_a_secret_has_no_text() -> None:
    with pytest.raises(TypeMismatch):
        to_text([Secret("hunter2")])


def test_a_template_fills_its_places() -> None:
    values: dict[str, object] = {"user": "ada", "count": 2, "key": Secret("hunter2")}
    assert render("${user}: ${count}, ${user}", values.__getitem__) == "ada: 2, ada"
    # Not a place: a name that is not an identifier, a lone brace, and there is no escape.
    assert render("${ user } ${1x} {user} $${user} ${", values.__getitem__) == (
        "${ user } ${1x} {user} $ada ${"
    )
    assert render("no place", values.__getitem__) == "no place"
    assert render("Bearer ${key}", values.__getitem__) == Secret("Bearer hunter2")


def test_the_mask_hides_a_secret_in_any_case_and_as_a_url_writes_it() -> None:
    mask = masker(["P@ss w0rd!"])
    assert mask("typed P@ss w0rd! then p@SS W0RD! again") == "typed *** then *** again"
    assert mask("/login?pw=P%40ss%20w0rd%21") == "/login?pw=***"
    assert mask("pw=p%40ss+w0rd%21&next=1") == "pw=***&next=1"
    assert mask("nothing to hide") == "nothing to hide"


def test_the_mask_hides_a_secret_as_a_json_string_writes_it() -> None:
    hidden = 'Pä"ss\\wörd'
    mask = masker([hidden])
    for ensure_ascii in (True, False):
        body = json.dumps({"user": "ada", "password": hidden}, ensure_ascii=ensure_ascii)
        assert mask(body) == '{"user": "ada", "password": "***"}'
    # The letters of an escape may be written in either case.
    assert mask(r'"P\u00E4\"SS\\W\u00F6RD"') == '"***"'


def test_the_mask_takes_the_longest_secret_first() -> None:
    mask = masker(["word", "password1"])
    assert mask("my password1 is a word") == "my *** is a ***"


def test_a_secret_too_short_to_look_for_is_left_out_of_the_mask() -> None:
    # Hiding every "a" or every empty text would leave nothing readable.
    mask = masker(["", "a", "abc", "abcd"])
    assert mask("a cat, abc and abcd") == "a cat, abc and ***"
    assert masker([""])("") == ""
