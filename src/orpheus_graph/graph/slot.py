"""Slots: named, typed pieces of information a conversation collects.

A slot is declared once; tool schemas, validation, normalisation, prompt hints and
UI editors are all generated from that declaration.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from orpheus_graph.types import Correction, SlotType, as_tuple

# Aliases: the shorthand constructors below are named like builtins, so annotations inside the
# class must not use the bare names.
_Str = str
_Int = int
_Float = float
_Bool = bool

SLOT_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
ID_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

_TRUE = {"true", "yes", "y", "yeah", "yep", "1", "t"}
_FALSE = {"false", "no", "n", "nope", "0", "f"}


@dataclass(frozen=True)
class Slot:
    """A typed slot. Build one directly or with ``Slot.int(...)``, ``Slot.enum(...)`` and so on."""

    name: _Str
    type: SlotType = SlotType.STR
    description: _Str = ""
    choices: tuple[_Str, ...] = ()
    min: _Int | _Float | None = None
    max: _Int | _Float | None = None
    normalizer: _Str | None = None
    validators: tuple[_Str, ...] = ()
    rejection_message: _Str | None = None
    min_confidence: _Float | None = None
    sensitive: _Bool = False
    sticky: _Bool = True
    on_correction: Correction = Correction.UPDATE
    default: Any = None
    inputs: tuple[_Str, ...] = ()  # derived slots (reserved)
    function: _Str | None = None  # derived slots (reserved)

    def __init__(
        self,
        name: _Str,
        type: SlotType | _Str = SlotType.STR,
        description: _Str = "",
        choices: Iterable[_Str] | None = None,
        min: _Int | _Float | None = None,
        max: _Int | _Float | None = None,
        normalizer: _Str | None = None,
        validators: Iterable[_Str] | None = None,
        rejection_message: _Str | None = None,
        min_confidence: _Float | None = None,
        sensitive: _Bool = False,
        sticky: _Bool = True,
        on_correction: Correction | _Str = Correction.UPDATE,
        default: Any = None,
        inputs: Iterable[_Str] | None = None,
        function: _Str | None = None,
    ) -> None:
        values: dict[_Str, Any] = {
            "name": name,
            "type": SlotType(type),
            "description": description,
            "choices": as_tuple(choices),
            "min": min,
            "max": max,
            "normalizer": normalizer,
            "validators": as_tuple(validators),
            "rejection_message": rejection_message,
            "min_confidence": min_confidence,
            "sensitive": sensitive,
            "sticky": sticky,
            "on_correction": Correction(on_correction),
            "default": default,
            "inputs": as_tuple(inputs),
            "function": function,
        }
        for key, value in values.items():
            object.__setattr__(self, key, value)

    # -- shorthand constructors -----------------------------------------------------------

    @classmethod
    def bool(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.BOOL, **kw)

    @classmethod
    def int(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.INT, **kw)

    @classmethod
    def float(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.FLOAT, **kw)

    @classmethod
    def str(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.STR, **kw)

    @classmethod
    def enum(cls, name: _Str, choices: Iterable[_Str], **kw: Any) -> Slot:
        return cls(name, SlotType.ENUM, choices=choices, **kw)

    @classmethod
    def date(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.DATE, **kw)

    @classmethod
    def time(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.TIME, **kw)

    @classmethod
    def duration(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.DURATION, **kw)

    @classmethod
    def phone(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.PHONE, **kw)

    @classmethod
    def list(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.LIST, **kw)

    @classmethod
    def json(cls, name: _Str, **kw: Any) -> Slot:
        return cls(name, SlotType.JSON, **kw)

    @classmethod
    def derived(cls, name: _Str, inputs: Iterable[_Str], function: _Str, **kw: Any) -> Slot:
        """A value computed from other slots. Reserved: declaring one is an error in 0.1."""
        kw.setdefault("type", SlotType.STR)
        return cls(name, inputs=inputs, function=function, **kw)

    # -- derived facts --------------------------------------------------------------------

    @property
    def normalizer_name(self) -> _Str:
        """The registered normaliser that applies: the declared one, else the type's own."""
        return self.normalizer or f"to_{self.type.value}"

    @property
    def is_derived(self) -> _Bool:
        return self.function is not None

    def describe(self) -> _Str:
        """One line for the model: what this slot holds and its allowed values."""
        parts = [self.type.value]
        if self.choices:
            parts.append("one of " + ", ".join(self.choices))
        if self.min is not None or self.max is not None:
            lo = "" if self.min is None else _Str(self.min)
            hi = "" if self.max is None else _Str(self.max)
            parts.append(f"range {lo}..{hi}")
        text = ", ".join(parts)
        return f"{self.description} ({text})" if self.description else text


# ---- built-in normalisers: raw -> value, raise ValueError when it cannot be understood ---


def to_bool(raw: Any) -> _Bool:
    if isinstance(raw, _Bool):
        return raw
    if isinstance(raw, _Int | _Float) and raw in (0, 1):
        return _Bool(raw)
    if isinstance(raw, _Str):
        word = raw.strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
    raise ValueError("must be true or false")


def to_int(raw: Any) -> _Int:
    if isinstance(raw, _Bool):
        raise ValueError("must be a whole number")
    if isinstance(raw, _Int):
        return raw
    if isinstance(raw, _Float) and raw.is_integer():
        return _Int(raw)
    if isinstance(raw, _Str):
        try:
            number = _Float(raw.strip())
        except ValueError:
            raise ValueError("must be a whole number") from None
        if number.is_integer():
            return _Int(number)
    raise ValueError("must be a whole number")


def to_float(raw: Any) -> _Float:
    if isinstance(raw, _Bool):
        raise ValueError("must be a number")
    if isinstance(raw, _Int | _Float):
        return _Float(raw)
    if isinstance(raw, _Str):
        try:
            return _Float(raw.strip())
        except ValueError:
            pass
    raise ValueError("must be a number")


def to_str(raw: Any) -> _Str:
    if isinstance(raw, _Str):
        return raw.strip()
    if isinstance(raw, _Int | _Float) and not isinstance(raw, _Bool):
        return _Str(raw)
    raise ValueError("must be text")


def to_enum(raw: Any) -> _Str:
    if isinstance(raw, _Str):
        return raw.strip()
    raise ValueError("must be text")


def to_date(raw: Any) -> _Str:
    if isinstance(raw, _dt.datetime):
        return raw.date().isoformat()
    if isinstance(raw, _dt.date):
        return raw.isoformat()
    if isinstance(raw, _Str):
        try:
            return _dt.date.fromisoformat(raw.strip()).isoformat()
        except ValueError:
            pass
    raise ValueError("must be a date written YYYY-MM-DD")


def to_time(raw: Any) -> _Str:
    if isinstance(raw, _dt.time):
        return raw.strftime("%H:%M")
    if isinstance(raw, _Str):
        try:
            return _dt.time.fromisoformat(raw.strip()).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError("must be a time written HH:MM")


def to_duration(raw: Any) -> _Float:
    value = to_float(raw)
    if value < 0:
        raise ValueError("must not be negative")
    return value


def to_phone(raw: Any) -> _Str:
    if isinstance(raw, _Str):
        cleaned = re.sub(r"[\s\-().]", "", raw)
        if re.fullmatch(r"\+?\d{7,15}", cleaned):
            return cleaned
    raise ValueError("must be a phone number of 7 to 15 digits")


def to_list(raw: Any) -> list[Any]:
    if isinstance(raw, list | tuple):
        return list(raw)
    if isinstance(raw, _Str) and raw.strip().startswith("["):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            return parsed
    raise ValueError("must be a list")


def to_json(raw: Any) -> Any:
    try:
        json.dumps(raw)
    except (TypeError, ValueError):
        raise ValueError("must be JSON-compatible") from None
    return raw


BUILTIN_NORMALIZERS = {
    "to_bool": to_bool,
    "to_int": to_int,
    "to_float": to_float,
    "to_str": to_str,
    "to_enum": to_enum,
    "to_date": to_date,
    "to_time": to_time,
    "to_duration": to_duration,
    "to_phone": to_phone,
    "to_list": to_list,
    "to_json": to_json,
}


def check_builtin(slot: Slot, value: Any) -> Any:
    """Apply the checks every slot gets from its own declaration: choices, range, length.

    Returns the (possibly canonicalised) value; raises ``ValueError`` with a plain sentence.
    """
    if slot.choices and slot.type in (SlotType.ENUM, SlotType.STR):
        for choice in slot.choices:
            if _Str(value).lower() == choice.lower():
                return choice
        raise ValueError("must be one of " + ", ".join(slot.choices))
    if slot.type in (SlotType.INT, SlotType.FLOAT, SlotType.DURATION):
        if slot.min is not None and value < slot.min:
            raise ValueError(_range_message(slot, "at least", slot.min))
        if slot.max is not None and value > slot.max:
            raise ValueError(_range_message(slot, "at most", slot.max))
    elif slot.type in (SlotType.STR, SlotType.PHONE):
        if slot.min is not None and len(value) < slot.min:
            raise ValueError(f"must have at least {slot.min} characters")
        if slot.max is not None and len(value) > slot.max:
            raise ValueError(f"must have at most {slot.max} characters")
    return value


def _range_message(slot: Slot, word: _Str, bound: _Int | _Float) -> _Str:
    if slot.min is not None and slot.max is not None:
        return f"must be between {slot.min} and {slot.max}"
    return f"must be {word} {bound}"
