"""Validate gold and prediction files against schema/*.schema.json."""

from __future__ import annotations

import json
from functools import lru_cache

from jsonschema import Draft202012Validator

from .paths import SCHEMA_DIR


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def errors(doc: dict, name: str = "gold") -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in sorted(validator(name).iter_errors(doc), key=lambda e: list(e.absolute_path))]


def check(doc: dict, name: str = "gold") -> None:
    errs = errors(doc, name)
    if errs:
        raise ValueError(f"{doc.get('id', '?')} does not match {name}.schema.json:\n  " + "\n  ".join(errs[:20]))
