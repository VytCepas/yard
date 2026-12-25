"""This repository's own descriptor passes the schema it ships (yard#1203)."""

from __future__ import annotations

from pathlib import Path

import jsonschema
import yaml

from project_init.schema import load_descriptor_schema

REPO = Path(__file__).resolve().parents[3]


def test_own_descriptor_is_named_yard_and_valid():
    config = yaml.safe_load((REPO / ".agents" / "config.yaml").read_text(encoding="utf-8"))
    jsonschema.validate(config, load_descriptor_schema())
    assert config["project"]["name"] == "yard"
    assert "project-init" in config["project"]["description"], "the old name stays findable"
