"""Model providers: direct stdlib HTTP clients (OpenAI, Anthropic, Google) + deterministic offline fixture provider."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .packs.room_list_micro import reference_source


@dataclass
class ProviderResponse:
    text: str
    actual_provider: str
    returned_model_id: str | None
    request_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    metering_source: str
    derived_usd: float | None
    unknown_cost: bool
    stop_reason: str
    error: str | None = None


def compute_cost_usd(
    settings: dict[str, Any],
    input_tokens: int | None,
    output_tokens: int | None,
    cache_read_tokens: int | None = None,
) -> tuple[float | None, bool]:
    p_in = settings.get("price_per_1m_input_usd")
    p_out = settings.get("price_per_1m_output_usd")
    if p_in is None or p_out is None or input_tokens is None or output_tokens is None:
        return None, True
    p_cache = settings.get("price_per_1m_cache_read_usd") or 0.0
    usd = (
        (input_tokens / 1_000_000.0) * float(p_in)
        + (output_tokens / 1_000_000.0) * float(p_out)
        + ((cache_read_tokens or 0) / 1_000_000.0) * float(p_cache)
    )
    return round(usd, 6), False


def call_provider(
    model_row: dict[str, Any],
    prompt: str,
    milestone_id: str,
    framework_key: str,
    framework_version: str,
    timeout_seconds: float = 90.0,
) -> ProviderResponse:
    provider = model_row["provider"]
    settings = json.loads(model_row["settings_json"])
    if provider == "fixture":
        return _call_fixture(model_row, settings, milestone_id, framework_key, framework_version)
    if provider == "openai":
        return _call_openai(model_row, settings, prompt, timeout_seconds)
    if provider == "anthropic":
        return _call_anthropic(model_row, settings, prompt, timeout_seconds)
    if provider == "google":
        return _call_google(model_row, settings, prompt, timeout_seconds)
    raise ValueError(f"Unsupported provider: {provider}")


def _call_fixture(
    model_row: dict[str, Any],
    settings: dict[str, Any],
    milestone_id: str,
    framework_key: str,
    framework_version: str,
) -> ProviderResponse:
    behavior = settings.get("fixture_behavior") or "pass"
    if behavior == "malformed":
        return ProviderResponse(
            text="Here is my plan: I forgot to include any fenced file blocks!",
            actual_provider="fixture",
            returned_model_id=model_row["requested_model_id"],
            request_id=f"fixture-req-{milestone_id}-{int(time.time()*1000)}",
            input_tokens=420,
            output_tokens=64,
            cache_read_tokens=0,
            cache_write_tokens=0,
            metering_source="fixture",
            derived_usd=0.0,
            unknown_cost=False,
            stop_reason="end_turn",
        )

    bug_mode = "m3_migration_bug" if (behavior == "m3_migration_bug" and milestone_id == "M3") else None
    code = reference_source(milestone_id, bug_mode=bug_mode)

    blocks = [f"```file:room_list.py\n{code}\n```"]
    if framework_key != "none":
        manifest = json.dumps({"framework": framework_key, "version": framework_version}, indent=2)
        blocks.append(f"```file:af_manifest.json\n{manifest}\n```")

    in_tok = 900 if behavior != "pass_costly" else 2400
    out_tok = 700 if behavior != "pass_costly" else 1800
    usd, unknown = compute_cost_usd(settings, in_tok, out_tok, 0)
    return ProviderResponse(
        text="\n\n".join(blocks),
        actual_provider="fixture",
        returned_model_id=model_row["requested_model_id"],
        request_id=f"fixture-req-{milestone_id}-{int(time.time()*1000)}",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=0,
        cache_write_tokens=0,
        metering_source="fixture",
        derived_usd=usd,
        unknown_cost=unknown,
        stop_reason="end_turn",
    )


def _call_openai(model_row: dict[str, Any], settings: dict[str, Any], prompt: str, timeout: float) -> ProviderResponse:
    key_env = settings.get("api_key_env") or "OPENAI_API_KEY"
    api_key = os.environ.get(key_env)
    if not api_key:
        return ProviderResponse(
            text="",
            actual_provider="openai",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="missing_credentials",
            error=f"Environment variable {key_env} is not set",
        )
    base = (settings.get("api_base_url") or "https://api.openai.com").rstrip("/")
    url = f"{base}/v1/chat/completions"
    payload = {
        "model": model_row["requested_model_id"],
        "temperature": settings.get("temperature", 0.0),
        "max_tokens": settings.get("max_tokens", 4096),
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            req_id = resp.headers.get("x-request-id")
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        stop = "context_limit" if "context_length" in err_body.lower() else f"http_{exc.code}"
        return ProviderResponse(
            text="",
            actual_provider="openai",
            returned_model_id=None,
            request_id=exc.headers.get("x-request-id") if exc.headers else None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason=stop,
            error=err_body,
        )
    except Exception as exc:
        return ProviderResponse(
            text="",
            actual_provider="openai",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="network_error",
            error=str(exc),
        )

    usage = body.get("usage") or {}
    in_tok = usage.get("prompt_tokens")
    out_tok = usage.get("completion_tokens")
    cache_read = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    usd, unknown = compute_cost_usd(settings, in_tok, out_tok, cache_read)
    choice = (body.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    return ProviderResponse(
        text=text,
        actual_provider="openai",
        returned_model_id=body.get("model"),
        request_id=req_id or body.get("id"),
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=None,
        metering_source="provider_response",
        derived_usd=usd,
        unknown_cost=unknown,
        stop_reason=choice.get("finish_reason") or "stop",
    )


def _call_anthropic(model_row: dict[str, Any], settings: dict[str, Any], prompt: str, timeout: float) -> ProviderResponse:
    key_env = settings.get("api_key_env") or "ANTHROPIC_API_KEY"
    api_key = os.environ.get(key_env)
    if not api_key:
        return ProviderResponse(
            text="",
            actual_provider="anthropic",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="missing_credentials",
            error=f"Environment variable {key_env} is not set",
        )
    base = (settings.get("api_base_url") or "https://api.anthropic.com").rstrip("/")
    url = f"{base}/v1/messages"
    payload: dict[str, Any] = {
        "model": model_row["requested_model_id"],
        "max_tokens": settings.get("max_tokens", 4096),
        "messages": [{"role": "user", "content": prompt}],
    }
    if settings.get("temperature") is not None:
        payload["temperature"] = settings["temperature"]
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            req_id = resp.headers.get("request-id")
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        stop = "context_limit" if "prompt is too long" in err_body.lower() else f"http_{exc.code}"
        return ProviderResponse(
            text="",
            actual_provider="anthropic",
            returned_model_id=None,
            request_id=exc.headers.get("request-id") if exc.headers else None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason=stop,
            error=err_body,
        )
    except Exception as exc:
        return ProviderResponse(
            text="",
            actual_provider="anthropic",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="network_error",
            error=str(exc),
        )

    usage = body.get("usage") or {}
    in_tok = usage.get("input_tokens")
    out_tok = usage.get("output_tokens")
    cache_read = usage.get("cache_read_input_tokens")
    cache_write = usage.get("cache_creation_input_tokens")
    usd, unknown = compute_cost_usd(settings, in_tok, out_tok, cache_read)
    parts = [b.get("text", "") for b in body.get("content", []) if b.get("type") == "text"]
    return ProviderResponse(
        text="\n".join(parts),
        actual_provider="anthropic",
        returned_model_id=body.get("model"),
        request_id=req_id or body.get("id"),
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        metering_source="provider_response",
        derived_usd=usd,
        unknown_cost=unknown,
        stop_reason=body.get("stop_reason") or "end_turn",
    )


def _call_google(model_row: dict[str, Any], settings: dict[str, Any], prompt: str, timeout: float) -> ProviderResponse:
    key_env = settings.get("api_key_env") or "GEMINI_API_KEY"
    api_key = os.environ.get(key_env)
    if not api_key:
        return ProviderResponse(
            text="",
            actual_provider="google",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="missing_credentials",
            error=f"Environment variable {key_env} is not set",
        )
    base = (settings.get("api_base_url") or "https://generativelanguage.googleapis.com").rstrip("/")
    model_id = model_row["requested_model_id"]
    url = f"{base}/v1beta/models/{model_id}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": settings.get("temperature", 0.0),
            "maxOutputTokens": settings.get("max_tokens", 4096),
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            req_id = resp.headers.get("x-goog-request-id")
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        return ProviderResponse(
            text="",
            actual_provider="google",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason=f"http_{exc.code}",
            error=err_body,
        )
    except Exception as exc:
        return ProviderResponse(
            text="",
            actual_provider="google",
            returned_model_id=None,
            request_id=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_write_tokens=None,
            metering_source="unknown",
            derived_usd=None,
            unknown_cost=True,
            stop_reason="network_error",
            error=str(exc),
        )

    usage = body.get("usageMetadata") or {}
    in_tok = usage.get("promptTokenCount")
    out_tok = usage.get("candidatesTokenCount")
    cache_read = usage.get("cachedContentTokenCount")
    usd, unknown = compute_cost_usd(settings, in_tok, out_tok, cache_read)
    cand = (body.get("candidates") or [{}])[0]
    parts = [p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])]
    return ProviderResponse(
        text="\n".join(parts),
        actual_provider="google",
        returned_model_id=body.get("modelVersion"),
        request_id=req_id,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=None,
        metering_source="provider_response",
        derived_usd=usd,
        unknown_cost=unknown,
        stop_reason=cand.get("finishReason") or "STOP",
    )
