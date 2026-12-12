# 一个方便的第三方中转站综合模型接入codex的工具

一个可安装到 Codex 的 Skill，帮助用户快速接入第三方 AI 中转站，自动配置 Codex 的 provider、自定义模型目录和默认模型，并持续同步更新中转站模型变化，无需手工编辑 `config.toml` 或模型 JSON。

本仓库以 **xclis 中转站** 作为完整案例，默认同步 xclis 的 GPT 稳定组。其他中转站可以通过替换来源地址、分组和平台参数接入；如果返回数据结构不同，只需改造模型采集适配部分，不需要重写 Codex 配置向导。

## 工具主旨

让用户第一次安装时就能完成：

1. 选择并接入第三方中转站；
2. 自动同步中转站提供的自定义模型；
3. 从已同步模型中选择 Codex 默认模型；
4. 自动写入 Codex provider 和 `model_catalog_json` 配置；
5. 后续重复运行时继续同步模型变化，同时保留已有账号和 provider 配置。

## 特性

- **执行前先验 Key 分组**：每次同步或安装向导第一步会自动检测本机 Codex 客户端当前使用的 API Key（从 `config.toml`、`env_key` / 环境变量、`~/.codex/.env`、`auth.json` 读取）是否属于目标分组（默认 `GPT-STABLE`）；若不一致，会读出该 Key 的实际分组与平台，让用户决定切换为实际分组、保留目标分组还是中止更换 Key，确认切换后再继续后续任务。
- 优先读取中转站公开 JSON 接口，不依赖页面 DOM 抓取。
- 默认只执行 dry-run；只有显式传入 `--apply` 才会写入本地目录。
- 保留已有模型的完整配置；新模型只从同族模板克隆，不猜测上下文、工具或推理能力。
- 默认排除图像计费模型。
- 分组里已经下架的模型会在同步时改成 `visibility: hide`，不再出现在选择列表；重新上架后恢复为 `list`。
- `--prune` 仍是显式删除开关，用于把本地目录完整镜像为指定分组。
- 更新前自动生成时间戳备份，并使用原子替换写入。
- 支持使用 `--payload` 导入已捕获的 JSON，便于测试或需要浏览器会话的中转站。
- 安装时自动把 Codex 的 `config.toml` 指向模型目录，避免只安装 Skill 但 Codex 不加载自定义模型。
- 首次安装时提供交互式向导：同步模型、选择默认模型、选择 US/JP 中转站、配置 `env_key` 认证环境变量名和功能开关。
- xclis 只是默认案例，不是功能边界；可通过 `--source-url`、`--group`、`--platform` 或 `--payload` 接入其他兼容中转站。

## 安装

在 macOS/Linux 上执行：

```bash
./install.sh
```

默认安装到：

```text
~/.codex/skills/codex-model-sync
```

也可以指定安装目录：

```bash
CODEX_HOME=/custom/codex ./install.sh
```

如果要使用已有的其他目录：

```bash
./install.sh --catalog /path/to/custom-models.json
```

安装脚本会创建模型目录，并在 `${CODEX_HOME}/config.toml` 中写入：

```toml
model_catalog_json = "/absolute/path/to/.codex/model-catalogs/custom-models.json"
```

如果原来已有这项配置，安装脚本默认保留现有目录；只有未配置时才写入默认目录。使用 `--catalog` 或 `CODEX_MODEL_CATALOG` 时会显式切换目录，并先创建带时间戳的配置备份；其他配置内容保持不变。

安装后重启 Codex，使 Skill 被重新发现并重新加载模型目录。

### Windows 安装

在 PowerShell 中执行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```

Windows 默认使用 `$env:CODEX_HOME`；未设置时使用当前用户目录下的 `.codex`，通常是：

```text
C:\Users\<用户名>\.codex
```

也可以显式指定目录和模型：

```powershell
.\install.ps1 `
  -Catalog "$env:USERPROFILE\.codex\model-catalogs\custom-models.json" `
  -ProviderRegion us `
  -Model gpt-6.2-sol
```

非交互安装：

```powershell
.\install.ps1 -NonInteractive -ProviderRegion us -Model gpt-6.2-sol -EnvKey XCLI_API_KEY
$env:XCLI_API_KEY = "sk-..."
```

如果 Python 启动器没有加入 PATH，可设置：

```powershell
$env:PYTHON = "C:\Path\To\python.exe"
```

PowerShell 入口只负责复制文件、定位 Python 和转发参数，实际配置逻辑仍由 Python 脚本执行。也可以直接运行 `scripts\setup_codex.ps1`、`scripts\sync_catalog.ps1` 或 `scripts\configure_codex.ps1`。

### 首次安装向导

首次安装会：

1. **第一步校验本机客户端当前 API Key 所属分组**：核对是否为 `GPT-STABLE`，若不是则展示实际分组并让用户决定是否切换到正确分组（若本机尚未配置 Key，可临时隐藏输入验证或选择跳过）；
2. 使用确认后的分组（默认 xcli.si `GPT-STABLE / openai`）同步模型；
3. 在同步后的可见模型列表中选择默认模型（推荐 `gpt-6.2-sol`）；
4. 选择北美 `https://us.xcli.si` 或亚洲 `https://jp.xcli.si`；
5. 确认存放 API Key 的环境变量名（默认 `XCLI_API_KEY`，写入 `[model_providers.xcli]` 的 `env_key` 与顶层 `preferred_auth_method = "apikey"`）；
6. 询问是否启用生图和手机/App 远程控制相关配置；
7. 展示摘要，确认后备份并更新 `config.toml`。

API Key 不会写入 `config.toml`、模型目录或命令行参数。配置完成后，在运行 Codex 的终端设置环境变量即可：

```bash
export XCLI_API_KEY="sk-..."
```

已有 `xcli`（或旧版 `xclis_ai`）配置时，重复运行安装脚本只同步模型并保留现有 provider 配置。需要切换到新版配置或重新选择时：

```bash
./install.sh --reconfigure
```

非交互安装示例：

```bash
./install.sh \
  --non-interactive \
  --model gpt-6.2-sol \
  --provider-region us \
  --env-key XCLI_API_KEY
```

也支持 `CODEX_DEFAULT_MODEL`、`CODEX_PROVIDER_ENV_KEY`、`CODEX_IMAGE_GENERATION` 和 `CODEX_REMOTE_CONNECTIONS` 环境变量。

`features.image_generation` 和 `features.remote_connections` 属于版本相关配置，向导只在用户确认后写入。

## 模型同步更新指令

在 Codex 对话里用下面任一方式刷新已安装的 xclis 模型目录：

- `$xclis-sync`
- 同步xclis模型
- 更新xclis模型
- 升级xclis模型

`$xclis-sync` 是 Codex 的显式技能调用。技能名来自 `SKILL.md` 的 `name`。三条中文会按技能描述隐式触发同一套同步：先 dry-run，只有用户要求应用时才写入目录，然后需要重启 Codex。

当前 Codex CLI 没有用户自定义斜杠命令。单独输入 `/xclis-sync` 会得到 `Unrecognized command '/xclis-sync'`，请求到不了这个技能。把这句话写进普通消息里时，描述匹配仍然可以触发同步。

安装目录保持 `~/.codex/skills/codex-model-sync`。修改技能说明后重启 Codex，新的名称和触发词才会被重新加载。

## 使用

先执行 dry-run：

```bash
~/.codex/skills/codex-model-sync/scripts/sync_catalog.sh \
  --source-url https://xcli.si/pricing \
  --group 'GPT-STABLE' \
  --platform openai \
  --catalog "${CODEX_HOME:-$HOME/.codex}/model-catalogs/custom-models.json"
```

确认差异后应用：

```bash
~/.codex/skills/codex-model-sync/scripts/sync_catalog.sh \
  --source-url https://xcli.si/pricing \
  --group 'GPT-STABLE' \
  --platform openai \
  --catalog "${CODEX_HOME:-$HOME/.codex}/model-catalogs/custom-models.json" \
  --apply
```

普通同步会把分组中已不存在的模型设为 `visibility: hide`，配置仍留在文件里。模型重新回到分组后，下一次同步会把它改回 `list`。

如果要直接删除这些模型：

```bash
.../sync_catalog.sh ... --apply --prune
```

`--prune` 使用前应先查看 dry-run 的删除列表。

## 参数

| 参数 | 说明 |
| --- | --- |
| `--source-url` | 中转站定价页、公开 JSON 地址或 API 基地址 |
| `--group` | 精确分组名称 |
| `--platform` | 可选平台过滤，例如 `openai` |
| `--catalog` | Codex 自定义模型文件，默认 `~/.codex/model-catalogs/custom-models.json` |
| `--payload` | 使用本地 JSON 响应文件，不联网请求 |
| `--apply` | 写入目录；省略时为 dry-run |
| `--prune` | 删除分组中不存在的本地模型；省略时只把它们设为 `hide` |
| `--include-image` | 包含图像计费模型 |
| `--exclude-model` | 额外排除模型；可重复传入，默认排除四个已配置模型 |
| `--template-slug` | 同族模板缺失时的兜底模板，可重复传入（不会覆盖已匹配到的同族模板） |
| `--codex-home` | Codex 配置目录，默认 `~/.codex`（用于第一步读取本机客户端配置） |
| `--config` | 指定 `config.toml` 路径 |
| `--provider-url` | 覆盖第一步 Key 分组校验所使用的中转网关地址 |
| `--env-key` | 指定存放中转 API Key 的环境变量名（默认 `XCLI_API_KEY`） |
| `--skip-key-check` | 跳过第一步本机 Key 分组校验 |
| `--switch-to-key-group` | 非交互模式下，若 Key 分组不一致则自动切换到 Key 的实际分组并继续 |
| `--allow-group-mismatch` | 非交互模式下，即使 Key 分组不一致仍继续按 `--group` 执行 |
| `--non-interactive` | 禁用交互提示（分组不一致时返回退出码 `3` 等待用户确认） |
| `--json` | 输出机器可读 JSON |

也可以只重新配置 Codex，而不复制 Skill：

```bash
~/.codex/skills/codex-model-sync/scripts/configure_codex.sh
```

## 安全行为

- 拉取价格与模型列表只请求公开 JSON 接口，不提交任何 Cookie、API Key 或 Bearer Token。
- 第一步 Key 分组校验仅向已配对的 HTTPS 中转网关发起只读请求（`GET /v1/sub2api/billing?include=group`，旧网关回退 `GET /v1/usage`）；API Key 不会打印到终端、写入日志、写入模型目录或 `config.toml`，也不会在未配置中转 `OPENAI_BASE_URL` 时把官方 `OPENAI_API_KEY` 发往中转站。可通过 `--skip-key-check` 显式关闭。
- 分组不存在、匹配多个平台、模型为空、模型重复或新模型缺少安全模板时会停止。
- 来源列表比当前非图像模型少过一半时会停止，避免异常接口把大量模型隐藏或删除。
- 每次应用都会生成类似以下备份：

```text
custom-models.json.bak-20261212-120000-GPT-STABLE
```

回滚：

```bash
cp /path/to/custom-models.json.bak-YYYYMMDD-HHMMSS-group \
   /path/to/custom-models.json
```

应用后重启 Codex。

## 开发与验证

本项目只使用 Python 标准库：

```bash
python3 scripts/test_key_group.py
python3 scripts/test_sync_catalog.py
python3 scripts/test_configure_codex.py
python3 scripts/test_setup_codex.py
python3 scripts/test_windows_entrypoints.py
python3 -m py_compile scripts/*.py
```

Skill 结构校验：

```bash
python3 ~/.codex/skills/.system/skill-creator/scripts/quick_validate.py .
```

## 目录结构

```text
.
├── SKILL.md
├── agents/openai.yaml
├── references/
│   ├── catalog-schema.md
│   └── research-brief.md
├── assets/
│   └── catalog-template.json
├── scripts/
│   ├── configure_codex.py
│   ├── configure_codex.sh
│   ├── configure_codex.ps1
│   ├── key_group.py
│   ├── test_configure_codex.py
│   ├── test_key_group.py
│   ├── setup_codex.py
│   ├── setup_codex.sh
│   ├── setup_codex.ps1
│   ├── sync_catalog.ps1
│   ├── test_setup_codex.py
│   ├── test_windows_entrypoints.py
│   ├── sync_catalog.py
│   ├── sync_catalog.sh
│   └── test_sync_catalog.py
├── install.sh
├── install.ps1
├── LICENSE
└── README.md
```
