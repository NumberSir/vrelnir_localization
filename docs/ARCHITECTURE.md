# 系统架构与重构设计文档

本文档面向后续维护者，说明 `vrelnir_localization` 重构后的模块划分、数据流向、核心机制以及历史遗留问题的根因与修复方案。

---

## 1. 整体流水线架构

```mermaid
flowchart LR
    S1["Stage 1: sync-source\n(src/git_source.py)\nGit 克隆/增量拉取 & Diff"]
    S2["Stage 2: extract\n(src/extractors/ + dict_pipeline.py)\n语法感知提取 -> 生肉 CSV & JSON"]
    S3["Stage 3: sync-paratranz\n(paratranz.py + dict_pipeline.py)\n先下载现有译文 -> 比对合并(保留key/归档失效与移除) -> 精准更新 Paratranz"]
    PT["Paratranz 在线人工翻译"]
    S4["Stage 4: export-i18n / merge-dicts\n(paratranz.py + dict_pipeline.py)\n再次下载完整译文 -> 合并校验 -> i18n.json"]
    S5["Stage 5: build-release\n(workflows.py + release/packager.py)\n触发 Actions -> 下载 -> 打包 ZIP/APK"]
    S6["Stage 6: publish-release\n(release/credits, download_page, publisher)\n更新名单/网页/日志 -> GitHub Release"]

    S1 --> S2 --> S3 --> PT --> S4 --> S5 --> S6
```

所有阶段均由 [pipeline.py](../src/pipeline.py) 中的 `LocalizationPipeline` 编排，并经由 [cli.py](../src/cli.py) 暴露为独立命令与一键组合命令。

---

## 2. 核心模块职责

| 模块 | 职责 |
| :--- | :--- |
| [src/config.py](../src/config.py) | 单一事实来源 `Settings`，统一解析 `.env`、环境变量与派生路径，彻底消除跨文件硬编码盘符路径。 |
| [src/git_source.py](../src/git_source.py) | 封装 `git clone / fetch / checkout / pull / diff --name-status`，按分支记录 commit 并产出 `SourceDiff`。 |
| [src/extractors/](../src/extractors/__init__.py) | 可扩展提取引擎：`base.py`（抽象与注册表）、`twee.py`（通用 SugarCube2 状态机）、`javascript.py`（词法扫描器）、`rules.py`（声明式 glob 规则）。 |
| [src/dict_pipeline.py](../src/dict_pipeline.py) | 词典 CSV/JSON 写出、Paratranz 译文合并、`失效词条`/`移除文件` 归档、`orjson` 极速构建 `i18n.json`、本地覆写与编译。 |
| [src/validators.py](../src/validators.py) | 译文尖括号/方括号/事件跳转名/全角标点检查，以及基于 Acorn 的 JS 语法校验。 |
| [src/paratranz.py](../src/paratranz.py) | 异步 Paratranz REST API 客户端：列表、新建/更新文件（带并发信号量与重试）、触发导出、流式下载解压、成员拉取。 |
| [src/workflows.py](../src/workflows.py) | GitHub Actions `workflow_dispatch` 自动触发、Run ID 匹配与状态轮询等待。 |
| [src/release/](../src/release/__init__.py) | 成品构建与发布子包：`packager.py`（下载与 ZIP/APK 打包）、`credits.py`（三源贡献者采集）、`changelog.py`（日志双向转换与多渠道渲染）、`download_page.py`（独立 HTML 模板渲染）、`publisher.py`（Git 提交与 Release 发布）。 |

---

## 3. 关键历史问题根因与重构方案

### 3.1 为什么旧版 `src/tools/process_variables/main.py` 在主流程中不生效？

经过代码审计，旧版存在以下 5 个叠加缺陷：

1. **永不失效的模块级全局缓存与磁盘缓存**：`VariablesProcess.fetch_all_set_content()` 检查全局 `set_CONTENTS` 与 `setto/_set_contents.json`，而 `drop_all_dirs()` 从未清理 `setto/`，导致源码更新后仍直接返回旧版本的缓存结果。
2. **硬编码绝对路径与跨机器失效**：`_set_contents.json` 保存了生成时的绝对路径；一旦目录路径变化或切换到 `dev` 分支，`Path(item["path"]) == self._filepath` 永远为 `False`。
3. **写死源码分支目录**：`fetch_all_file_paths()` 写死了 `DIR_GAME_TEXTS_COMMON`，完全无视 `SOURCE_TYPE=dev`。
4. **单宏文件被静默丢弃**：旧代码中 `if len(all_set_contents) < 2: return` 导致只有一条 `<<set>>` 或 `<<run>>` 的 `.twee` 文件被跳过。
5. **性能瓶颈**：旧 `ParseTextTwee.pre_parse_set_run()` 在每个 `.twee` 文件处理时都重新实例化 `VariablesProcess`、重新遍历整个 `game/` 目录并线性扫描 4.8 万行 JSON。

**重构方案**：
- `TweeExtractor` 直接在内存中对当前文件的每一行执行 `is_translatable_set_or_run_line()`（线性时间正则、自动跳过注释/style/script、过滤纯数值/布尔赋值），完全移除外部缓存依赖；
- 同时修复了独立脚本 [src/tools/process_variables/main.py](../src/tools/process_variables/main.py)，改为默认实时刷新、相对 POSIX 路径、支持任意分支与单宏文件。

### 3.2 `parse_text.py` 为何难维护？重构后如何保证召回率？

旧版 `parse_text.py` 长达 1,452 行，包含 30 余个按目录/文件名分发的 `_parse_*` 方法以及十余份复制粘贴的多行注释标志位逻辑，一旦上游新增文件或改名就会漏提或报错。

**重构方案**：
- **Twee 提取器**：以统一块状态机集中处理 `/* */`、`<!-- -->`、`<style>`、`<<script>>`（自动委派给 JS 提取器）、`<<error>>`、跨行 `<<if>>`/`<<print>>`/`<<run>>`/`<<set>>`，并在 Passage 头 `::` 处强制重置块状态防止语法异常污染后续段落。
- **JS 提取器**：内置轻量逐字符词法器，准确识别单/双引号字符串、跨行模板字符串（自动捕获多行 HTML 模板）与注释（彻底修复旧版把 JSDoc 注释误提为待翻译文本的问题）。
- **声明式规则集**：少数纯数据定义文件（如颜色表、发型表、同义词表）统一收拢在 [src/extractors/rules.py](../src/extractors/rules.py)，以相对于 `game/` 的 glob 模式声明 `skip` / `only` / `extend` 规则。
- 在本地全量 923 个游戏源文件（686 个 `.twee` + 237 个 `.js`）上对比历史 196,182 条真实译文（`data/json/i18n.json`），新引擎达到 **Twee 99.89% / JS 99.3%+（剔除原误提 JSDoc 注释后）** 召回率。

### 3.3 APK 打包与 Git 仓库洁净性

旧版 `run_build.py` 会直接原地修改 `degrees-of-lewdity-master/devTools/apkbuilder/` 下的 `.bat` 与 `.js` 文件且不恢复，若源目录改为 Git 管理会导致下次 `git pull` 冲突。重构后的 [src/release/packager.py](../src/release/packager.py) 使用 `_preserve_files()` 上下文管理器在修改前自动备份并在 `finally` 中完整恢复，同时清理临时拷贝的 HTML 与 keystore 文件。

---

## 4. 数据契约（产物格式）

### 4.1 Paratranz CSV 格式
- 路径：`data/raw_dicts/<source_type>/<version>/csv/game/<rel_path>.csv`（`.js` 文件保留 `.js.csv` 后缀）
- 编码：`UTF-8 with BOM` (`utf-8-sig`)
- 列结构：`key,original[,translation]`，其中 `key = "{line_number}_{version_suffix}|"`

### 4.2 DoL-I18n-Mod `i18n.json` 格式
- 路径：`data/json/i18n.json`
- 结构：
  ```json
  {
    "typeB": {
      "TypeBOutputText": [
        { "f": "原文", "t": "译文", "pos": 4805, "fileName": "error.js", "js": true }
      ],
      "TypeBInputStoryScript": [
        { "f": "原文", "t": "译文", "pos": 1, "fileName": "waiting-room.twee", "pN": "Upgrade Waiting Room" }
      ]
    }
  }
  ```
- `pos` 为行首首个非空白字符相对于所属 Passage 正文起点（`.twee`）或文件起点（`.js`）的字符偏移。
