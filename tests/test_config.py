import os

from airss.config import ConfigError, load_config


def _clear_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("AIRSS_"):
            monkeypatch.delenv(key, raising=False)


def test_missing_data_dir_names_the_variable(monkeypatch):
    _clear_env(monkeypatch)
    try:
        load_config([])
    except ConfigError as exc:
        message = str(exc)
        assert "AIRSS_DATA_DIR" in message
        assert "--data-dir" in message
    else:
        raise AssertionError("缺少数据目录时应当抛 ConfigError")


def test_port_out_of_range_names_the_parameter(monkeypatch):
    _clear_env(monkeypatch)
    try:
        load_config(["--data-dir", "./data", "--port", "99999"])
    except ConfigError as exc:
        assert "AIRSS_PORT" in str(exc)
    else:
        raise AssertionError("端口越界时应当抛 ConfigError")


def test_cli_overrides_env(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("AIRSS_DATA_DIR", "./from-env")
    monkeypatch.setenv("AIRSS_PORT", "7000")

    cfg = load_config(["--port", "9000"])

    assert cfg.port == 9000
    assert cfg.data_dir.name == "from-env"


def test_boolean_flag_accepts_common_spellings(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("AIRSS_DATA_DIR", "./data")

    for raw, expected in [("1", True), ("false", False), ("On", True), ("no", False)]:
        monkeypatch.setenv("AIRSS_COOKIE_SECURE", raw)
        assert load_config([]).cookie_secure is expected


def test_boolean_flag_rejects_garbage(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("AIRSS_DATA_DIR", "./data")
    monkeypatch.setenv("AIRSS_COOKIE_SECURE", "maybe")

    try:
        load_config([])
    except ConfigError as exc:
        assert "AIRSS_COOKIE_SECURE" in str(exc)
    else:
        raise AssertionError("非法布尔值应当抛 ConfigError")
