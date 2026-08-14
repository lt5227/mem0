from __future__ import annotations

import json


def test_configure_self_hosted_backend(tmp_path):
    from configure_backend import configure

    path = tmp_path / "settings.json"
    settings = configure(
        mode="self-hosted",
        api_url="http://127.0.0.1:8888/",
        user_id="lilei",
        sensitive_policy="reject",
        path=path,
    )
    assert settings["mode"] == "self-hosted"
    assert settings["api_url"] == "http://127.0.0.1:8888"
    assert settings["user_id"] == "lilei"
    assert settings["native_memory_sync"] is True
    assert json.loads(path.read_text()) == settings


def test_configure_preserves_other_known_settings(tmp_path):
    from configure_backend import configure

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"search_limit": 25, "unknown": "ignored"}))
    settings = configure(mode="platform", path=path)
    assert settings["search_limit"] == 25
    assert "unknown" not in settings
