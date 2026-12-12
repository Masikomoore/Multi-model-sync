# Changelog

## 2026-12-12

- 新增执行前第一步「本机客户端 API Key 分组校验」（`scripts/key_group.py`，同时接入 `sync_catalog.py`、`setup_codex.py`、`install.sh`、`install.ps1` 与 `SKILL.md`）：自动读取本机 Codex 客户端配置的 Key（支持 `config.toml` 的 `env_key`/`experimental_bearer_token`、`openai_base_url`、环境变量、`~/.codex/.env`、`auth.json`），通过 `GET /v1/sub2api/billing?include=group`（回退 `/v1/usage`）验证是否属于目标分组（默认 `GPT-STABLE`）；若不匹配则读出实际分组与平台，交互模式让用户选择切换到实际分组、保留目标分组或中止，非交互/Codex 对话模式返回退出码 `3` 与实际分组详情等待用户确认后再继续执行。
- 默认域名统一更新为 `https://xcli.si/pricing`，区域网关更新为 `https://us.xcli.si` / `https://jp.xcli.si`，默认分组更新为 `GPT-STABLE`。
- 按 `xcli.si` 最新 Codex 文档改用 `env_key` 认证：生成 `[model_providers.xcli]`（`name = "Xcli"`、`base_url = "https://<region>.xcli.si/v1"`、`env_key = "XCLI_API_KEY"`、`wire_api = "responses"`）与顶层 `preferred_auth_method = "apikey"`，不再向 `config.toml` 写入明文 `experimental_bearer_token` 或旧版 `x-openai-actor-authorization` 头；重复安装时仍兼容保留已有 `xcli` / `xclis_ai` 配置。
- 更新 `assets/catalog-template.json` 与 `TEMPLATE_PREFIXES`，补齐 `gpt-6.3-astra`、`gpt-6.2-sol`、`gpt-6.2-astra`、`gpt-6.1-terra`、`gpt-reserve`、`gemini-4-carbon`、`gemini-4-neon`、`gemini-4-hydrogen`、`kimi-k3.1-pro`、`deepseek-v4.1-flash-1017` 模板与 `gpt-6.` / `gemini-4-` 前缀规则，并补充 `gemini-3-pro-image` / `grok-imagine-image` 图像前缀。
- 修复 `find_template()` 优先级缺陷：精确模板与同族前缀优先于 `--template-slug`，`--template-slug` 仅在无同族模板匹配时作为兜底，不再误覆盖其他模型族；新克隆条目强制设为 `visibility: list`，并在精确模板匹配且接口未提供别名时保留模板 `display_name`。
- 修复 `setup_codex.py` 在选择默认模型时未过滤 `visibility: hide` 下架模型的问题，推荐默认模型更新为 `gpt-6.2-sol`。

## 2026-10-06

- 普通同步把 xclis 分组里已经下架的非图像模型设为 `visibility: hide`，不再出现在选择列表。模型重新上架后恢复为 `list`。
- `--prune` 仍然直接删除这些条目。来源列表缩减超过一半时，隐藏和删除都会停止。
- 在安装模板中加入 `glm-5.3`。参数来自智谱官网：仅文本、1M 上下文（1048576）、思考档 `low`/`high`/`max`，默认 `max`。
- 同步时如果本地目录没有同族模板，会使用安装模板里的对应条目。已有目录因此可以直接同步 `glm-5.3`。

## 2026-10-05

- 增加 xclis 模型同步触发。Codex 显式调用为 `$xclis-sync`。
- 「同步xclis模型」「更新xclis模型」「升级xclis模型」按技能描述隐式触发同一套目录同步。
- 记录当前 Codex CLI 会拒绝未知斜杠命令 `/xclis-sync`。安装目录仍是 `~/.codex/skills/codex-model-sync`。
