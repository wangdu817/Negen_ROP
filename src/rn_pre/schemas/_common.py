"""Shared validation and JSON handling for the versioned protocols."""

import hashlib
import json
import math
import os
import tempfile
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from numbers import Integral, Real
from pathlib import Path
from types import MappingProxyType

SCHEMA_VERSION = "1.0.0"
VOLUMETRIC_RATE_UNIT = "kmol/(m³·s)"


def check_version(version):
    if version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version {version!r}; expected {SCHEMA_VERSION}")


def nonempty(value, field_name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a nonempty string")


def number(value, field_name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number")
    return float(value)


def positive_integer(value, field_name):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return int(value)


def unique(values, field_name):
    if len(set(values)) != len(values):
        raise ValueError(f"{field_name} must be unique")


def freeze_json(value):
    """Copy JSON metadata recursively and expose immutable containers."""
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("JSON object keys must be strings")
        return MappingProxyType({key: freeze_json(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(freeze_json(item) for item in value)
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Integral):
        return int(value)
    return number(value, "JSON value")


def freeze_object(value, field_name):
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be an object")
    return freeze_json(value)


def json_default(value):
    if is_dataclass(value):
        payload = {}
        for item in fields(value):
            data = getattr(value, item.name)
            if not item.metadata.get("omit_empty") or data:
                payload[item.name] = data
        extra_fields = getattr(value, "_extra_json_fields", None)
        if extra_fields is not None:
            payload.update(extra_fields())
        return payload
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def to_payload(document):
    return json.loads(json.dumps(document, default=json_default, allow_nan=False))


def content_hash(document):
    canonical = json.dumps(
        document, default=json_default, allow_nan=False, ensure_ascii=False,
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON object key {key!r}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"{value} is not valid JSON")


def parse_json(document):
    return json.loads(document, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant)


def read_json(path):
    with Path(path).open(encoding="utf-8") as stream:
        result = parse_json(stream.read())
    if not isinstance(result, dict):
        raise ValueError("Document must be a JSON object")
    return result


def write_json(document, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(document, default=json_default, allow_nan=False,
                                    ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
