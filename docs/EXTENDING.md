# 开发者扩展与维护指南

本指南面向接手本项目的开发者，介绍常见维护与二次开发场景的标准做法。

---

## 1. 为 DoL 新增的特殊文件添加提取规则

绝大多数新增剧情 `.twee` 与常规 `.js` 文件会被通用提取器自动处理，无需任何配置。
仅当上游新增**纯数据表文件**或**特殊格式文件**出现漏提/误提时，请按如下步骤处理：

### 第一步：用单文件调试脚本定位问题

```bash
uv run test.py degrees-of-lewdity-master/game/你的目标文件.twee
```

### 第二步：在 `src/extractors/rules.py` 追加声明式规则

打开 [src/extractors/rules.py](../src/extractors/rules.py)，向 `DEFAULT_TWEE_RULES` 或 `DEFAULT_JS_RULES` 追加一条 `FileRule`：

```python
from .base import BlockRange, FileRule

# 示例 1：仅提取某纯数据文件中的特定字段（only 模式）
FileRule(
    pattern="base-system/new-data-table.js",
    mode="only",
    include_contains=("displayName:", "description:"),
    description="新版本数据表仅提取展示名与描述",
)

# 示例 2：在通用提取结果上补充一段区间或关键字（extend 模式）
FileRule(
    pattern="overworld-town/loc-newshop/*.twee",
    mode="extend",
    include_contains=("<<customShopWidget",),
    exclude_contains=("debug_internal_key",),
    block_ranges=(
        BlockRange(start="<<set _shopLines to [", end="]>>", include_boundaries=False),
    ),
    description="新商店场景自定义宏与词库区间",
)

# 示例 3：跳过完全不含文本的文件（skip 模式）
FileRule(
    pattern="04-Variables/internal-lookup.twee",
    mode="skip",
    include_set_run_macros=False,
    description="内部映射表，无需汉化",
)
```

> `pattern` 支持相对于 `game/` 的 POSIX 风格 glob（含子目录自动后缀匹配），跨 Windows / Linux 行为完全一致。

### 第三步：补充单元测试

在 [tests/test_extractors.py](../tests/test_extractors.py) 中加入最小复现样本，确保后续重构不回退。

---

## 2. 注册全新的文件格式提取器

如需扩展支持 `.css`、`.json` 或第三方 Mod 专用文本格式：

1. 在 `src/extractors/` 下新建模块并继承 `BaseExtractor`，实现 `extract_mask(self, lines: list[str], filepath: Path) -> list[bool]`；
2. 在 [src/extractors/__init__.py](../src/extractors/__init__.py) 的 `create_default_registry()` 中调用 `registry.register(MyExtractor())`；
3. 如需参与 Git 增量 diff，在 [src/git_source.py](../src/git_source.py) 的 `TRACKED_SUFFIXES` 中添加该后缀。

---

## 3. 指向自己的 Fork 仓库或自定义工作流

如果维护者无权直接触发 `Lyoko-Jeremie/DoLModLoaderBuild` 或希望在个人 Fork 中测试工作流，只需在 `.env` 中覆写仓库与工作流文件名，**无需修改任何 Python 代码**：

```dotenv
MODLOADER_REPO_SLUG=YourUser/DoLModLoaderBuild
MODLOADER_WORKFLOW_FILE=Build-Html-Package.yml
MODLOADER_WORKFLOW_REF=main

I18N_REPO_SLUG=YourUser/DoL-I18n-Build
I18N_WORKFLOW_FILE=Build-I18N-Json.yml
I18N_WORKFLOW_REF=main

RELEASE_REPO_SLUG=YourUser/Degrees-of-Lewdity-Chinese-Localization
RELEASE_REPO_DIR=C:\path\to\your\local\Degrees-of-Lewdity-Chinese-Localization
```

如果只需要复用上游已构建好的 ModLoader Release，只需在命令中加上 `--skip-modloader-trigger` 即可自动跳过触发并直接下载最新成品。

---

## 4. 修改下载页 UI 样式

下载页已从 Python 源码中彻底解耦至独立文件 [data/templates/download.html](../data/templates/download.html)：

- 直接编辑该 HTML/CSS/JS 文件即可调整界面样式；
- 保留 `{{ changelog }}` 与 `{{ download_table }}` 两个占位符；
- 修改后执行 `uv run main.py update-download-html` 即可重新渲染至发布仓库 `.github/pwa/download.html`。

---

## 5. 向后兼容说明

为了不破坏旧脚本与已有使用习惯，以下入口均保留了兼容层并已全部指向新架构：

- `src/consts.py` → 代理至 `src/config.py`
- `src/parse_text.py` → 代理至 `src/extractors/`
- `src/project_dol.py` → 代理至 `src/git_source.py` + `src/dict_pipeline.py`
- `src/tools/build_release/run_*.py`、`src/tools/process_changelog/main.py` → 薄封装调用 `src/pipeline.py` 与 `src/release/`

新开发的功能请直接面向 `src/config.py`、`src/extractors/`、`src/pipeline.py` 与 `src/release/` 编写。
