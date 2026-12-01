"""声明式文件级提取规则清单。

大部分 ``.twee`` 与 ``.js`` 文件已由通用提取器自动处理；本文件仅记录少数结构特殊的
数据表或配置型文件的覆盖规则（使用相对于 ``game/`` 目录的 glob 模式）。

后续维护者如遇新版 DoL 新增特殊数据文件，只需在对应列表中追加一条 :class:`FileRule`
即可，无需修改解析器核心逻辑。
"""

from __future__ import annotations

from .base import BlockRange, FileRule

DEFAULT_TWEE_RULES: list[FileRule] = [
    # ===== 仅提取展示字段与 <<set>>/<<run>> 宏的数据/初始化文件 =====
    FileRule(
        pattern="base-system/persistent-npcs.twee",
        mode="only",
        include_contains=(
            "<<set _brdes",
            ".breastdesc",
            ".breastsdesc",
            ".penisdesc",
        ),
        exclude_contains=(
            "<<if ",
            "<!--",
            "-->",
        ),
        include_set_run_macros=True,
        description="持久化 NPC 定义：提取所有非注释 <<set>>/<<run>> 宏与展示描述赋值",
    ),
    # ===== 纯数据/配置型 Twee 文件（only 模式，避免大量内部标识噪音） =====
    FileRule(
        pattern="04-Variables/canvasmodel-example.twee",
        mode="only",
        include_contains=("<<link [[",),
        description="CanvasModel 示例仅需提取链接文本",
    ),
    FileRule(
        pattern="04-Variables/pregnancyVar.twee",
        mode="only",
        include_contains=('"name": ',),
        description="怀孕变量定义仅提取 name 字段",
    ),
    FileRule(
        pattern="04-Variables/hair-styles.twee",
        mode="only",
        include_contains=("name_cap",),
        description="发型定义表仅提取 name_cap 字段",
    ),
    FileRule(
        pattern="base-clothing/images.twee",
        mode="only",
        include_contains=("<span ",),
        description="服装图像渲染文件仅提取 span 文案",
    ),
    FileRule(
        pattern="base-clothing/init.twee",
        mode="only",
        include_contains=("desc:", "V.outfit = ", 'word:"', 'name: "'),
        description="服装初始化表仅提取描述与名称",
    ),
    FileRule(
        pattern="base-combat/npc-generation.twee",
        mode="only",
        include_contains=(
            "<span ",
            "<<set $NPCList[_n].fullDescription",
            "<<set $NPCList[_n].breastdesc",
        ),
        description="NPC 生成逻辑仅提取描述字段与 span",
    ),
    FileRule(
        pattern="base-combat/npc-damage.twee",
        mode="only",
        include_contains=(
            "<span ",
            "<<set $NPCList[_n].fullDescription",
            "<<set $NPCList[_n].breastdesc",
        ),
        description="NPC 伤害逻辑仅提取描述字段与 span",
    ),
    FileRule(
        pattern="base-combat/images.twee",
        mode="only",
        include_contains=("if $NPCList[$_target",),
        description="战斗图像文件仅提取目标分支文案",
    ),
    FileRule(
        pattern="base-system/bodywriting-objects.twee",
        mode="only",
        include_contains=("writing: ", "special: ", "sprites: "),
        description="身体涂鸦对象表",
    ),
    FileRule(
        pattern="base-system/fame.twee",
        mode="only",
        include_contains=("<<set $_output",),
        description="名声文案仅来自 $_output 赋值",
    ),
    FileRule(
        pattern="base-system/images.twee",
        mode="only",
        include_regexes=(r'<span.*?>["\w]',),
        description="系统图像文件仅提取带文本的 span",
    ),
    FileRule(
        pattern="base-system/mobileStats.twee",
        mode="only",
        include_contains=("<span>",),
        description="移动端状态栏仅提取 span",
    ),
    FileRule(
        pattern="base-system/name-list.twee",
        mode="only",
        include_prefixes=('"',),
        description="随机姓名列表",
    ),
    FileRule(
        pattern="base-system/plant-objects.twee",
        mode="only",
        include_contains=("plural:", "singular:"),
        description="植物对象单复数名称",
    ),
    FileRule(
        pattern="base-system/stat-changes.twee",
        mode="only",
        include_contains=("<span ",),
        description="数值变动提示仅含 span",
    ),
    FileRule(
        pattern="base-system/time.twee",
        mode="only",
        include_contains=("<span ",),
        description="时间显示仅含 span",
    ),
    FileRule(
        pattern="base-system/tips.twee",
        mode="only",
        include_prefixes=('"', "<h3>", "<<link"),
        description="加载提示列表",
    ),
    FileRule(
        pattern="flavour-text-generators/ez-thesaurus.twee",
        mode="only",
        block_ranges=(
            BlockRange(start="<<set _possibilities to [", end="]>>", include_boundaries=False),
        ),
        description="同义词生成器词库区间",
    ),
    FileRule(
        pattern="flavour-text-generators/body-comments.twee",
        mode="only",
        include_contains=("<<Penisremarkquote>>", "_output_line"),
        block_ranges=(
            BlockRange(start="<<set ", end="]>>", include_boundaries=False, match_mode="startswith"),
        ),
        description="身体评价词库区间",
    ),
    FileRule(
        pattern="flavour-text-generators/exhibitionism.twee",
        mode="only",
        include_contains=("_output_line",),
        block_ranges=(
            BlockRange(
                start="<<set _seatedflashcrotchunderskirtlines to [",
                end="]>>",
                include_boundaries=False,
            ),
        ),
        description="暴露评价词库区间",
    ),
    # ===== 在通用提取器上做轻量增补的特殊 Twee 文件（extend 模式） =====
    FileRule(
        pattern="04-Variables/variables-static.twee",
        mode="extend",
        include_contains=("setup.breastsizes", '"name": "', '"message": "'),
        block_ranges=(
            BlockRange(start="<<set setup.", end="}>>", include_boundaries=False, match_mode="startswith"),
        ),
        description="静态变量表中的展示字典",
    ),
    FileRule(
        pattern="base-system/nicknames.twee",
        mode="extend",
        include_contains=(".includes(_text_output)", "_text_output.includes", "_names.push", "_pre.push"),
        block_ranges=(
            BlockRange(start="<<set ", end="]>>", include_boundaries=False, match_mode="startswith"),
        ),
        description="昵称词库（含 _names.push / _pre.push 动态追加昵称）",
    ),
    FileRule(
        pattern="base-combat/speech.twee",
        mode="extend",
        include_prefixes=('"', "`", "[", "<<default>>", "<<He>> ", "<<bHe>> ", "<<His>> "),
        include_regexes=(r"<<case \d",),
        block_ranges=(
            BlockRange(start="<<set ", end="]>>", include_boundaries=True, match_mode="startswith"),
        ),
        description="战斗台词表",
    ),
    FileRule(
        pattern="base-combat/*generation.twee",
        mode="extend",
        block_ranges=(
            BlockRange(start="set _d to", end="]>>", include_boundaries=False, match_mode="contains"),
        ),
        description="战斗生成描述数组",
    ),
    FileRule(
        pattern="base-combat/tentacles.twee",
        mode="extend",
        include_contains=('{"desc":', "_tentacledata.desc", "fullDesc.includes"),
        description="触手描述字典",
    ),
]

DEFAULT_JS_RULES: list[FileRule] = [
    # ===== 明确跳过的第三方压缩库 / 纯技术基础设施 JS =====
    FileRule(
        pattern="*.min.js",
        mode="skip",
        description="第三方压缩脚本库，不含游戏可译文本",
    ),
    FileRule(
        pattern="03-JavaScript/00-libs/tinycolor.js",
        mode="skip",
        description="第三方颜色计算库",
    ),
    FileRule(
        pattern="03-JavaScript/external/iro.js",
        mode="skip",
        description="第三方取色器组件库",
    ),
    FileRule(
        pattern="00-framework-tools/00-namespace/namespace.js",
        mode="skip",
        description="命名空间注册工具，仅含开发者报错日志",
    ),
    # ===== 纯数据/配置型 JS 文件（only 模式） =====
    FileRule(
        pattern="01-config/sugarcubeConfig.js",
        mode="only",
        include_contains=("versionName:", "<a"),
        description="SugarCube 配置仅提取版本名与页脚链接",
    ),
    FileRule(
        pattern="04-Variables/colours.js",
        mode="only",
        include_contains=('name_cap: "', 'name: "'),
        description="颜色定义表",
    ),
    FileRule(
        pattern="03-JavaScript/furniture.js",
        mode="only",
        include_contains=("nameCap: ", "description: "),
        description="家具定义表",
    ),
    FileRule(
        pattern="03-JavaScript/eyes-related.js",
        mode="only",
        include_contains=("sentence += ", '"."'),
        description="眼睛描述拼接",
    ),
    FileRule(
        pattern="03-JavaScript/colour-namer.js",
        mode="only",
        include_contains=(
            'return "',
            'main = "',
            'main === "',
            'colour = "',
            "`rgb",
            "aux = ",
            "= aux",
        ),
        description="颜色命名算法文案",
    ),
    FileRule(
        pattern="external/color-namer.js",
        mode="only",
        block_ranges=(BlockRange(start="var colors = {", end="}", include_boundaries=False),),
        description="外部颜色命名词表",
    ),
    FileRule(
        pattern="03-JavaScript/time.js",
        mode="only",
        include_contains=(
            "const monthNames",
            "const daysOfWeek",
            "formattedDate",
            "zh-CN",
            "ordinalSuffixOf",
        ),
        description="日期与星期名称",
    ),
    FileRule(
        pattern="04-Pregnancy/children-story-functions.js",
        mode="only",
        include_contains=("const wordList", "wordList.push"),
        description="儿童故事词表",
    ),
    FileRule(
        pattern="loc-forestshop/shop-hunt-functions.js",
        mode="only",
        block_ranges=(
            BlockRange(
                start="function shopHuntLocName(loc, ...args) {",
                end="window.shopHuntLocName = shopHuntLocName;",
                include_boundaries=True,
            ),
        ),
        description="森林商店地点名称映射函数",
    ),
    FileRule(
        pattern="05-renderer/30-canvasmodel-editor.js",
        mode="only",
        include_contains=("CombatEditor.create", "CombatEditor.Create", "textContent"),
        description="CanvasModel 编辑器文案",
    ),
    FileRule(
        pattern="special-masturbation/macros-masturbation.js",
        mode="only",
        include_contains=("namecap", "name : name"),
        description="自慰宏名称映射",
    ),
    # ===== 在通用 JS 提取器基础上增补的规则（extend 模式） =====
    FileRule(
        pattern="01-setup/weather-descriptions.js",
        mode="extend",
        include_contains=('"', "'", "`"),
        description="天气描述全量字符串",
    ),
    FileRule(
        pattern="04-Variables/shop.js",
        mode="extend",
        include_contains=('"',),
        description="商店配置字符串",
    ),
    FileRule(
        pattern="03-JavaScript/ingame.js",
        mode="extend",
        include_contains=(
            'return i + "st";',
            'return i + "nd";',
            'return i + "rd";',
            'return i + "th";',
            "names",
            "ordinals",
            "group",
            "Group",
            "Alternative",
            "alternative",
        ),
        block_ranges=(
            BlockRange(
                start='function hasSharpSenses(sense = "any") {',
                end="window.hasSharpSenses = hasSharpSenses;",
                include_boundaries=True,
            ),
        ),
        description="游戏内通用辅助函数（序数词、感官与配方分组）",
    ),
    FileRule(
        pattern="base-clothing/clothing-*.js",
        mode="extend",
        block_ranges=(
            BlockRange(
                start="function specialClothesUnlockText(toUnlock, group) {",
                end="function getSpecialSets(filterfn = null) {",
                include_boundaries=True,
            ),
        ),
        description="特殊服装解锁提示文案函数",
    ),
    FileRule(
        pattern="03-JavaScript/bedroom-pills.js",
        mode="extend",
        include_contains=(
            "hpi_name_",
            "hpi_auto_label",
            "hpi_take_pills",
            '"Effective for "',
            "item.autoTake() ?",
            "return this.autoTake()",
            "${itemName}",
        ),
        description="卧室药片交互 UI 文案",
    ),
    FileRule(
        pattern="03-JavaScript/sexShopMenu.js",
        mode="extend",
        include_contains=("${item.owned()", "Buy it", "Make a gift for :"),
        description="成人商店菜单文案",
    ),
    FileRule(
        pattern="03-JavaScript/ui.js",
        mode="extend",
        include_contains=('women = "', "men = ", "text ="),
        block_ranges=(BlockRange(start="text =", end="break;", include_boundaries=False),),
        description="通用 UI 文本构造",
    ),
    FileRule(
        pattern="03-JavaScript/npc-compressor.js",
        mode="extend",
        include_contains=("const plant =", "const man ="),
        block_ranges=(
            BlockRange(start="DescList", end=";", include_boundaries=False, match_mode="contains"),
            BlockRange(start="descList", end=";", include_boundaries=False, match_mode="contains"),
        ),
        description="NPC 压缩描述词表",
    ),
]


__all__ = ["DEFAULT_JS_RULES", "DEFAULT_TWEE_RULES"]
