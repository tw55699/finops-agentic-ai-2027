from __future__ import annotations

import pytest

from shared.routing import load_routing_config


def test_load_routing_config_valid_yaml(tmp_path) -> None:
    cfg_file = tmp_path / "model_routing.yaml"
    cfg_file.write_text(
        """
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks:
      - gemini-3.1-flash-lite-preview
    temperature: 0.0
    max_output_tokens: 512
""",
        encoding="utf-8",
    )

    loaded = load_routing_config(cfg_file)

    assert loaded["roles"]["fast_extract"]["primary_model"] == "gemini-3.5-flash-lite"
    assert loaded["roles"]["fast_extract"]["fallbacks"] == ["gemini-3.1-flash-lite-preview"]


def test_load_routing_config_missing_file_raises(tmp_path) -> None:
    missing = tmp_path / "does_not_exist.yaml"

    with pytest.raises(FileNotFoundError):
        load_routing_config(missing)


def test_load_routing_config_non_mapping_raises(tmp_path) -> None:
    bad_file = tmp_path / "list_root.yaml"
    bad_file.write_text("- item1\n- item2\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_routing_config(bad_file)