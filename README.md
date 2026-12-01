# Vrelnir Localization (`Degrees of Lewdity` 汉化自动化工具链)

面向 GitGud 游戏项目 [Degrees of Lewdity](https://gitgud.io/Vrelnir/degrees-of-lewdity) 的全流程中文本地化自动化工具链，覆盖从 **Git 源码增量同步 → 文本提取 → Paratranz 同步 → 词典合并与 `i18n.json` 生成 → 上游工作流自动构建与 ZIP/APK 打包 → 贡献者名单/下载页更新与 GitHub Release 发布** 的完整 6 阶段流水线。

---

## 核心特性

- **基于 Git 的增量源码同步**：取代旧版整包 HTTP ZIP 下载，直接使用 `git clone` / `git fetch` / `git pull` 与 `git diff --name-status`，支持精准识别变更文件并执行增量提取与增量上传。
- **可扩展的语法感知提取引擎**：彻底重构旧版 1,400+ 行按目录/文件名硬编码的 `parse_text.py`，改为「统一 Twee3/SugarCube2 块状态机 + 轻量级 JS 词法分析器 + 声明式 glob 规则集（`src/extractors/rules.py`）」。
- **彻底解决 `process_variables` 脏缓存问题**：`<<set>>` / `<<run>>` 扫描已内置于 `TweeExtractor` 内存中逐文件实时执行，无需再手动运行 `src/tools/process_variables/main.py`；独立变量统计脚本也已消除全局缓存与硬编码路径。
- **6 阶段端到端自动化 CLI**：支持单阶段独立运行或一键串联执行（`pipeline-extract` / `pipeline-release`），内置 `--dry-run` 演练与 `doctor` 环境自检。
- **全流程上游联动与发布自动化**：
  - 通过 GitHub REST API 自动触发并轮询等待 [DoL-I18n-Build](https://github.com/NumberSir/DoL-I18n-Build) 与 [DoLModLoaderBuild](https://github.com/Lyoko-Jeremie/DoLModLoaderBuild) 工作流；
  - 自动下载产物、打包普通/polyfill 版 ZIP 与签名 APK（自动备份还原 `apkbuilder` 临时补丁，保持游戏 Git 工作区洁净）；
  - 自动更新发布仓库 [Degrees-of-Lewdity-Chinese-Localization](https://github.com/Eltirosto/Degrees-of-Lewdity-Chinese-Localization) 的 `CREDITS.md`、`.github/pwa/download.html`（独立模板 + 流式 SHA256）、Discord 公告（`discord.md`）并创建 GitHub Release。

---

## 快速开始

### 1. 环境要求

- **Python 3.11+**
- **Git**（需位于系统 `PATH`）
- **[uv](https://docs.astral.sh/uv/#installation)**（推荐的依赖与环境管理工具）
- *（可选，仅构建 Android APK 时需要）* **Node.js** 与 **JDK 17**（参考游戏源码内 `devTools/apkbuilder/README-windows.txt`）

### 2. 安装依赖

```bash
uv sync
```

### 3. 配置 `.env`

复制配置模板并填写必要项（`.env` 已被 `.gitignore` 忽略，请勿提交密钥）：

```bash
cp .env.example .env
```

关键配置说明：

| 变量名 | 说明 | 所需阶段 |
| :--- | :--- | :--- |
| `SOURCE_TYPE` | 目标分支：`common`（`master`）或 `dev` | 全部 |
| `CHINESE_VERSION` | 汉化版本号，如 `1.0.2a` | 全部 |
| `PARATRANZ_TOKEN` | Paratranz API Token（[个人设置](https://paratranz.cn/users/my)） | Stage 3 / 4 / Credits |
| `GITHUB_ACCESS_TOKEN` | GitHub PAT（需 `repo` 与 `actions:write` 权限） | Stage 5 / 6 |
| `RELEASE_REPO_DIR` | 本地发布仓库 `Degrees-of-Lewdity-Chinese-Localization` 路径 | Stage 5 / 6 |
| `CORDOVA_ANDROID_KEYSTORE_*` | APK 正式签名密钥配置（缺失时自动回退 DEBUG 包） | Stage 5 (APK) |

### 4. 运行环境自检

```bash
uv run main.py doctor
```

---

## 6 阶段流水线与 CLI 命令参考

所有命令均通过 `uv run main.py <子命令>`（或安装后的 `dol-l10n <子命令>`）调用，全局支持 `--source-type {common,dev}`、`--env-file <路径>`、`--log-level {DEBUG,INFO,WARNING,ERROR}`。

### 单阶段命令

| 阶段 | 命令 | 说明 |
| :--- | :--- | :--- |
| **Stage 1** | `uv run main.py sync-source [--reclone] [--force-reset]` | 通过 Git 克隆或增量拉取 DoL 源码并记录 commit 差异 |
| **Stage 2** | `uv run main.py extract [--incremental] [--clean]` | 提取 `.twee`/`.js` 可翻译文本为本地生肉 CSV 与 JSON 词典 |
| **Stage 3** | `uv run main.py sync-paratranz [--skip-download] [--no-archives] [--delete-removed] [--dry-run]` | **先下载 Paratranz 现有汉化词典 → 与本地生肉比对合并**（保留未变词条的旧 key 与译文、分离 `失效词条` 与 `移除文件`、生成 `merge_manifest.json`）→ **再用合并结果精准更新 Paratranz**（跳过未变文件，禁止上传未合并生肉） |
| **Stage 4** | `uv run main.py export-i18n [--skip-export] [--skip-download]`（别名 `merge-dicts`） | 待译者在 Paratranz 上人工汉化完成后，再次下载最新完整译文并对齐合并生成 `data/json/i18n.json` |
| **Stage 5** | `uv run main.py build-release [--skip-i18n-trigger] [--skip-modloader-trigger] [--skip-apk] [--pre]` | 触发并等待上游工作流，下载产物并打包普通/polyfill 版 ZIP 与 APK |
| **Stage 6** | `uv run main.py publish-release [--commit-repo] [--push-repo] [--publish] [--pre] [--dry-run]` | 自动更新 `CREDITS.md` 与 `download.html`，生成 `discord.md` 并发布 GitHub Release（默认 Draft） |

### 组合一键流水线

```bash
# 阶段 1 -> 2 -> 3（同步源码 -> 提取生肉 -> 下载 Paratranz 比对合并并演练更新）
uv run main.py pipeline-extract --incremental --dry-run

# 确认无误后正式将合并后的变动与归档（失效词条/移除文件）更新至 Paratranz
uv run main.py pipeline-extract --incremental
# 如需在归档「移除文件」上传成功后自动清理 Paratranz 原路径上的旧文件，可加 --delete-removed

# （待译者在 Paratranz 上完成人工翻译与校对后）
# 阶段 4 -> 5 -> 6（下载最终译文生成 i18n.json -> 触发构建打包 -> 更新名单与下载页 -> 创建草稿 Release）
uv run main.py pipeline-release

# 若对上游 DoLModLoaderBuild 无写权限，可跳过其触发直接下载最新 Release：
uv run main.py pipeline-release --skip-modloader-trigger
```

### 辅助工具命令

```bash
# 独立更新贡献者名单 CREDITS.md
uv run main.py update-credits

# 独立渲染发布仓库 .github/pwa/download.html
uv run main.py update-download-html

# DoL 官方 DoL Changelog.txt <-> Paratranz 双向转换
uv run main.py changelog export
uv run main.py changelog apply

# 自动向发布仓库 README.md 顶部插入新版本更新日志
uv run main.py changelog prepend-readme \
  --game-version 0.5.13.5 \
  --chs-version 1.0.2a \
  --item "游戏本体更新至 v0.5.13.5" \
  --item "修复了若干文本显示问题"

# 调试单个 .twee 或 .js 文件的文本提取结果
uv run test.py degrees-of-lewdity-master/game/overworld-town/loc-street/elk.twee
```

> **提示**：首次从旧版 ZIP 解压目录切换至 Git 管理时，请执行一次 `uv run main.py sync-source --reclone`。

---

## 目录结构

```text
vrelnir_localization/
├── main.py                  # 统一 CLI 入口
├── build.py                 # CI 无交互构建入口 (GitHub Actions)
├── test.py                  # 单文件提取结果调试脚本
├── .env.example             # 环境变量配置模板
├── docs/
│   ├── ARCHITECTURE.md      # 架构设计、数据流与原问题根因说明
│   └── EXTENDING.md         # 开发者扩展与维护指南
├── data/
│   ├── templates/download.html  # 独立抽离的下载页 HTML 模板
│   ├── apk-build-tools/         # APK 构建依赖 (gradle / cmdline-tools)
│   ├── jsmodule/                # Acorn JS AST 检查器与 format.js
│   └── json/                    # commits.json 与最终产物 i18n.json
├── src/
│   ├── config.py            # 统一配置模型 (Settings)
│   ├── cli.py               # CLI 参数解析与命令分发
│   ├── pipeline.py          # 6 阶段端到端流水线编排器
│   ├── git_source.py        # Git 源码同步与增量 diff
│   ├── paratranz.py         # Paratranz 全功能异步客户端
│   ├── workflows.py         # GitHub Actions 触发与轮询等待
│   ├── dict_pipeline.py     # 词典生成、合并、i18n.json 与本地编译
│   ├── validators.py        # 译文质量与 JS AST 语法校验
│   ├── extractors/          # 可扩展文本提取引擎 (base / rules / twee / javascript)
│   └── release/             # 打包发布子包 (packager / credits / changelog / download_page / publisher)
└── tests/                   # 完整单元测试套件
```

---

## 运行测试

```bash
uv run python -m unittest discover -s tests -v
```

---

## 深入文档

- [系统架构与数据流文档](docs/ARCHITECTURE.md)
- [维护者扩展指南（新增提取规则 / 自定义工作流）](docs/EXTENDING.md)

---

## 版本号规范

汉化版本号结构为 `x.y.z[a|b|r]`（如 `1.0.2a`），完整发布 Tag 为 `v{游戏版本号}-chs-{汉化版本号}`（如 `v0.5.13.5-chs-1.0.2a`）：

1. 后缀含义：`a` (alpha，已译完但可能存在漏提或润色不足) / `b` (beta，无漏提) / `r` (release，充分润色)。
2. 游戏发生大/中版本更新（如 `0.5.12` → `0.5.13`）：汉化版本号重置为 `1.0.0a`。
3. 游戏发生小版本修订（如 `0.5.13.0` → `0.5.13.5`）：第一位加一（`1.0.0a` → `2.0.0a`）。
4. 定期例行更新：第二位加一（`1.0.0a` → `1.1.0a`）。
5. 紧急热修复：第三位加一（`1.0.0a` → `1.0.1a`）。
6. 预览/内测版：末尾追加 `-pre`（使用 `--pre` 自动附加）。
