#!/usr/bin/env python3
"""Verify which relay group the local Codex client's API key belongs to."""
from __future__ import annotations

import getpass
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None


EXIT_GROUP_MISMATCH = 3
DEFAULT_XCLI_GATEWAY = "https://jp.xcli.si"
PLACEHOLDER_KEYS = frozenset({"your-api-key", "sk-...", "changeme", "replace-me", "none", "null"})
OFFICIAL_OPENAI_HOSTS = frozenset({"api.openai.com", "chatgpt.com", "chat.openai.com"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})
GENERIC_PLAN_LABELS = frozenset({"钱包余额", "wallet", "balance", "wallet balance", "default"})
XCLI_DOMAINS = ("xcli.si", "xclis.ai")

TOP_LEVEL_TABLE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
TOML_STRING_ASSIGN = re.compile(r'^\s*([A-Za-z0-9_.-]+)\s*=\s*"((?:\\.|[^"])*)"\s*(?:#.*)?$')


@dataclass(frozen=True)
class DetectedKey:
    api_key: str
    source: str
    gateway_url: str
    provider_id: str | None = None
    env_key: str | None = None


@dataclass(frozen=True)
class KeyGroupCheckResult:
    status: str  # matched | mismatch | missing_key | invalid_key | unassigned_group | unsupported | error
    target_group: str
    actual_group: str | None = None
    actual_description: str | None = None
    actual_platform: str | None = None
    gateway_url: str | None = None
    key_source: str | None = None
    endpoint: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "target_group": self.target_group,
            "actual_group": self.actual_group,
            "actual_description": self.actual_description,
            "actual_platform": self.actual_platform,
            "gateway_url": self.gateway_url,
            "key_source": self.key_source,
            "endpoint": self.endpoint,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class GroupResolution:
    proceed: bool
    group: str
    platform: str | None
    switched: bool
    check: KeyGroupCheckResult
    exit_code: int = 0
    reason: str = ""


def _is_usable_key(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if len(cleaned) < 8:
        return False
    if cleaned.lower() in PLACEHOLDER_KEYS:
        return False
    if any(ch.isspace() for ch in cleaned):
        return False
    return True


def normalize_gateway_root(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    elif path.endswith("/v1beta"):
        path = path[:-7]
    return f"{parsed.scheme}://{parsed.netloc}{path}".rstrip("/")


def is_allowed_relay_gateway(url: str, *, allow_explicit_http: bool = False) -> bool:
    root = normalize_gateway_root(url)
    if not root:
        return False
    parsed = urlparse(root)
    host = (parsed.hostname or "").lower()
    if not host or host in OFFICIAL_OPENAI_HOSTS:
        return False
    if parsed.scheme == "http":
        return allow_explicit_http
    if host in LOOPBACK_HOSTS:
        return allow_explicit_http
    return parsed.scheme == "https"


def default_gateway_for_source(source_url: str | None, provider_region: str | None = None) -> str:
    region = (provider_region or "").strip().lower()
    if source_url:
        parsed = urlparse(source_url.strip())
        host = (parsed.hostname or "").lower()
        if any(host == domain or host.endswith(f".{domain}") for domain in XCLI_DOMAINS):
            if region == "us":
                return "https://us.xcli.si"
            return DEFAULT_XCLI_GATEWAY
        if parsed.scheme == "https" and parsed.netloc and host not in OFFICIAL_OPENAI_HOSTS:
            return f"{parsed.scheme}://{parsed.netloc}"
    if region == "us":
        return "https://us.xcli.si"
    return DEFAULT_XCLI_GATEWAY


def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _parse_toml_fallback(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    current = root
    for line in text.splitlines():
        table_match = TOP_LEVEL_TABLE.match(line)
        if table_match:
            section = table_match.group(1).strip()
            parts = [part.strip().strip('"').strip("'") for part in section.split(".")]
            target = root
            for part in parts:
                nxt = target.setdefault(part, {})
                if not isinstance(nxt, dict):
                    nxt = {}
                    target[part] = nxt
                target = nxt
            current = target
            continue
        assign_match = TOML_STRING_ASSIGN.match(line)
        if assign_match:
            key = assign_match.group(1)
            try:
                current[key] = json.loads(f'"{assign_match.group(2)}"')
            except json.JSONDecodeError:
                current[key] = assign_match.group(2)
    return root


def load_codex_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {}
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if tomllib is not None:
        try:
            parsed = tomllib.loads(text)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return _parse_toml_fallback(text)
    return _parse_toml_fallback(text)


def load_auth_json_key(auth_path: Path) -> str | None:
    if not auth_path.is_file():
        return None
    try:
        payload = json.loads(auth_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("OPENAI_API_KEY")
    return value.strip() if _is_usable_key(value) else None


def _lookup_env(
    var_name: str,
    environ: Mapping[str, str],
    dotenv_values: Mapping[str, str],
    dotenv_path: Path,
) -> tuple[str | None, str]:
    val = environ.get(var_name)
    if _is_usable_key(val):
        return val.strip(), f"env:{var_name}"
    val = dotenv_values.get(var_name)
    if _is_usable_key(val):
        return val.strip(), f"{dotenv_path} ({var_name})"
    return None, ""


def discover_local_keys(
    *,
    codex_home: Path,
    config_path: Path | None = None,
    provider_url: str | None = None,
    provider_region: str | None = None,
    env_key: str | None = None,
    source_url: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[list[DetectedKey], list[str]]:
    env = os.environ if environ is None else environ
    cfg_path = config_path if config_path is not None else codex_home / "config.toml"
    dotenv_path = codex_home / ".env"
    auth_path = codex_home / "auth.json"
    config = load_codex_config(cfg_path)
    dotenv = parse_dotenv(dotenv_path)

    explicit_gateway = normalize_gateway_root(provider_url) if provider_url else ""
    fallback_gateway = explicit_gateway or default_gateway_for_source(source_url, provider_region)
    allow_explicit_http = bool(explicit_gateway)

    detected: list[DetectedKey] = []
    seen: set[tuple[str, str]] = set()
    hints: list[str] = []

    def add_candidate(key_value: str | None, gateway: str, source_label: str, provider_id: str | None = None, env_name: str | None = None) -> None:
        if not _is_usable_key(key_value):
            return
        gw = normalize_gateway_root(gateway)
        allow_http = bool(explicit_gateway and gw == explicit_gateway)
        if not is_allowed_relay_gateway(gw, allow_explicit_http=allow_http):
            return
        pair = (gw, key_value.strip())
        if pair in seen:
            return
        seen.add(pair)
        detected.append(
            DetectedKey(
                api_key=key_value.strip(),
                source=source_label,
                gateway_url=gw,
                provider_id=provider_id,
                env_key=env_name,
            )
        )

    def inspect_provider_table(provider_id: str, table: Any, label_prefix: str) -> None:
        if not isinstance(table, dict):
            return
        raw_base = str(table.get("base_url") or "")
        gateway = explicit_gateway or normalize_gateway_root(raw_base)
        allow_http = bool(explicit_gateway)
        if not gateway:
            if provider_id in {"xcli", "xclis_ai"}:
                gateway = fallback_gateway
            else:
                return
        if not is_allowed_relay_gateway(gateway, allow_explicit_http=allow_http):
            if raw_base:
                hints.append(f"{label_prefix} 指向非中转地址 ({raw_base})")
            return

        for key_field in ("env_key", "bearer_token_env_var"):
            var_name = str(table.get(key_field) or "").strip()
            if not var_name:
                continue
            val, val_src = _lookup_env(var_name, env, dotenv, dotenv_path)
            if val:
                add_candidate(val, gateway, f"{label_prefix}.{key_field} -> {val_src}", provider_id=provider_id, env_name=var_name)
                return
            hints.append(f"{label_prefix}.{key_field}={var_name}，但当前环境与 {dotenv_path} 均未设置 {var_name}")

        for inline_field in ("experimental_bearer_token", "api_key"):
            raw_token = table.get(inline_field)
            if isinstance(raw_token, str) and raw_token.strip():
                if _is_usable_key(raw_token):
                    add_candidate(raw_token, gateway, f"{label_prefix}.{inline_field}", provider_id=provider_id)
                    return
                hints.append(f"{label_prefix}.{inline_field} 为占位值，尚未填写有效 Key")

    providers = config.get("model_providers") if isinstance(config.get("model_providers"), dict) else {}
    active_provider = str(config.get("model_provider") or "").strip()
    checked_providers: set[str] = set()

    # 1. Active provider in config.toml
    if active_provider and active_provider in providers:
        checked_providers.add(active_provider)
        inspect_provider_table(active_provider, providers[active_provider], f"{cfg_path} ([model_providers.{active_provider}])")

    # 2. Top-level openai_base_url when using built-in openai provider
    top_openai_base = str(config.get("openai_base_url") or "").strip()
    if top_openai_base and (not active_provider or active_provider == "openai"):
        if is_allowed_relay_gateway(top_openai_base, allow_explicit_http=allow_explicit_http):
            val, val_src = _lookup_env("OPENAI_API_KEY", env, dotenv, dotenv_path)
            if val:
                add_candidate(val, explicit_gateway or top_openai_base, f"{cfg_path} (openai_base_url) + {val_src}", provider_id="openai", env_name="OPENAI_API_KEY")
            else:
                auth_key = load_auth_json_key(auth_path)
                if auth_key:
                    add_candidate(auth_key, explicit_gateway or top_openai_base, f"{cfg_path} (openai_base_url) + {auth_path}", provider_id="openai")

    # 3. Named xcli / xclis_ai providers in config.toml
    for candidate_id in ("xcli", "xclis_ai"):
        if candidate_id in providers and candidate_id not in checked_providers:
            checked_providers.add(candidate_id)
            inspect_provider_table(candidate_id, providers[candidate_id], f"{cfg_path} ([model_providers.{candidate_id}])")

    # 4. Explicit --env-key / CODEX_PROVIDER_ENV_KEY / XCLI_API_KEY / CODEX_API_KEY
    relay_env_names: list[str] = []
    for name in (env_key, env.get("CODEX_PROVIDER_ENV_KEY"), "XCLI_API_KEY", "CODEX_API_KEY"):
        cleaned = (name or "").strip()
        if cleaned and cleaned not in relay_env_names:
            relay_env_names.append(cleaned)
    for var_name in relay_env_names:
        val, val_src = _lookup_env(var_name, env, dotenv, dotenv_path)
        if val:
            add_candidate(val, fallback_gateway, val_src, env_name=var_name)

    # 5. OPENAI_BASE_URL + OPENAI_API_KEY (strictly paired with a relay base URL so official OpenAI keys are never sent to relays)
    for base_source_label, raw_base in (
        ("env:OPENAI_BASE_URL", env.get("OPENAI_BASE_URL", "")),
        (f"{dotenv_path} (OPENAI_BASE_URL)", dotenv.get("OPENAI_BASE_URL", "")),
    ):
        if not raw_base or not is_allowed_relay_gateway(raw_base, allow_explicit_http=allow_explicit_http):
            continue
        target_gw = explicit_gateway or normalize_gateway_root(raw_base)
        val, val_src = _lookup_env("OPENAI_API_KEY", env, dotenv, dotenv_path)
        if val:
            add_candidate(val, target_gw, f"{base_source_label} + {val_src}", env_name="OPENAI_API_KEY")
        else:
            auth_key = load_auth_json_key(auth_path)
            if auth_key:
                add_candidate(auth_key, target_gw, f"{base_source_label} + {auth_path}")

    return detected, hints


def _extract_error_message(body: bytes) -> str:
    try:
        parsed = json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        text = body.decode("utf-8", errors="replace").strip()
        return text[:160]
    if isinstance(parsed, dict):
        if isinstance(parsed.get("error"), dict):
            msg = parsed["error"].get("message") or parsed["error"].get("code")
            if msg:
                return str(msg)
        msg = parsed.get("message") or parsed.get("code")
        if msg:
            return str(msg)
    return ""


def _http_get_json(url: str, api_key: str, timeout: float) -> tuple[int, Any, str]:
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "codex-model-sync/1.0",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()
            status = getattr(response, "status", 200)
    except HTTPError as exc:
        try:
            body = exc.read()
        finally:
            exc.close()
        return exc.code, None, _extract_error_message(body)
    except (URLError, TimeoutError, OSError) as exc:
        return 0, None, str(exc)

    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None, "response is not valid UTF-8 JSON"
    return status, data, ""


def query_key_group(
    gateway_url: str,
    api_key: str,
    target_group: str,
    *,
    key_source: str | None = None,
    timeout: float = 15.0,
) -> KeyGroupCheckResult:
    root = normalize_gateway_root(gateway_url)
    if not root:
        return KeyGroupCheckResult(
            status="error",
            target_group=target_group,
            gateway_url=gateway_url,
            key_source=key_source,
            detail=f"invalid gateway URL: {gateway_url!r}",
        )

    billing_url = f"{root}/v1/sub2api/billing?include=group"
    status, data, err_msg = _http_get_json(billing_url, api_key, timeout)
    if status == 200 and isinstance(data, dict):
        group_name = str(data.get("group_name") or data.get("group") or data.get("groupName") or "").strip()
        group_desc = str(data.get("group_description") or "").strip() or None
        if group_name:
            matched = group_name == target_group.strip()
            return KeyGroupCheckResult(
                status="matched" if matched else "mismatch",
                target_group=target_group,
                actual_group=group_name,
                actual_description=group_desc,
                gateway_url=root,
                key_source=key_source,
                endpoint=billing_url,
                detail="key group matches target group" if matched else f"key belongs to {group_name}, not {target_group}",
            )
    elif status == 401:
        return KeyGroupCheckResult(
            status="invalid_key",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=billing_url,
            detail=f"HTTP 401: {err_msg or 'Invalid API key'}",
        )
    elif status == 403:
        lower = err_msg.lower()
        if "group" in lower:
            return KeyGroupCheckResult(
                status="unassigned_group",
                target_group=target_group,
                gateway_url=root,
                key_source=key_source,
                endpoint=billing_url,
                detail=f"HTTP 403: {err_msg}",
            )
        return KeyGroupCheckResult(
            status="error",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=billing_url,
            detail=f"HTTP 403: {err_msg or 'Forbidden'}",
        )
    elif status == 0:
        return KeyGroupCheckResult(
            status="error",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=billing_url,
            detail=f"network error: {err_msg}",
        )

    # Fallback for older Sub2API / compatible gateways that only expose /v1/usage
    usage_url = f"{root}/v1/usage"
    u_status, u_data, u_err = _http_get_json(usage_url, api_key, timeout)
    if u_status == 200 and isinstance(u_data, dict):
        for field in ("group_name", "group", "groupName", "planName"):
            candidate = str(u_data.get(field) or "").strip()
            if not candidate or candidate.lower() in GENERIC_PLAN_LABELS:
                continue
            matched = candidate == target_group.strip()
            return KeyGroupCheckResult(
                status="matched" if matched else "mismatch",
                target_group=target_group,
                actual_group=candidate,
                gateway_url=root,
                key_source=key_source,
                endpoint=usage_url,
                detail="key group matches target group" if matched else f"key belongs to {candidate}, not {target_group}",
            )
        return KeyGroupCheckResult(
            status="unsupported",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=usage_url,
            detail="gateway responded to /v1/usage without a group name",
        )
    if u_status == 401:
        return KeyGroupCheckResult(
            status="invalid_key",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=usage_url,
            detail=f"HTTP 401: {u_err or 'Invalid API key'}",
        )
    if status in {404, 405} and u_status in {404, 405}:
        return KeyGroupCheckResult(
            status="unsupported",
            target_group=target_group,
            gateway_url=root,
            key_source=key_source,
            endpoint=billing_url,
            detail="gateway does not expose /v1/sub2api/billing or /v1/usage",
        )
    return KeyGroupCheckResult(
        status="error",
        target_group=target_group,
        gateway_url=root,
        key_source=key_source,
        endpoint=billing_url,
        detail=f"HTTP {status}: {err_msg or u_err or 'unable to verify key group'}",
    )


def find_group_platforms_in_pricing(pricing_data: dict[str, Any] | None, group_name: str) -> list[str]:
    if not isinstance(pricing_data, dict):
        return []
    channels = pricing_data.get("channels")
    if not isinstance(channels, list):
        return []
    wanted = group_name.strip()
    platforms: list[str] = []
    for channel in channels:
        if not isinstance(channel, dict):
            continue
        for section in channel.get("platforms", []) or []:
            if not isinstance(section, dict):
                continue
            groups = section.get("groups", []) or []
            if any(isinstance(g, dict) and str(g.get("name", "")).strip() == wanted for g in groups):
                platform = str(section.get("platform", "")).strip()
                if platform and platform not in platforms:
                    platforms.append(platform)
    return platforms


def enrich_platform(check: KeyGroupCheckResult, pricing_data: dict[str, Any] | None) -> KeyGroupCheckResult:
    if not check.actual_group or check.actual_platform:
        return check
    platforms = find_group_platforms_in_pricing(pricing_data, check.actual_group)
    if len(platforms) == 1:
        return KeyGroupCheckResult(
            status=check.status,
            target_group=check.target_group,
            actual_group=check.actual_group,
            actual_description=check.actual_description,
            actual_platform=platforms[0],
            gateway_url=check.gateway_url,
            key_source=check.key_source,
            endpoint=check.endpoint,
            detail=check.detail,
        )
    return check


def verify_client_key_group(
    *,
    target_group: str,
    codex_home: Path,
    config_path: Path | None = None,
    provider_url: str | None = None,
    provider_region: str | None = None,
    env_key: str | None = None,
    source_url: str | None = None,
    timeout: float = 15.0,
    environ: Mapping[str, str] | None = None,
) -> KeyGroupCheckResult:
    keys, hints = discover_local_keys(
        codex_home=codex_home,
        config_path=config_path,
        provider_url=provider_url,
        provider_region=provider_region,
        env_key=env_key,
        source_url=source_url,
        environ=environ,
    )
    if not keys:
        detail = "; ".join(hints) if hints else "未在本机 Codex 配置或环境变量中检测到可用的中转 API Key"
        return KeyGroupCheckResult(
            status="missing_key",
            target_group=target_group,
            gateway_url=normalize_gateway_root(provider_url) if provider_url else default_gateway_for_source(source_url, provider_region),
            detail=detail,
        )

    first_result: KeyGroupCheckResult | None = None
    for candidate in keys:
        result = query_key_group(
            candidate.gateway_url,
            candidate.api_key,
            target_group,
            key_source=candidate.source,
            timeout=timeout,
        )
        if first_result is None:
            first_result = result
        if result.status in {"matched", "mismatch"}:
            return result
    return first_result  # type: ignore[return-value]


def _prompt_choice(
    prompt: str,
    valid: set[str],
    default: str,
    input_fn: Callable[[str], str] = input,
    stream: Any = sys.stderr,
    quiet: bool = False,
) -> str:
    while True:
        if not quiet:
            print(prompt, end="", file=stream, flush=True)
        answer = input_fn("").strip() or default
        if answer in valid:
            return answer
        if not quiet:
            print("请输入有效选项。", file=stream)


def resolve_group_with_key_check(
    *,
    target_group: str,
    target_platform: str | None,
    codex_home: Path,
    config_path: Path | None = None,
    provider_url: str | None = None,
    provider_region: str | None = None,
    env_key: str | None = None,
    source_url: str | None = None,
    interactive: bool = False,
    switch_to_key_group: bool = False,
    allow_group_mismatch: bool = False,
    timeout: float = 15.0,
    pricing_loader: Callable[[], dict[str, Any] | None] | None = None,
    environ: Mapping[str, str] | None = None,
    input_fn: Callable[[str], str] = input,
    getpass_fn: Callable[[str], str] = getpass.getpass,
    quiet: bool = False,
) -> GroupResolution:
    stream = sys.stderr

    def log(msg: str) -> None:
        if not quiet:
            print(msg, file=stream)

    check = verify_client_key_group(
        target_group=target_group,
        codex_home=codex_home,
        config_path=config_path,
        provider_url=provider_url,
        provider_region=provider_region,
        env_key=env_key,
        source_url=source_url,
        timeout=timeout,
        environ=environ,
    )

    # In interactive mode, allow the user to supply a key transiently if none was found or the discovered key was invalid
    if interactive and check.status in {"missing_key", "invalid_key", "unassigned_group"}:
        if check.status == "missing_key":
            log(f"[Step 1] 未检测到本机客户端可用的中转 API Key（{check.detail}）。")
        else:
            log(f"[Step 1] 本机客户端 Key 校验失败（来源: {check.key_source}，原因: {check.detail}）。")
        log("请选择如何继续：")
        log("  1) 输入当前 API Key 立即验证所属分组（隐藏输入，仅本次验证，不保存）")
        log(f"  2) 跳过分组验证，继续按 {target_group} 执行")
        log("  3) 中止执行")
        default_opt = "3" if check.status in {"invalid_key", "unassigned_group"} else "1"
        choice = _prompt_choice(f"选择 [1/2/3，默认 {default_opt}]: ", {"1", "2", "3"}, default_opt, input_fn=input_fn, stream=stream, quiet=quiet)
        if choice == "3":
            return GroupResolution(
                proceed=False,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=check,
                exit_code=0,
                reason="用户取消执行",
            )
        if choice == "2":
            log(f"[Step 1] 已跳过 Key 分组验证，继续按目标分组 {target_group} 执行。")
            return GroupResolution(
                proceed=True,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=check,
            )
        entered = getpass_fn("请输入中转 API Key（不回显、不保存）：").strip()
        if not _is_usable_key(entered):
            return GroupResolution(
                proceed=False,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=KeyGroupCheckResult(
                    status="invalid_key",
                    target_group=target_group,
                    gateway_url=check.gateway_url,
                    key_source="interactive-input",
                    detail="输入的 API Key 为空或格式无效",
                ),
                exit_code=EXIT_GROUP_MISMATCH,
                reason="输入的 API Key 无效",
            )
        gateway = check.gateway_url or default_gateway_for_source(source_url, provider_region)
        check = query_key_group(gateway, entered, target_group, key_source="interactive-input", timeout=timeout)

    if check.status == "matched":
        log(f"[Step 1] Key 分组验证通过：当前 Key 属于 {check.actual_group}（来源: {check.key_source}）。")
        return GroupResolution(
            proceed=True,
            group=target_group,
            platform=target_platform,
            switched=False,
            check=check,
        )

    if check.status == "mismatch":
        pricing_data = pricing_loader() if pricing_loader is not None else None
        check = enrich_platform(check, pricing_data)
        actual_group = check.actual_group or ""
        actual_platform = check.actual_platform
        platform_note = f" (platform: {actual_platform})" if actual_platform else ""
        log("[Step 1] 检测到本机客户端当前使用的 API Key 分组与目标分组不一致：")
        log(f"  目标分组: {target_group}" + (f" ({target_platform})" if target_platform else ""))
        log(f"  实际分组: {actual_group}{platform_note}")
        if check.key_source:
            log(f"  Key 来源: {check.key_source}")
        if actual_platform and target_platform and actual_platform.lower() != target_platform.lower():
            log(f"  提示：实际分组 {actual_group} 属于 {actual_platform} 平台，与当前目标平台 {target_platform} 不同（Codex 需使用 openai 兼容分组）。")

        if switch_to_key_group:
            next_platform = actual_platform or target_platform
            log(f"[Step 1] 已切换同步分组为：{actual_group}" + (f" ({next_platform})" if next_platform else ""))
            return GroupResolution(
                proceed=True,
                group=actual_group,
                platform=next_platform,
                switched=True,
                check=check,
            )

        if allow_group_mismatch:
            log(f"[Step 1] 已按参数保留目标分组：{target_group}")
            return GroupResolution(
                proceed=True,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=check,
            )

        if interactive:
            cross_platform = bool(actual_platform and target_platform and actual_platform.lower() != target_platform.lower())
            default_opt = "3" if cross_platform else "1"
            log("请选择是否切换：")
            log(f"  1) 切换到实际分组 {actual_group}{platform_note} 并继续执行" + ("" if cross_platform else "（推荐）"))
            log(f"  2) 保留目标分组 {target_group} 继续执行")
            log("  3) 中止执行（先更换本机客户端 API Key 后再运行）" + ("（推荐）" if cross_platform else ""))
            choice = _prompt_choice(f"选择 [1/2/3，默认 {default_opt}]: ", {"1", "2", "3"}, default_opt, input_fn=input_fn, stream=stream, quiet=quiet)
            if choice == "1":
                next_platform = actual_platform or target_platform
                log(f"[Step 1] 已切换到分组：{actual_group}" + (f" ({next_platform})" if next_platform else "") + "，继续执行后续任务。")
                return GroupResolution(
                    proceed=True,
                    group=actual_group,
                    platform=next_platform,
                    switched=True,
                    check=check,
                )
            if choice == "2":
                log(f"[Step 1] 保留目标分组 {target_group}，继续执行后续任务。")
                return GroupResolution(
                    proceed=True,
                    group=target_group,
                    platform=target_platform,
                    switched=False,
                    check=check,
                )
            log("已中止执行，未修改任何文件。")
            return GroupResolution(
                proceed=False,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=check,
                exit_code=0,
                reason="用户选择中止执行",
            )

        # Non-interactive mismatch: halt and ask caller to confirm
        log("需要用户决定是否切换分组后才能继续：")
        log(f"  - 切换到实际分组 {actual_group}：重新运行并传入 --group '{actual_group}'（或 --switch-to-key-group）")
        log(f"  - 仍按目标分组 {target_group} 继续：重新运行并传入 --allow-group-mismatch")
        return GroupResolution(
            proceed=False,
            group=target_group,
            platform=target_platform,
            switched=False,
            check=check,
            exit_code=EXIT_GROUP_MISMATCH,
            reason=f"key belongs to {actual_group}, not {target_group}",
        )

    if check.status in {"invalid_key", "unassigned_group"}:
        if allow_group_mismatch:
            log(f"[Step 1] 警告：本机 Key 校验未通过（{check.detail}），已按 --allow-group-mismatch 继续。")
            return GroupResolution(
                proceed=True,
                group=target_group,
                platform=target_platform,
                switched=False,
                check=check,
            )
        log(f"[Step 1] 本机客户端 Key 校验失败（来源: {check.key_source}，原因: {check.detail}）。")
        log("请检查/更新本机客户端的 API Key 后重试，或传入 --skip-key-check 跳过 Key 分组验证。")
        return GroupResolution(
            proceed=False,
            group=target_group,
            platform=target_platform,
            switched=False,
            check=check,
            exit_code=EXIT_GROUP_MISMATCH,
            reason=check.detail,
        )

    # missing_key / unsupported / transient network error in non-interactive mode: warn clearly and proceed
    log(f"[Step 1] 跳过 Key 分组验证（{check.status}: {check.detail}），继续按目标分组 {target_group} 执行。")
    return GroupResolution(
        proceed=True,
        group=target_group,
        platform=target_platform,
        switched=False,
        check=check,
    )
