"""Manifest loading, builtin registries, and deterministic campaign planning."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .db import Ledger, utc_now
from .hashing import sha256_json, short_id


@dataclass(frozen=True)
class FrameworkRecipe:
    release_id: str
    framework_key: str
    version_label: str
    resolved_digest: str
    supported_packs: list[str]
    supported_targets: list[str]
    install_cmd: list[str] = field(default_factory=list)
    build_cmd: list[str] = field(default_factory=list)
    launch_cmd: list[str] = field(default_factory=list)
    conformance: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "release_id": self.release_id,
            "framework_key": self.framework_key,
            "version_label": self.version_label,
            "resolved_digest": self.resolved_digest,
            "supported_packs": self.supported_packs,
            "supported_targets": self.supported_targets,
            "install_cmd": self.install_cmd,
            "build_cmd": self.build_cmd,
            "launch_cmd": self.launch_cmd,
            "conformance": self.conformance,
            "notes": self.notes,
        }

    def recipe_digest(self) -> str:
        return sha256_json(self.to_dict())


@dataclass(frozen=True)
class ModelConfig:
    model_config_id: str
    provider: str
    requested_model_id: str
    supplied_revision: str | None = None
    is_alias: bool = False
    observed_at: str = ""
    is_fixture: bool = False
    max_tokens: int = 8192
    temperature: float | None = 0.0
    reasoning_effort: str | None = None
    price_per_1m_input_usd: float | None = None
    price_per_1m_output_usd: float | None = None
    price_per_1m_cache_read_usd: float | None = None
    api_base_url: str | None = None
    api_key_env: str | None = None
    fixture_behavior: str | None = None

    def settings_dict(self) -> dict[str, Any]:
        return {
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "reasoning_effort": self.reasoning_effort,
            "price_per_1m_input_usd": self.price_per_1m_input_usd,
            "price_per_1m_output_usd": self.price_per_1m_output_usd,
            "price_per_1m_cache_read_usd": self.price_per_1m_cache_read_usd,
            "api_base_url": self.api_base_url,
            "api_key_env": self.api_key_env,
            "fixture_behavior": self.fixture_behavior,
        }

    def config_digest(self) -> str:
        return sha256_json(
            {
                "provider": self.provider,
                "requested_model_id": self.requested_model_id,
                "supplied_revision": self.supplied_revision,
                "is_alias": self.is_alias,
                "is_fixture": self.is_fixture,
                "settings": self.settings_dict(),
            }
        )


@dataclass(frozen=True)
class HarnessConfig:
    harness_config_id: str
    harness_kind: str  # raw | pi | pi-autoresearch | fixture
    harness_version: str
    extension_version: str | None = None
    tool_access: str = "none"  # none | workspace | workspace+autoresearch
    max_iterations: int = 1
    max_wall_seconds: int = 300
    max_spend_usd: float = 5.0
    extra: dict[str, Any] = field(default_factory=dict)

    def settings_dict(self) -> dict[str, Any]:
        return {
            "max_iterations": self.max_iterations,
            "max_wall_seconds": self.max_wall_seconds,
            "max_spend_usd": self.max_spend_usd,
            "extra": self.extra,
        }

    def config_digest(self) -> str:
        return sha256_json(
            {
                "harness_kind": self.harness_kind,
                "harness_version": self.harness_version,
                "extension_version": self.extension_version,
                "tool_access": self.tool_access,
                "settings": self.settings_dict(),
            }
        )


def builtin_frameworks() -> list[FrameworkRecipe]:
    """Built-in framework releases including first-class 'none' and multiple pinned revisions."""
    return [
        FrameworkRecipe(
            release_id="none@platform-py3",
            framework_key="none",
            version_label="platform-py3",
            resolved_digest="sha256:platform-stdlib-python3",
            supported_packs=["room-list-micro"],
            supported_targets=["darwin-arm64", "linux-x86_64", "linux-arm64"],
            launch_cmd=["python3", "room_list.py"],
            conformance={
                "required_files": ["room_list.py"],
                "forbidden_imports": ["expo", "exact", "truss"],
                "dependency_policy": "stdlib-only",
            },
            notes="Plain Python 3 platform SDK control (framework=none).",
        ),
        FrameworkRecipe(
            release_id="none@web-vanilla",
            framework_key="none",
            version_label="web-vanilla",
            resolved_digest="sha256:web-platform-vanilla-es2022",
            supported_packs=["room-list-web"],
            supported_targets=["darwin-arm64", "linux-x86_64", "linux-arm64"],
            conformance={
                "required_files": ["index.html"],
                "forbidden_packages": ["@expo/exact", "expo-exact"],
                "dependency_policy": "web-platform-only",
            },
            notes="Plain browser platform APIs control for Room List Web (framework=none).",
        ),
        FrameworkRecipe(
            release_id="micro-af@0.1.0",
            framework_key="micro-af",
            version_label="0.1.0",
            resolved_digest="sha256:micro-af-0.1.0-pinned",
            supported_packs=["room-list-micro"],
            supported_targets=["darwin-arm64", "linux-x86_64", "linux-arm64"],
            launch_cmd=["python3", "room_list.py"],
            conformance={
                "required_files": ["room_list.py", "af_manifest.json"],
                "required_manifest_key": {"framework": "micro-af", "version": "0.1.0"},
                "dependency_policy": "pinned-framework",
            },
            notes="Pinned micro-af v0.1.0 stack for functional pack matrix comparisons.",
        ),
        FrameworkRecipe(
            release_id="micro-af@0.2.0",
            framework_key="micro-af",
            version_label="0.2.0",
            resolved_digest="sha256:micro-af-0.2.0-pinned",
            supported_packs=["room-list-micro"],
            supported_targets=["darwin-arm64", "linux-x86_64", "linux-arm64"],
            launch_cmd=["python3", "room_list.py"],
            conformance={
                "required_files": ["room_list.py", "af_manifest.json"],
                "required_manifest_key": {"framework": "micro-af", "version": "0.2.0"},
                "dependency_policy": "pinned-framework",
            },
            notes="Pinned micro-af v0.2.0 stack coexisting concurrently with 0.1.0.",
        ),
        FrameworkRecipe(
            release_id="expo-exact@0.1.0",
            framework_key="expo-exact",
            version_label="0.1.0",
            resolved_digest="git:expo/exact@pinned-0.1.0",
            supported_packs=["room-list-web"],
            supported_targets=["darwin-arm64", "linux-x86_64", "linux-arm64"],
            install_cmd=["pnpm", "install", "--frozen-lockfile"],
            build_cmd=["pnpm", "build"],
            conformance={
                "required_files": ["package.json"],
                "required_packages": ["exact"],
                "dependency_policy": "pinned-expo-exact",
            },
            notes="Pinned Expo Exact web stack (requires Node/pnpm + Playwright for Room List Web).",
        ),
    ]


def builtin_models() -> list[ModelConfig]:
    today = utc_now()[:10]
    return [
        ModelConfig(
            model_config_id="fixture-oracle",
            provider="fixture",
            requested_model_id="fixture/oracle-pass",
            supplied_revision="v1",
            is_alias=False,
            observed_at=today,
            is_fixture=True,
            price_per_1m_input_usd=0.0,
            price_per_1m_output_usd=0.0,
            fixture_behavior="pass",
        ),
        ModelConfig(
            model_config_id="fixture-m3-migration-bug",
            provider="fixture",
            requested_model_id="fixture/m3-migration-bug",
            supplied_revision="v1",
            is_alias=False,
            observed_at=today,
            is_fixture=True,
            price_per_1m_input_usd=0.0,
            price_per_1m_output_usd=0.0,
            fixture_behavior="m3_migration_bug",
        ),
        ModelConfig(
            model_config_id="fixture-malformed",
            provider="fixture",
            requested_model_id="fixture/malformed-raw",
            supplied_revision="v1",
            is_alias=False,
            observed_at=today,
            is_fixture=True,
            price_per_1m_input_usd=0.0,
            price_per_1m_output_usd=0.0,
            fixture_behavior="malformed",
        ),
        ModelConfig(
            model_config_id="fixture-challenger",
            provider="fixture",
            requested_model_id="fixture/challenger-v2",
            supplied_revision="v2",
            is_alias=False,
            observed_at=today,
            is_fixture=True,
            price_per_1m_input_usd=1.5,
            price_per_1m_output_usd=6.0,
            fixture_behavior="pass_costly",
        ),
        ModelConfig(
            model_config_id="anthropic-claude-sonnet",
            provider="anthropic",
            requested_model_id="claude-sonnet-4-5",
            supplied_revision=None,
            is_alias=True,
            observed_at=today,
            is_fixture=False,
            price_per_1m_input_usd=3.0,
            price_per_1m_output_usd=15.0,
            price_per_1m_cache_read_usd=0.3,
            api_base_url="https://api.anthropic.com",
            api_key_env="ANTHROPIC_API_KEY",
        ),
        ModelConfig(
            model_config_id="openai-gpt-4o",
            provider="openai",
            requested_model_id="gpt-4o",
            supplied_revision=None,
            is_alias=True,
            observed_at=today,
            is_fixture=False,
            price_per_1m_input_usd=2.5,
            price_per_1m_output_usd=10.0,
            api_base_url="https://api.openai.com",
            api_key_env="OPENAI_API_KEY",
        ),
        ModelConfig(
            model_config_id="google-gemini-2.5-pro",
            provider="google",
            requested_model_id="gemini-2.5-pro",
            supplied_revision=None,
            is_alias=True,
            observed_at=today,
            is_fixture=False,
            price_per_1m_input_usd=1.25,
            price_per_1m_output_usd=10.0,
            api_base_url="https://generativelanguage.googleapis.com",
            api_key_env="GEMINI_API_KEY",
        ),
    ]


def builtin_harnesses() -> list[HarnessConfig]:
    return [
        HarnessConfig(
            harness_config_id="raw@v1",
            harness_kind="raw",
            harness_version="af-raw-1.0",
            extension_version=None,
            tool_access="none",
            max_iterations=1,
            max_wall_seconds=120,
            max_spend_usd=2.0,
        ),
        HarnessConfig(
            harness_config_id="pi@default",
            harness_kind="pi",
            harness_version="pi-cli-detected",
            extension_version=None,
            tool_access="workspace",
            max_iterations=1,
            max_wall_seconds=300,
            max_spend_usd=5.0,
        ),
        HarnessConfig(
            harness_config_id="pi-autoresearch@v2",
            harness_kind="pi-autoresearch",
            harness_version="pi-cli-detected",
            extension_version="pi-autoresearch@pinned-v2",
            tool_access="workspace+autoresearch",
            max_iterations=8,
            max_wall_seconds=600,
            max_spend_usd=5.0,
            extra={"tie_policy": "keep_first", "plateau_limit": 3},
        ),
        HarnessConfig(
            harness_config_id="fixture-raw@v1",
            harness_kind="raw",
            harness_version="af-raw-1.0",
            extension_version=None,
            tool_access="none",
            max_iterations=1,
            max_wall_seconds=60,
            max_spend_usd=1.0,
        ),
        HarnessConfig(
            harness_config_id="fixture-pi@v1",
            harness_kind="pi",
            harness_version="pi-fixture-1.0",
            extension_version=None,
            tool_access="workspace",
            max_iterations=1,
            max_wall_seconds=60,
            max_spend_usd=1.0,
        ),
        HarnessConfig(
            harness_config_id="fixture-autoresearch@v2",
            harness_kind="pi-autoresearch",
            harness_version="pi-fixture-1.0",
            extension_version="pi-autoresearch@pinned-v2",
            tool_access="workspace+autoresearch",
            max_iterations=4,
            max_wall_seconds=60,
            max_spend_usd=1.0,
            extra={"tie_policy": "keep_first", "plateau_limit": 2},
        ),
    ]


def sync_builtins_to_ledger(ledger: Ledger) -> None:
    for fw in builtin_frameworks():
        ledger.register_framework_release(
            release_id=fw.release_id,
            framework_key=fw.framework_key,
            version_label=fw.version_label,
            resolved_digest=fw.resolved_digest,
            recipe_digest=fw.recipe_digest(),
            supported_packs=fw.supported_packs,
            supported_targets=fw.supported_targets,
            recipe=fw.to_dict(),
        )
    for m in builtin_models():
        ledger.register_model_config(
            model_config_id=m.model_config_id,
            provider=m.provider,
            requested_model_id=m.requested_model_id,
            supplied_revision=m.supplied_revision,
            is_alias=m.is_alias,
            observed_at=m.observed_at,
            is_fixture=m.is_fixture,
            settings=m.settings_dict(),
            config_digest=m.config_digest(),
        )
    for h in builtin_harnesses():
        ledger.register_harness_config(
            harness_config_id=h.harness_config_id,
            harness_kind=h.harness_kind,
            harness_version=h.harness_version,
            extension_version=h.extension_version,
            tool_access=h.tool_access,
            settings=h.settings_dict(),
            config_digest=h.config_digest(),
        )


def register_from_manifest(ledger: Ledger, manifest_path: Path) -> dict[str, int]:
    """Register framework releases, model configs, and harness configs from a JSON manifest without schema changes."""
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    counts = {"frameworks": 0, "models": 0, "harnesses": 0}
    today = utc_now()[:10]
    for item in data.get("frameworks", []):
        fw = FrameworkRecipe(
            release_id=item["release_id"],
            framework_key=item["framework_key"],
            version_label=item["version_label"],
            resolved_digest=item["resolved_digest"],
            supported_packs=item.get("supported_packs", ["room-list-micro"]),
            supported_targets=item.get("supported_targets", ["darwin-arm64", "linux-x86_64", "linux-arm64"]),
            install_cmd=item.get("install_cmd", []),
            build_cmd=item.get("build_cmd", []),
            launch_cmd=item.get("launch_cmd", []),
            conformance=item.get("conformance", {}),
            notes=item.get("notes", ""),
        )
        ledger.register_framework_release(
            release_id=fw.release_id,
            framework_key=fw.framework_key,
            version_label=fw.version_label,
            resolved_digest=fw.resolved_digest,
            recipe_digest=fw.recipe_digest(),
            supported_packs=fw.supported_packs,
            supported_targets=fw.supported_targets,
            recipe=fw.to_dict(),
        )
        counts["frameworks"] += 1

    for item in data.get("models", []):
        m = ModelConfig(
            model_config_id=item["model_config_id"],
            provider=item["provider"],
            requested_model_id=item["requested_model_id"],
            supplied_revision=item.get("supplied_revision"),
            is_alias=bool(item.get("is_alias", False)),
            observed_at=item.get("observed_at", today),
            is_fixture=bool(item.get("is_fixture", item["provider"] == "fixture")),
            max_tokens=int(item.get("max_tokens", 8192)),
            temperature=None if item.get("temperature") is None else float(item["temperature"]),
            reasoning_effort=item.get("reasoning_effort"),
            price_per_1m_input_usd=item.get("price_per_1m_input_usd"),
            price_per_1m_output_usd=item.get("price_per_1m_output_usd"),
            price_per_1m_cache_read_usd=item.get("price_per_1m_cache_read_usd"),
            api_base_url=item.get("api_base_url"),
            api_key_env=item.get("api_key_env"),
            fixture_behavior=item.get("fixture_behavior"),
        )
        ledger.register_model_config(
            model_config_id=m.model_config_id,
            provider=m.provider,
            requested_model_id=m.requested_model_id,
            supplied_revision=m.supplied_revision,
            is_alias=m.is_alias,
            observed_at=m.observed_at,
            is_fixture=m.is_fixture,
            settings=m.settings_dict(),
            config_digest=m.config_digest(),
        )
        counts["models"] += 1

    for item in data.get("harnesses", []):
        h = HarnessConfig(
            harness_config_id=item["harness_config_id"],
            harness_kind=item["harness_kind"],
            harness_version=item.get("harness_version", "custom-1.0"),
            extension_version=item.get("extension_version"),
            tool_access=item.get("tool_access", "none" if item["harness_kind"] == "raw" else "workspace"),
            max_iterations=int(item.get("max_iterations", 1)),
            max_wall_seconds=int(item.get("max_wall_seconds", 300)),
            max_spend_usd=float(item.get("max_spend_usd", 5.0)),
            extra=item.get("extra", {}),
        )
        ledger.register_harness_config(
            harness_config_id=h.harness_config_id,
            harness_kind=h.harness_kind,
            harness_version=h.harness_version,
            extension_version=h.extension_version,
            tool_access=h.tool_access,
            settings=h.settings_dict(),
            config_digest=h.config_digest(),
        )
        counts["harnesses"] += 1

    return counts


def deterministic_trial_id(
    campaign_id: str,
    plan_digest: str,
    pack_id: str,
    framework_release_id: str,
    model_config_id: str,
    harness_config_id: str,
    strategy: str,
    seed: int,
    repeat_index: int,
    parent_checkpoint_id: str | None = None,
) -> str:
    return short_id(
        "trial",
        {
            "campaign_id": campaign_id,
            "plan_digest": plan_digest,
            "pack_id": pack_id,
            "framework_release_id": framework_release_id,
            "model_config_id": model_config_id,
            "harness_config_id": harness_config_id,
            "strategy": strategy,
            "seed": seed,
            "repeat_index": repeat_index,
            "parent_checkpoint_id": parent_checkpoint_id,
        },
        length=14,
    )
