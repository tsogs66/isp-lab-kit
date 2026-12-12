"""Load topology.yaml (or .json) into the model."""
from __future__ import annotations

import json
from pathlib import Path

import yaml
from pydantic import ValidationError

from .model import Topology


class TopologyError(Exception):
    """File could not be read or does not match the schema."""


def load(path) -> Topology:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise TopologyError(f"cannot read {p}: {e}") from e
    try:
        data = json.loads(text) if p.suffix == ".json" else yaml.safe_load(text)
    except (yaml.YAMLError, json.JSONDecodeError) as e:
        raise TopologyError(f"{p}: not valid {'JSON' if p.suffix == '.json' else 'YAML'}: {e}") from e
    return from_dict(data, source=str(p))


def from_dict(data, source="<dict>") -> Topology:
    if not isinstance(data, dict):
        raise TopologyError(f"{source}: top level must be a mapping")
    try:
        return Topology.model_validate(data)
    except ValidationError as e:
        lines = []
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"])
            lines.append(f"  {loc}: {err['msg']}")
        raise TopologyError(f"{source}: schema errors:\n" + "\n".join(lines)) from e
