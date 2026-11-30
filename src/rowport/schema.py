"""The target of an import: which fields the host application wants, and what makes a value valid.

A schema is plain data. It can be written in Python or loaded from JSON, so an application in any
language can describe its import and send the description to a rowport server.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

FIELD_TYPES = ("string", "integer", "number", "decimal", "boolean", "date", "datetime", "email", "url", "choice")
RULE_TYPES = ("compare", "unique_together", "required_if")
COMPARE_OPS = ("<", "<=", ">", ">=", "==", "!=")
_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SchemaError(ValueError):
    """The schema itself is wrong (not the imported data)."""


@dataclass(frozen=True, slots=True)
class Choice:
    """One allowed value of a ``choice`` field.

    ``value`` is what the host application receives. ``label`` and ``aliases`` are other spellings
    that people type and that should be read as this value.
    """

    value: str
    label: str | None = None
    aliases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.value, str) or not self.value.strip():
            raise SchemaError(f"a choice value must be non-empty text, got {self.value!r}")
        if self.label is not None and not isinstance(self.label, str):
            raise SchemaError(f"choice {self.value!r}: 'label' must be text")
        object.__setattr__(self, "aliases", _texts(self.aliases, f"choice {self.value!r}: 'aliases'"))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"value": self.value}
        if self.label is not None:
            out["label"] = self.label
        if self.aliases:
            out["aliases"] = list(self.aliases)
        return out

    @classmethod
    def from_any(cls, raw: Any) -> Choice:
        if isinstance(raw, Choice):
            return raw
        if isinstance(raw, str):
            return cls(value=raw)
        if isinstance(raw, dict) and isinstance(raw.get("value"), str):
            unknown = set(raw) - {"value", "label", "aliases"}
            if unknown:
                raise SchemaError(f"choice {raw['value']!r}: unknown keys {sorted(unknown)}")
            return cls(value=raw["value"], label=raw.get("label"), aliases=raw.get("aliases") or ())
        raise SchemaError(f"a choice must be a string or an object with a 'value', got {raw!r}")


@dataclass(frozen=True, slots=True)
class Field:
    """One column the host application wants.

    Only ``key`` is required. Everything else narrows what counts as a valid value.

    ``decimal_separator`` and ``day_first`` are overrides. When they are left as ``None`` rowport
    reads the convention from the column itself and says which one it assumed.
    """

    key: str
    label: str | None = None
    type: str = "string"
    required: bool = False
    unique: bool = False
    description: str | None = None
    example: str | None = None
    aliases: tuple[str, ...] = ()
    default: str | None = None
    # string
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    case: str | None = None  # "upper" | "lower"
    # integer, number, decimal, date, datetime (ISO strings for the last two)
    minimum: str | float | int | None = None
    maximum: str | float | int | None = None
    # number, decimal
    decimal_separator: str | None = None  # "." | ","
    scale: int | None = None  # decimal: the most digits allowed after the point
    percent: bool = False  # accept "12%" and read it as 0.12
    # date, datetime
    formats: tuple[str, ...] = ()
    day_first: bool | None = None
    # choice
    choices: tuple[Choice, ...] = ()

    def __post_init__(self) -> None:
        # lists are the natural thing to write; tuples keep the field hashable and immutable
        where = f"field {self.key!r}"
        object.__setattr__(self, "aliases", _texts(self.aliases, f"{where}: 'aliases'"))
        object.__setattr__(self, "formats", _texts(self.formats, f"{where}: 'formats'"))
        if isinstance(self.choices, (str, bytes)) or not _is_sequence(self.choices):
            raise SchemaError(f"{where}: 'choices' must be a list")
        object.__setattr__(self, "choices", tuple(Choice.from_any(c) for c in self.choices or ()))
        if self.default == "":
            object.__setattr__(self, "default", None)

    @property
    def title(self) -> str:
        return self.label or self.key

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "type": self.type}
        defaults = Field(key=self.key)
        for name in self.__slots__:
            if name in ("key", "type"):
                continue
            value = getattr(self, name)
            if value == getattr(defaults, name):
                continue
            if name == "choices":
                out[name] = [c.to_dict() for c in value]
            elif isinstance(value, tuple):
                out[name] = list(value)
            else:
                out[name] = value
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Field:
        if not isinstance(raw, dict):
            raise SchemaError(f"a field must be an object, got {raw!r}")
        unknown = set(raw) - set(cls.__slots__)
        if unknown:
            raise SchemaError(f"field {raw.get('key')!r}: unknown keys {sorted(unknown)}")
        if "key" not in raw:
            raise SchemaError("a field needs a 'key'")
        data = {name: value for name, value in raw.items() if value is not None or name in ("default",)}
        return cls(**data)


@dataclass(frozen=True, slots=True)
class Rule:
    """A check that looks at more than one field of a row, or at more than one row.

    * ``compare``: ``left op right`` must hold when both are filled in, e.g. end >= start.
    * ``unique_together``: the combination of ``fields`` must not repeat.
    * ``required_if``: ``left`` is required when ``right`` equals ``value``
      (or, with no ``value``, when ``right`` is filled in).
    """

    type: str
    left: str | None = None
    op: str | None = None
    right: str | None = None
    fields: tuple[str, ...] = ()
    value: str | None = None

    def __post_init__(self) -> None:
        for name in ("type", "left", "op", "right"):
            given = getattr(self, name)
            if given is not None and not isinstance(given, str):
                raise SchemaError(f"rule: '{name}' must be text, got {given!r}")
        object.__setattr__(self, "fields", _texts(self.fields, "rule: 'fields'"))
        if isinstance(self.value, bool):
            object.__setattr__(self, "value", "true" if self.value else "false")
        elif isinstance(self.value, (int, float)):
            object.__setattr__(self, "value", str(self.value))
        elif self.value is not None and not isinstance(self.value, str):
            raise SchemaError(f"rule: 'value' must be text or a number, got {self.value!r}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        for name in ("left", "op", "right", "value"):
            if getattr(self, name) is not None:
                out[name] = getattr(self, name)
        if self.fields:
            out["fields"] = list(self.fields)
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Rule:
        if not isinstance(raw, dict):
            raise SchemaError(f"a rule must be an object, got {raw!r}")
        unknown = set(raw) - set(cls.__slots__)
        if unknown:
            raise SchemaError(f"rule: unknown keys {sorted(unknown)}")
        if "type" not in raw:
            raise SchemaError("a rule needs a 'type'")
        return cls(**{name: value for name, value in raw.items() if value is not None})


@dataclass(frozen=True, slots=True)
class Schema:
    """What an import must produce: an ordered list of fields, plus rules across fields."""

    fields: tuple[Field, ...]
    name: str | None = None
    rules: tuple[Rule, ...] = ()
    _by_key: dict[str, Field] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __init__(
        self,
        fields: tuple[Field, ...] | list[Field],
        name: str | None = None,
        rules: tuple[Rule, ...] | list[Rule] = (),
    ) -> None:
        if isinstance(fields, (str, bytes)) or not _is_sequence(fields) or not _is_sequence(rules):
            raise SchemaError("a schema's 'fields' and 'rules' must be lists")
        if name is not None and not isinstance(name, str):
            raise SchemaError(f"a schema's 'name' must be text, got {name!r}")
        for item in fields:
            if not isinstance(item, Field):
                raise SchemaError(f"a schema's fields must be Field objects, got {item!r}")
        for rule in rules:
            if not isinstance(rule, Rule):
                raise SchemaError(f"a schema's rules must be Rule objects, got {rule!r}")
        object.__setattr__(self, "fields", tuple(fields))
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "rules", tuple(rules))
        object.__setattr__(self, "_by_key", {f.key: f for f in self.fields})
        self._check()

    # -- access ---------------------------------------------------------------------------------

    @property
    def keys(self) -> list[str]:
        return [f.key for f in self.fields]

    def __getitem__(self, key: str) -> Field:
        return self._by_key[key]

    def __contains__(self, key: object) -> bool:
        return key in self._by_key

    # -- serialisation --------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.name is not None:
            out["name"] = self.name
        out["fields"] = [f.to_dict() for f in self.fields]
        if self.rules:
            out["rules"] = [r.to_dict() for r in self.rules]
        return out

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Schema:
        if not isinstance(raw, dict) or not isinstance(raw.get("fields"), list):
            raise SchemaError("a schema must be an object with a 'fields' list")
        unknown = set(raw) - {"name", "fields", "rules"}
        if unknown:
            raise SchemaError(f"schema: unknown keys {sorted(unknown)}")
        rules = raw.get("rules") or []
        if not isinstance(rules, list):
            raise SchemaError("a schema's 'rules' must be a list")
        return cls(
            fields=[Field.from_dict(f) for f in raw["fields"]],
            name=raw.get("name"),
            rules=[Rule.from_dict(r) for r in rules],
        )

    @classmethod
    def from_json(cls, text: str) -> Schema:
        try:
            return cls.from_dict(json.loads(text))
        except json.JSONDecodeError as exc:
            raise SchemaError(f"the schema is not valid JSON: {exc}") from exc

    @classmethod
    def load(cls, path: str | Path) -> Schema:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    # -- checks ---------------------------------------------------------------------------------

    def _check(self) -> None:
        if not self.fields:
            raise SchemaError("a schema needs at least one field")
        seen: set[str] = set()
        for f in self.fields:
            if not isinstance(f.key, str) or not _KEY.match(f.key):
                raise SchemaError(
                    f"field key {f.key!r} must be letters, digits and underscores, not starting with a digit"
                )
            if f.key.startswith("__"):
                raise SchemaError(f"field key {f.key!r}: keys starting with two underscores are reserved")
            if f.key in seen:
                raise SchemaError(f"field key {f.key!r} is used twice")
            seen.add(f.key)
            _check_field(f)
        for r in self.rules:
            _check_rule(r, self)


def _check_field(f: Field) -> None:
    where = f"field {f.key!r}"
    for name in ("label", "type", "description", "example", "default", "pattern", "case", "decimal_separator"):
        given = getattr(f, name)
        if given is not None and not isinstance(given, str):
            raise SchemaError(f"{where}: '{name}' must be text, got {given!r}")
    for name in ("required", "unique", "percent"):
        if not isinstance(getattr(f, name), bool):
            raise SchemaError(f"{where}: '{name}' must be true or false, got {getattr(f, name)!r}")
    if f.day_first is not None and not isinstance(f.day_first, bool):
        raise SchemaError(f"{where}: 'day_first' must be true or false, got {f.day_first!r}")
    for name in ("min_length", "max_length", "scale"):
        given = getattr(f, name)
        if given is not None and (isinstance(given, bool) or not isinstance(given, int) or given < 0):
            raise SchemaError(f"{where}: '{name}' must be a non-negative whole number, got {given!r}")
    if f.type not in FIELD_TYPES:
        raise SchemaError(f"{where}: unknown type {f.type!r}; use one of {', '.join(FIELD_TYPES)}")
    if f.type == "choice":
        if not f.choices:
            raise SchemaError(f"{where}: a choice field needs 'choices'")
        values = [c.value for c in f.choices]
        if len(set(values)) != len(values):
            raise SchemaError(f"{where}: a choice value is listed twice")
    elif f.choices:
        raise SchemaError(f"{where}: 'choices' only applies to type 'choice'")
    if f.pattern is not None and not _pattern_compiles(f.pattern):
        raise SchemaError(f"{where}: 'pattern' is not a valid regular expression")
    if f.case not in (None, "upper", "lower"):
        raise SchemaError(f"{where}: 'case' must be 'upper' or 'lower'")
    if f.decimal_separator not in (None, ".", ","):
        raise SchemaError(f"{where}: 'decimal_separator' must be '.' or ','")
    if f.scale is not None and f.type != "decimal":
        raise SchemaError(f"{where}: 'scale' only applies to type 'decimal'")
    if f.percent and f.type not in ("number", "decimal"):
        raise SchemaError(f"{where}: 'percent' only applies to types 'number' and 'decimal'")
    if (f.minimum is not None or f.maximum is not None) and f.type not in (
        "integer",
        "number",
        "decimal",
        "date",
        "datetime",
    ):
        raise SchemaError(f"{where}: 'minimum' and 'maximum' apply to numbers and dates only")
    for name in ("minimum", "maximum"):
        bound = getattr(f, name)
        if bound is not None and not _bound_parses(f.type, bound):
            kind = "an ISO date such as 2024-12-31" if f.type in ("date", "datetime") else "a number"
            raise SchemaError(f"{where}: '{name}' must be {kind}, got {bound!r}")
    if f.formats and f.type not in ("date", "datetime"):
        raise SchemaError(f"{where}: 'formats' only applies to types 'date' and 'datetime'")


def _is_sequence(value: Any) -> bool:
    return isinstance(value, (list, tuple))


def _texts(value: Any, where: str) -> tuple[str, ...]:
    """A list of texts as a tuple; a lone string is a mistake, not a list of its letters."""
    if value is None:
        return ()
    if not _is_sequence(value) or not all(isinstance(item, str) for item in value):
        raise SchemaError(f"{where} must be a list of texts, got {value!r}")
    return tuple(value)


def _bound_parses(type_: str, bound: Any) -> bool:
    if isinstance(bound, bool):
        return False
    try:
        if type_ == "date":
            return isinstance(bound, str) and bool(date.fromisoformat(bound))
        if type_ == "datetime":
            return isinstance(bound, str) and bool(datetime.fromisoformat(bound))
        return isinstance(bound, (int, float, str)) and Decimal(str(bound)).is_finite() and abs(float(bound)) < 1e300
    except (ValueError, ArithmeticError):
        return False


def _pattern_compiles(pattern: str) -> bool:
    """Whether the engine can run ``pattern``.

    Patterns run in Polars' regex engine (linear time, knows ``\\p{L}``); the few it cannot
    express, such as back-references, run in Python's. Either one accepting it is enough.
    """
    import polars as pl

    try:
        pl.Series([""]).str.contains(f"^(?:{pattern})$")
        return True
    except Exception:
        pass
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _check_rule(r: Rule, schema: Schema) -> None:
    if r.type not in RULE_TYPES:
        raise SchemaError(f"rule: unknown type {r.type!r}; use one of {', '.join(RULE_TYPES)}")
    if r.type == "unique_together":
        if len(r.fields) < 2:
            raise SchemaError("rule unique_together: needs at least two 'fields'")
        names = list(r.fields)
    elif r.type == "compare":
        if r.op not in COMPARE_OPS:
            raise SchemaError(f"rule compare: 'op' must be one of {', '.join(COMPARE_OPS)}")
        if not r.left or not r.right:
            raise SchemaError("rule compare: needs 'left' and 'right'")
        names = [r.left, r.right]
    else:
        if not r.left or not r.right:
            raise SchemaError("rule required_if: needs 'left' (the field that becomes required) and 'right'")
        names = [r.left, r.right]
    for name in names:
        if name not in schema:
            raise SchemaError(f"rule {r.type}: there is no field {name!r}")
    if r.type == "required_if" and r.value is not None:
        from .engine import parse_one  # the engine imports this module, hence here

        if parse_one(schema[names[1]], r.value) is None:
            raise SchemaError(f"rule required_if: {r.value!r} is not a valid value for {r.right!r}")
    if r.type == "compare":
        kinds = {_family(schema[n].type) for n in names}
        if len(kinds) != 1:
            raise SchemaError(f"rule compare: {r.left!r} and {r.right!r} are different kinds of value")


def _family(type_: str) -> str:
    if type_ in ("integer", "number", "decimal"):
        return "number"
    if type_ in ("date", "datetime"):
        return "date"
    return type_
