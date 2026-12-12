#!/usr/bin/env python3
"""First-run interactive setup for a Codex relay provider."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import configure_codex
import key_group
import sync_catalog as sync_catalog_mod


DEFAULT_SOURCE_URL = "https://xcli.si/pricing"
DEFAULT_GROUP = "GPT-STABLE"
DEFAULT_PLATFORM = "openai"
DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_ENV_KEY = configure_codex.DEFAULT_ENV_KEY
REGIONS = {
    "1": ("us", "https://us.xcli.si"),
    "2": ("jp", "https://jp.xcli.si"),
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    raw_home = os.path.expandvars(os.environ.get("CODEX_HOME", "~/.codex"))
    home = Path(raw_home).expanduser()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", default=str(home))
    parser.add_argument("--config")
    parser.add_argument("--catalog")
    parser.add_argument("--source-url", default=os.environ.get("CODEX_MODEL_SOURCE_URL", DEFAULT_SOURCE_URL))
    parser.add_argument("--group", default=os.environ.get("CODEX_MODEL_GROUP", DEFAULT_GROUP))
    parser.add_argument("--platform", default=os.environ.get("CODEX_MODEL_PLATFORM", DEFAULT_PLATFORM))
    parser.add_argument("--payload", help="Use a captured pricing JSON instead of fetching the source URL")
    parser.add_argument("--model")
    parser.add_argument("--provider-region", choices=("us", "jp"))
    parser.add_argument("--provider-url")
    parser.add_argument("--env-key", help=f"Environment variable name holding the relay API key (default: {DEFAULT_ENV_KEY})")
    parser.add_argument("--skip-key-check", action="store_true", help="Skip Step 1 verification of the local client API key's group")
    parser.add_argument("--switch-to-key-group", action="store_true", help="Automatically switch sync group to the local API key's actual group when mismatched")
    parser.add_argument("--allow-group-mismatch", action="store_true", help="Proceed with --group even if the local API key belongs to another group")
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--reconfigure", action="store_true")
    return parser.parse_args(argv)


def load_catalog_models(path: Path) -> list[str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot read synchronized catalog {path}: {exc}") from exc
    models = payload.get("models")
    if not isinstance(models, list):
        raise RuntimeError(f"catalog {path} has no models array")
    visible_slugs: list[str] = []
    all_slugs: list[str] = []
    for entry in models:
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug", "")).strip()
        if not slug:
            continue
        all_slugs.append(slug)
        if str(entry.get("visibility", "list")).strip().lower() != "hide":
            visible_slugs.append(slug)
    slugs = visible_slugs or all_slugs
    if not slugs:
        raise RuntimeError(f"catalog {path} has no selectable models")
    return slugs


def ask_choice(prompt: str, options: list[tuple[str, str]], default: str) -> str:
    rendered = " / ".join(f"{key}) {label}" for key, label in options)
    while True:
        answer = input(f"{prompt} [{rendered}, 默认 {default}]: ").strip() or default
        if answer in {key for key, _ in options}:
            return answer
        print("请输入有效选项。")


def ask_yes_no(prompt: str, default: bool) -> bool:
    suffix = "Y/n" if default else "y/N"
    while True:
        answer = input(f"{prompt} [{suffix}]: ").strip().lower()
        if not answer:
            return default
        if answer in {"y", "yes", "1", "是"}:
            return True
        if answer in {"n", "no", "0", "否"}:
            return False
        print("请输入 y 或 n。")


def sync_catalog(
    script_dir: Path,
    source_url: str,
    group: str,
    platform: str | None,
    catalog: Path,
    payload: str | None,
    *,
    skip_key_check: bool = True,
) -> None:
    command = [
        sys.executable,
        str(script_dir / "sync_catalog.py"),
        "--source-url",
        source_url,
        "--group",
        group,
        "--catalog",
        str(catalog),
        "--apply",
    ]
    if platform:
        command.extend(["--platform", platform])
    if payload:
        command.extend(["--payload", payload])
    if skip_key_check:
        command.append("--skip-key-check")
    subprocess.run(command, check=True)


def is_xclis_configured(text: str) -> bool:
    return (
        ('model_provider = "xcli"' in text and "[model_providers.xcli]" in text)
        or ('model_provider = "xclis_ai"' in text and "[model_providers.xclis_ai]" in text)
    )


def choose_model(models: list[str], requested: str | None, interactive: bool) -> str:
    if requested:
        if requested not in models:
            raise RuntimeError(f"requested model {requested!r} is not in the synchronized catalog")
        return requested
    preferred = os.environ.get("CODEX_DEFAULT_MODEL", DEFAULT_MODEL)
    if not interactive:
        return preferred if preferred in models else models[0]
    print("\n同步后的可用模型：")
    for index, slug in enumerate(models, 1):
        marker = "（推荐）" if slug == preferred else ""
        print(f"  {index:>2}) {slug}{marker}")
    default_index = models.index(preferred) + 1 if preferred in models else 1
    while True:
        answer = input(f"选择默认模型 [1-{len(models)}，默认 {default_index}]: ").strip() or str(default_index)
        if answer.isdigit() and 1 <= int(answer) <= len(models):
            return models[int(answer) - 1]
        print("请输入列表中的编号。")


def resolve_provider(args: argparse.Namespace, interactive: bool) -> tuple[str, str]:
    if args.provider_url:
        provider_url = args.provider_url.rstrip("/")
        validate_provider_url(provider_url)
        return "custom", provider_url
    if args.provider_region:
        return args.provider_region, REGIONS[{"us": "1", "jp": "2"}[args.provider_region]][1]
    if not interactive:
        return "us", REGIONS["1"][1]
    answer = ask_choice("选择中转站区域", [("1", "北美（https://us.xcli.si）"), ("2", "亚洲（https://jp.xcli.si）")], "1")
    return REGIONS[answer]


def validate_provider_url(value: str) -> None:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.query or parsed.fragment:
        raise RuntimeError("provider URL must be an https URL with a host and no query or fragment")


def resolve_env_key(args: argparse.Namespace, interactive: bool) -> str:
    default_name = os.environ.get("CODEX_PROVIDER_ENV_KEY", DEFAULT_ENV_KEY)
    if args.env_key:
        try:
            return configure_codex.validate_env_key(args.env_key)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
    if not interactive:
        try:
            return configure_codex.validate_env_key(default_name)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
    while True:
        answer = input(f"存放中转站 API Key 的环境变量名 [默认 {default_name}]: ").strip() or default_name
        try:
            return configure_codex.validate_env_key(answer)
        except ValueError:
            print("请输入合法的环境变量名（仅含字母、数字和下划线，且不能以数字开头）。")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.switch_to_key_group and args.allow_group_mismatch:
        raise RuntimeError("--switch-to-key-group and --allow-group-mismatch cannot be used together")
    codex_home = Path(args.codex_home).expanduser().resolve()
    config_path = Path(args.config).expanduser().resolve() if args.config else codex_home / "config.toml"
    original = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    if args.catalog:
        catalog_path = Path(args.catalog).expanduser().resolve()
    else:
        catalog_path = configure_codex.existing_catalog_path(original, config_path) or codex_home / "model-catalogs" / "custom-models.json"
    script_dir = Path(__file__).resolve().parent
    interactive = not args.non_interactive and sys.stdin.isatty() and sys.stdout.isatty()

    active_group = args.group
    active_platform: str | None = args.platform
    should_check_key = not args.skip_key_check and (not args.payload or bool(args.provider_url))
    if should_check_key:
        def load_pricing_for_check() -> dict[str, object] | None:
            try:
                if args.payload:
                    raw = sync_catalog_mod.read_payload(args.payload)
                else:
                    _, raw = sync_catalog_mod.fetch_first_json(args.source_url, 20.0)
                return sync_catalog_mod.unwrap_payload(raw)
            except sync_catalog_mod.SyncError:
                return None

        resolution = key_group.resolve_group_with_key_check(
            target_group=active_group,
            target_platform=active_platform,
            codex_home=codex_home,
            config_path=config_path,
            provider_url=args.provider_url,
            provider_region=args.provider_region,
            env_key=args.env_key,
            source_url=args.source_url,
            interactive=interactive,
            switch_to_key_group=args.switch_to_key_group,
            allow_group_mismatch=args.allow_group_mismatch,
            pricing_loader=load_pricing_for_check,
        )
        if not resolution.proceed:
            return resolution.exit_code
        active_group = resolution.group
        active_platform = resolution.platform or active_platform

    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    if not catalog_path.exists():
        template = script_dir.parent / "assets" / "catalog-template.json"
        if not template.exists():
            raise RuntimeError(f"missing catalog template: {template}")
        catalog_path.write_bytes(template.read_bytes())
        catalog_path.chmod(0o600)
        print(f"Initialized catalog template: {catalog_path}")

    sync_catalog(script_dir, args.source_url, active_group, active_platform, catalog_path, args.payload, skip_key_check=True)
    models = load_catalog_models(catalog_path)

    if not args.reconfigure and is_xclis_configured(original):
        print("Existing xcli provider configuration detected; kept provider settings.")
        print(f"Catalog synchronized: {catalog_path}")
        print("Restart Codex to reload the catalog.")
        return 0

    model = choose_model(models, args.model, interactive)
    region, provider_url = resolve_provider(args, interactive)
    env_key = resolve_env_key(args, interactive)
    if interactive:
        image_generation = ask_yes_no("是否启用生图功能？", True)
        remote_connections = ask_yes_no("是否启用手机/App 远程控制相关功能？", True)
    else:
        image_generation = os.environ.get("CODEX_IMAGE_GENERATION", "true").lower() in {"1", "true", "yes", "y"}
        remote_connections = os.environ.get("CODEX_REMOTE_CONNECTIONS", "true").lower() in {"1", "true", "yes", "y"}

    if interactive:
        print("\n即将写入 Codex 配置：")
        print(f"  默认模型: {model}")
        print(f"  中转站: {region} ({configure_codex.normalize_provider_base_url(provider_url)})")
        print(f"  认证方式: env_key = {env_key} (preferred_auth_method = apikey)")
        print(f"  生图: {'启用' if image_generation else '关闭'}")
        print(f"  手机/App 远程控制: {'启用' if remote_connections else '关闭'}")
        if not ask_yes_no("确认写入？", True):
            print("已取消，未修改 config.toml。")
            return 0

    updated, changed = configure_codex.update_codex_config(
        original,
        catalog=catalog_path,
        model=model,
        provider_base_url=provider_url,
        env_key=env_key,
        image_generation=image_generation,
        remote_connections=remote_connections,
    )
    configure_codex.validate_toml(updated)
    backup = None
    if changed:
        if config_path.exists():
            backup = configure_codex.backup_config(config_path)
        configure_codex.write_atomic(config_path, updated)

    print(f"Configured: {config_path}")
    if backup:
        print(f"Backup: {backup}")
    print(f"API Key 不会写入 config.toml；启动 Codex 前请设置环境变量 {env_key}：")
    print(f'  macOS / Linux:      export {env_key}="sk-..."')
    print(f'  Windows PowerShell: $env:{env_key} = "sk-..."')
    print("安装/配置完成，请重启 Codex。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
