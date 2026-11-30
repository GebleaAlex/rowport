"""Issue and note codes as sentences a person can act on.

The engine only produces codes, so the same result can be shown in any language. English and
Romanian ship here; a host application can pass its own catalogue.
"""

from __future__ import annotations

from .schema import Field

Catalogue = dict[str, str]

EN: Catalogue = {
    "required": "This field is required.",
    "required_if": "This field is required when {other} is filled in.",
    "required_if_value": "This field is required when {other} is {value}.",
    "invalid": "This value is not valid.",
    "not_an_integer": "Must be a whole number, like 42.",
    "not_a_number": "Must be a number, like 1234.5.",
    "not_a_boolean": "Must be yes or no.",
    "not_a_date": "Must be a date, like {example}.",
    "not_an_email": "Must be an e-mail address, like name@example.com.",
    "not_a_url": "Must be a web address starting with http:// or https://.",
    "not_a_choice": "Not one of the allowed values.",
    "not_a_choice_suggest": "Not one of the allowed values. Did you mean {suggestion}?",
    "too_short": "Must have at least {min_length} characters.",
    "too_long": "Must have at most {max_length} characters.",
    "pattern": "Does not have the expected format.",
    "pattern_example": "Does not have the expected format, like {example}.",
    "below_minimum": "Must be at least {minimum}.",
    "above_maximum": "Must be at most {maximum}.",
    "too_many_decimals": "Must have at most {scale} digits after the decimal point.",
    "duplicate": "Repeats the value from row {first_row}.",
    "duplicate_any": "Repeats a value from an earlier row.",
    "rule_compare": "Does not fit with {other}.",
    "rule_compare.<": "Must be less than {other}.",
    "rule_compare.<=": "Must not be more than {other}.",
    "rule_compare.>": "Must be more than {other}.",
    "rule_compare.>=": "Must not be less than {other}.",
    "rule_compare.==": "Must be the same as {other}.",
    "rule_compare.!=": "Must be different from {other}.",
    "note.decimal_separator": "{field}: the column mixes both styles; numbers were read with '{assumed}' as the decimal mark.",
    "note.ambiguous_numbers": "{field}: values like 1,234 could be a thousand or a fraction; read with '.' as the decimal mark.",
    "note.date_order": "{field}: the column mixes day-first and month-first dates; read as {assumed}.",
    "note.ambiguous_dates": "{field}: dates like 03/04/2024 could be March or April; read as day first.",
    "note.serial_dates": "{field}: the column holds bare numbers such as 45322; they were read as Excel dates.",
    "note.utc": "{field}: times written with a UTC offset were converted to UTC.",
    "day_first": "day first",
    "month_first": "month first",
}

RO: Catalogue = {
    "required": "Câmpul este obligatoriu.",
    "required_if": "Câmpul este obligatoriu când {other} este completat.",
    "required_if_value": "Câmpul este obligatoriu când {other} este {value}.",
    "invalid": "Valoarea nu este validă.",
    "not_an_integer": "Trebuie să fie un număr întreg, de exemplu 42.",
    "not_a_number": "Trebuie să fie un număr, de exemplu 1234,5.",
    "not_a_boolean": "Trebuie să fie da sau nu.",
    "not_a_date": "Trebuie să fie o dată, de exemplu {example}.",
    "not_an_email": "Trebuie să fie o adresă de e-mail, de exemplu nume@exemplu.ro.",
    "not_a_url": "Trebuie să fie o adresă web care începe cu http:// sau https://.",
    "not_a_choice": "Nu este una dintre valorile permise.",
    "not_a_choice_suggest": "Nu este una dintre valorile permise. Ați vrut să scrieți {suggestion}?",
    "too_short": "Trebuie să aibă cel puțin {min_length} caractere.",
    "too_long": "Trebuie să aibă cel mult {max_length} caractere.",
    "pattern": "Nu are formatul așteptat.",
    "pattern_example": "Nu are formatul așteptat, de exemplu {example}.",
    "below_minimum": "Trebuie să fie cel puțin {minimum}.",
    "above_maximum": "Trebuie să fie cel mult {maximum}.",
    "too_many_decimals": "Trebuie să aibă cel mult {scale} zecimale.",
    "duplicate": "Repetă valoarea de pe rândul {first_row}.",
    "duplicate_any": "Repetă o valoare de pe un rând anterior.",
    "rule_compare": "Nu se potrivește cu {other}.",
    "rule_compare.<": "Trebuie să fie mai mic decât {other}.",
    "rule_compare.<=": "Nu poate fi mai mare decât {other}.",
    "rule_compare.>": "Trebuie să fie mai mare decât {other}.",
    "rule_compare.>=": "Nu poate fi mai mic decât {other}.",
    "rule_compare.==": "Trebuie să fie la fel ca {other}.",
    "rule_compare.!=": "Trebuie să fie diferit de {other}.",
    "note.decimal_separator": "{field}: coloana amestecă ambele stiluri; numerele au fost citite cu '{assumed}' ca separator zecimal.",
    "note.ambiguous_numbers": "{field}: valori ca 1,234 pot fi o mie sau o fracție; au fost citite cu '.' ca separator zecimal.",
    "note.date_order": "{field}: coloana amestecă date cu ziua întâi și cu luna întâi; au fost citite cu {assumed}.",
    "note.ambiguous_dates": "{field}: date ca 03/04/2024 pot fi în martie sau în aprilie; au fost citite cu ziua întâi.",
    "note.serial_dates": "{field}: coloana conține numere simple, de exemplu 45322; au fost citite ca date Excel.",
    "note.utc": "{field}: orele scrise cu decalaj față de UTC au fost convertite în UTC.",
    "day_first": "ziua întâi",
    "month_first": "luna întâi",
}

CATALOGUES: dict[str, Catalogue] = {"en": EN, "ro": RO}


def catalogue(locale: str | None) -> Catalogue:
    """The catalogue for ``locale`` (``ro``, ``ro-RO``...), English when there is none."""
    if not locale:
        return EN
    return CATALOGUES.get(locale.lower().split("-")[0].split("_")[0], EN)


def describe(
    code: str,
    field: Field,
    *,
    detail: str | None = None,
    first_row_number: int = 2,
    labels: dict[str, str] | None = None,
    locale: str | None = None,
    messages: Catalogue | None = None,
) -> str:
    """The sentence for an issue ``code`` on ``field``. ``detail`` is the issue's detail column."""
    text = {**catalogue(locale), **(messages or {})}
    labels = labels or {}
    key = code
    values: dict[str, object] = {
        "min_length": field.min_length,
        "max_length": field.max_length,
        "minimum": field.minimum,
        "maximum": field.maximum,
        "scale": field.scale,
        "example": field.example or ("2024-12-31" if field.type in ("date", "datetime") else ""),
    }
    if code == "not_a_choice" and detail:
        named = {c.value: c.label for c in field.choices if c.label}
        key, values["suggestion"] = "not_a_choice_suggest", named.get(detail, detail)
    elif code == "pattern" and field.example:
        key = "pattern_example"
    elif code == "duplicate" and detail is None:
        key = "duplicate_any"
    elif code == "duplicate":
        values["first_row"] = int(detail or 0) + first_row_number
    elif code == "rule_compare" and detail and "|" in detail:
        op, other = detail.split("|", 1)
        key, values["other"] = f"rule_compare.{op}", labels.get(other, other)
    elif code == "required" and detail and "|" in detail:
        other, wanted = detail.split("|", 1)
        key, values["other"], values["value"] = "required_if_value", labels.get(other, other), wanted
    elif code == "required" and detail:
        key, values["other"] = "required_if", labels.get(detail, detail)
    template = text.get(key) or EN.get(key) or code
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template


def describe_note(
    code: str, field_label: str, assumed: str, *, locale: str | None = None, messages: Catalogue | None = None
) -> str:
    text = {**catalogue(locale), **(messages or {})}
    template = text.get(f"note.{code}") or EN.get(f"note.{code}") or code
    return template.format(field=field_label, assumed=text.get(assumed, assumed))
