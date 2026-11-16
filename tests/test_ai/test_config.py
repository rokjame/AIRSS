"""配置加密、掩码回显、降级路径。"""

from __future__ import annotations

from pathlib import Path

import pytest

from airss.ai import config as ai_config
from airss.ai.crypto import SecretBox, mask_secret
from airss.store import Database


@pytest.fixture
def box(tmp_path: Path) -> SecretBox:
    return SecretBox(tmp_path / "secret.key")


def test_mask_hides_middle() -> None:
    assert mask_secret("") == ""
    assert mask_secret("short") == "****"
    masked = mask_secret("sk-abcdefghijklmnop")
    assert masked.startswith("sk-a")
    assert masked.endswith("mnop")
    assert "defghijkl" not in masked


@pytest.mark.asyncio
async def test_key_is_encrypted_in_database(db: Database, box: SecretBox) -> None:
    """库文件可能被复制走。明文密钥不该出现在里面。"""
    cfg = ai_config.AiConfig(
        base_url="https://api.example.com/v1",
        api_key="sk-super-secret-value",
        models=ai_config.ModelSettings(default="gpt-4o-mini"),
    )
    await ai_config.save(db, box, cfg)

    row = await db.fetch_one("SELECT value FROM settings WHERE key = ?", ("ai_config",))
    assert row is not None
    assert "sk-super-secret-value" not in str(row["value"])

    loaded = await ai_config.load(db, box)
    assert loaded.api_key == "sk-super-secret-value"


@pytest.mark.asyncio
async def test_public_dict_masks_key(db: Database, box: SecretBox) -> None:
    cfg = ai_config.AiConfig(api_key="sk-1234567890abcdef")
    data = cfg.public_dict()
    assert data["api_key_set"] is True
    assert "1234567890" not in str(data["api_key"])


@pytest.mark.asyncio
async def test_masked_key_is_not_saved_back(db: Database, box: SecretBox) -> None:
    """前端把掩码原样提交回来时，不能把真密钥覆盖成星号。"""
    box2 = SecretBox(box.path)
    original = ai_config.AiConfig(api_key="sk-real-key-value-1234", base_url="https://x/v1")
    await ai_config.save(db, box2, original)

    masked = str(original.public_dict()["api_key"])
    # 重新从盘上读，模拟新进程
    fresh = SecretBox(box.path)
    loaded = await ai_config.load(db, fresh)
    updated = loaded.with_updates({"api_key": masked, "monthly_budget_micros": 500})

    assert updated.api_key == "sk-real-key-value-1234"
    assert updated.monthly_budget_micros == 500


@pytest.mark.asyncio
async def test_clear_api_key(db: Database, box: SecretBox) -> None:
    cfg = ai_config.AiConfig(api_key="sk-x", base_url="https://x/v1")
    cleared = cfg.with_updates({"clear_api_key": True})
    assert cleared.api_key == ""


@pytest.mark.asyncio
async def test_unconfigured_by_default(db: Database, box: SecretBox) -> None:
    cfg = await ai_config.load(db, box)
    assert cfg.configured is False
    assert cfg.api_key == ""


def test_configured_requires_base_url_and_model() -> None:
    assert ai_config.AiConfig(base_url="https://x/v1").configured is False
    assert ai_config.AiConfig(models=ai_config.ModelSettings(default="m")).configured is False
    assert (
        ai_config.AiConfig(
            base_url="https://x/v1", models=ai_config.ModelSettings(default="m")
        ).configured
        is True
    )


def test_embedding_model_does_not_fall_back_to_default() -> None:
    """拿对话模型算向量必然失败，不如明确空着让上层判断。"""
    models = ai_config.ModelSettings(default="gpt-4o-mini")
    assert models.for_feature("summary") == "gpt-4o-mini"
    assert models.for_feature("embedding") == ""


def test_anthropic_cannot_support_embeddings() -> None:
    cfg = ai_config.AiConfig(
        provider=ai_config.PROVIDER_ANTHROPIC,
        base_url="https://api.anthropic.com",
        models=ai_config.ModelSettings(default="claude-3-5-sonnet", embedding="x"),
    )
    assert cfg.supports_embeddings is False


def test_unknown_provider_falls_back() -> None:
    cfg = ai_config.AiConfig(provider=ai_config.PROVIDER_OPENAI)
    assert cfg.with_updates({"provider": "no-such-thing"}).provider == ai_config.PROVIDER_OPENAI


def test_bad_json_does_not_crash(box: SecretBox) -> None:
    """手改数据库把 JSON 改坏了，不该让整个应用起不来。"""
    cfg = ai_config._from_json("{not json", box)
    assert cfg.configured is False


@pytest.mark.asyncio
async def test_secret_box_persists_across_instances(tmp_path: Path, db: Database) -> None:
    path = tmp_path / "secret.key"
    first = SecretBox(path)
    encrypted = first.encrypt("hello")
    assert SecretBox(path).decrypt(encrypted) == "hello"


@pytest.mark.asyncio
async def test_lost_key_degrades_instead_of_crashing(tmp_path: Path, db: Database) -> None:
    """主密钥丢了最合理的表现是「AI 未配置」，不是每个请求 500。"""
    path = tmp_path / "secret.key"
    box = SecretBox(path)
    cfg = ai_config.AiConfig(
        base_url="https://x/v1",
        api_key="sk-lost",
        models=ai_config.ModelSettings(default="m"),
    )
    await ai_config.save(db, box, cfg)

    path.unlink()  # 换了一把新钥匙
    reloaded = await ai_config.load(db, SecretBox(path))
    assert reloaded.api_key == ""
    # 地址与模型还在，只是密钥读不出来
    assert reloaded.base_url == "https://x/v1"
