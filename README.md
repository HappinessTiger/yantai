# 砚台（Yantai）· 本地 AI 小说创作工作台

> **AI 起草与规划，你来审改与定稿。**  
> 一款面向个人作者、本地运行的长篇小说辅助创作工作台。采用 **Vue 3 + TypeScript + Tiptap + FastAPI + SQLite**，零外部数据库依赖，稿件与密钥全部保存在本机。

[![CI](https://github.com/HappinessTiger/yantai/actions/workflows/ci.yml/badge.svg)](https://github.com/HappinessTiger/yantai/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/HappinessTiger/yantai)](https://github.com/HappinessTiger/yantai/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB.svg)
![Vue 3](https://img.shields.io/badge/Vue-3.5-42B883.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688.svg)

![砚台写作工作台](docs/images/workbench.png)

## 为什么做砚台？

很多 AI 写作工具只把模型当成「自动续写机」——一旦作者中途大改剧情，后续章节和旧摘要就会开始自相矛盾，或者被重新生成的新内容意外覆盖。

砚台围绕 **作者主导权** 与 **长篇一致性** 设计：

1. **确认稿与 AI 候选严格隔离**：原始 AI 生成结果独立保留；已有正文重生成或选区局部改写必须前后对比后采纳；续写**只引用作者确认后的定稿**，全链路以版本号与哈希校验防止旧候选静默覆盖。
2. **上下文透明、改稿自动失效**：生成前可先预览实际带入的关键设定、章纲、确认前文与记忆；章节正文修改后，关联的已审核记忆、审稿报告和伏笔出处会自动标记为待复核，过期记录不会混入下一章生成。
3. **可视化规划与创作资料闭环**：把总纲、分卷、章节路线图、州府县区域地图、AI 单章审稿、伏笔台账和节奏看板整合在同一本地工作台里。
4. **轻量、私密、零部署负担**：纯 Python + SQLite 本地运行，无需 Docker、MongoDB 或向量数据库；支持任意 OpenAI 兼容接口。

## 界面预览

### 全书规划：章节路线图 & 州府县区域地图

支持在线编辑分卷与章纲、拖动县域节点调整地图布局，并支持画布缩放平移与 SVG / JSON 导出：

| 章节路线图 | 州府县区域地图 |
| --- | --- |
| ![章节路线图](docs/images/planning-route.png) | ![州府县区域地图](docs/images/planning-world.png) |

### 创作资料：节奏看板 & 伏笔台账

跟踪各章字数、冲突强度、爽点、章末钩子与高潮间隔；记录伏笔埋设、推进与回收区间并自动提示超期线索：

| 节奏看板 | 伏笔台账 |
| --- | --- |
| ![节奏看板](docs/images/rhythm-board.png) | ![伏笔台账](docs/images/foreshadowing.png) |

## 核心功能

### 全书规划与地图
- **总纲与分卷规划**：支持编辑最多 30,000 字完整总纲；总纲变更后规划自动标记过期，已有正文保持安全。
- **双图可视化编辑**：可编辑的**章节路线图**与**州府县区域地图**，章节可关联县域地点，支持缩放、平移及 SVG / JSON 导出。
- **后续卷分批展开**：从卷纲按批展开章纲（默认 12 章、每次最多 20 章），审阅采纳后合并，保留已有章纲与其他卷地图。

### 正文起草、审改与局部改写
- **题材预设与章长控制**：内置通用、玄幻、武侠、都市、悬疑 5 种写作预设，支持 1,500 / 2,000 / 3,000 / 4,000 字等目标章长。
- **生成前参考资料预览**：发起生成前直接核对本次会带入的关键设定、章纲、确认前文与已审核记忆（预览不消耗模型请求）。
- **可控的编辑与版本机制**：Tiptap 编辑器支持自动保存、浏览器本地未保存草稿恢复、多标签页版本冲突保护、历史版本恢复为新草稿、按章导出 TXT。
- **选区局部改写**：选中任意片段按要求生成改写候选，前后对照并支持手改后精确替换；原文或依据变化时拒绝旧候选覆盖。
- **AI 单章审稿**：按「疑似冲突 / 待作者判断 / 文风建议」列出问题，校验本章原句与对照出处，支持定位原文、备注忽略或直接转入局部改写。

### 长篇一致性与辅助工具
- **关键设定约束**：作者维护并启用的硬性设定会固定带入规划、正文生成、后续卷展开和局部改写。
- **按章审核的作品记忆**：支持手动整理或 AI 提取章节摘要、人物状态与关键事件，附带原文出处；旧章改稿后相关记忆标为待复核，不进入后续生成。
- **伏笔台账**：手动维护伏笔、悬念、人物承诺与阶段目标，支持设置回收区间查看超期提醒，并从确认稿选取原文记录埋设、推进与回收。
- **节奏看板**：对比各章字数、冲突强度、爽点、章末钩子与高潮，统计连续提示与高潮间隔。
- **全书本地搜索**：按关键词跨章节正文、总纲规划、关键设定、已审核记忆与伏笔检索，支持仅查确认稿并跳回原句。
- **封面与外观**：支持本地上传或独立图片模型生成竖版封面；支持多套预设与自定义界面背景/纸张配色。

## 快速开始

### 方式一：下载绿色免安装版（推荐，零环境依赖）

适合所有作者与轻量用户——**无需安装 Python、Node.js 或 Git**：

1. 前往 **[GitHub Releases](https://github.com/HappinessTiger/yantai/releases)** 下载对应系统的压缩包：
   - **Windows**：`yantai-windows-x64.zip` → 解压后直接双击 **`yantai.exe`**
   - **macOS (Apple Silicon)**：`yantai-macos-arm64.tar.gz` → 解压后终端执行 **`./yantai`**
   - **Linux (x64)**：`yantai-linux-x64.tar.gz` → 解压后终端执行 **`./yantai`**
2. 启动后浏览器会自动打开 `http://127.0.0.1:8765`。
3. 稿件与配置保存在程序同级 `data/` 目录；日后升级只需保留或复制 `data/` 目录即可。

> **免配置体验**：即使暂未填写任何模型 API Key，也可以直接点击界面中的 **「示例作品」**（《雨夜来信 · 示例》）和 **「示例规划」** 完整体验编辑、双图规划、伏笔与节奏看板（示例模式不调用任何外部 AI）。

### 方式二：源码一键启动（自动配齐环境）

如果通过 `git clone` 或 `Download ZIP` 获取源码，**也无需提前手动安装 Python 或 Node.js**——首次运行脚本会自动检测本机环境，缺少 Python 3.12+ 或 Node.js 20+ 时会自动在项目目录的 `.tools/` 内下载便携版运行时完成安装与构建（**不需要管理员权限，也不修改系统环境变量**）：

**Windows** — 双击项目根目录的 **[start.bat](start.bat)**，或在 PowerShell 运行：

```powershell
.\start.bat
# 自定义端口或暂不打开浏览器：
.\start.bat -Port 8766 -NoBrowser
```

**macOS / Linux**：

```bash
./start.sh
# 自定义端口或暂不打开浏览器：
./start.sh --port 8766 --no-browser
```

## 模型配置与创作流程

### 兼容的模型接口
- **正文与规划模型**：在界面右上角 **「模型设置」** 填写任意兼容 OpenAI `/chat/completions`（流式）的 API 地址、模型名和 API Key，保存后点击「测试连接」验证。
- **封面图片模型（可选）**：在 **「作品封面」** 中独立配置，需兼容 OpenAI `/images/generations` 并返回 `data[0].b64_json`。

### 推荐创作流程
1. 打开 **「模型设置」** 配置文本模型并测试连接。
2. 新建作品：输入故事灵感或完整总纲，选择题材与目标章长；默认先生成全书规划，也可直接起草首章。
3. 在 **「全书规划」** 中审改分卷路线、第一卷逐章安排与州府县区域地图，保存并确认后进入正文写作。
4. 直接修改 AI 起草的待审稿，可结合 **「选区局部改写」** 和 **「AI 审稿」** 精修；点击 **「确认本章」** 冻结定稿。
5. 按需在 **「作品记忆」** 中提取/审核本章摘要与人物状态，在 **「伏笔台账」** 与 **「节奏看板」** 登记线索与节奏。
6. 基于确认后的定稿与有效记忆继续生成下一章（当前续写默认携带最近最多 3 章、合计至多 18,000 字符的确认正文，并按相关性挑选已审核记忆）。

## 本地数据与安全边界

- **本地持久化**：稿件、规划、记忆、伏笔、节奏和封面默认保存在 `data/fiction.sqlite3`。
- **密钥隔离**：正文模型密钥存于 `data/model-settings.json`，图片模型密钥存于 `data/cover-settings.json`。后端接口永不回显明文密钥，TXT 导出不包含配置，且 `data/` 已在 `.gitignore` 中排除。
- **仅限本机访问**：服务默认监听 `127.0.0.1`，后端中间件拒绝非本机 `Host` 及跨站 `Origin` 请求。
- **数据隔离与备份**：可通过环境变量 `FICTION_DATA_DIR` 指定独立数据目录；备份时请先停止服务再复制整个 `data/` 目录。

## 开发与测试

```bash
# 后端全量测试（使用隔离临时目录与本地模拟模型，不消耗外部 API）
.venv/bin/python -m pytest backend/tests -q          # macOS / Linux
.\.venv\Scripts\python.exe -m pytest backend/tests -q # Windows

# 前端单元测试、类型检查与构建
cd frontend
npm run test:selection
npm run test:planning
npm run test:rhythm
npm run build
```

本地前后端热重载开发（Vite 默认将 `/api` 代理至 `127.0.0.1:8765`）：

```bash
# 终端 1：启动后端
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765 --reload

# 终端 2：启动前端
cd frontend && npm run dev
```

## Roadmap

以下能力已在后续规划中，欢迎通过 Issue 或 PR 一起完善：

- [ ] 完整实体与人物/物品状态台账
- [ ] 本地向量语义检索
- [ ] 全书批量一致性审稿
- [ ] 批量正文生成工作流
- [ ] 图形化备份与数据恢复界面

## 设计文档与功能指南

项目保留了完整的设计演进、接口契约与各模块使用说明：

| 文档 | 内容 |
| --- | --- |
| [产品方案](docs/01-product-plan.md) | 产品思路、网文创作模型、页面与交互设计 |
| [技术设计](docs/02-technical-design.md) | 技术选型、数据模型、版本与定稿、上下文编排、接口设计 |
| [开发与验收](docs/03-delivery-plan.md) | 分阶段任务、测试场景与完成标准 |
| [GitHub 参考与流程调整](docs/04-github-reference.md) | 同类开源项目调研与默认创作流程取舍 |
| [M1 实现契约](docs/05-m1-contract.md) | 首版核心接口、数据边界与范围 |
| [使用指南](docs/06-m1-guide.md) | 启动、模型设置、审改、本地数据与开发命令 |
| [验证记录](docs/07-m1-verification.md) | M1 阶段已通过的检查与验证范围 |
| [规划实现契约](docs/08-planning-contract.md) | 总纲、路线与地图数据模型、规划任务及正文衔接 |
| [规划使用指南](docs/09-planning-guide.md) | 章节路线图与州府县地图使用方法 |
| [规划验证记录](docs/10-planning-verification.md) | 规划功能测试与静态图形验证记录 |
| [作品记忆指南](docs/11-memory-guide.md) | 按章提取、人工审核、原文来源、失效规则与检索边界 |
| [局部改写指南](docs/12-partial-rewrite-guide.md) | 选中片段改写、对比审改、精确替换及版本保护 |
| [后续卷展开指南](docs/13-volume-expansion-guide.md) | 从卷纲分批生成章纲、候选审核与跨卷路线 |
| [作品封面指南](docs/14-cover-guide.md) | 上传封面、配置图片模型、候选预览与采用 |
| [关键设定与资料预览](docs/15-constraints-preview-guide.md) | 固定创作约束、生成前资料预览与版本保护 |
| [AI 审稿指南](docs/16-review-guide.md) | 单章检查、引文校验、作者处理与转入局部改写 |

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
