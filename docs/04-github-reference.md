# GitHub 参考与默认流程调整

查阅日期：2026-11-19。核对范围：官方仓库说明及下列关键源码路径；未安装、运行这些应用，结论不等同于完整体验或稳定性测试。没有复制项目源码进入本工作区。

用户目标：工具内置 AI 操作和写作资料，先生成第一章，作者审核修改，再以修改后的内容继续。默认使用个人本地浏览器；本轮继续完善方案。

## 1. 推荐重点参考的项目

| 项目 | 与需求接近的能力 | 本项目借鉴重点 | 使用范围的差异 |
| --- | --- | --- | --- |
| [AI_NovelGenerator](https://github.com/YILING0013/AI_NovelGenerator) | 内置创作流程、章节候选、编辑确认、历史版本和章后记录 | 候选与确认稿边界；从保存后的正文续写；正文变化后的来源有效性 | 当前版本有较多规划层次和 MongoDB 部署组件，首版可简化 |
| [NovelWriter_public](https://github.com/tuxiangxianzhe/NovelWriter_public) | 大纲/即兴两种模式、按章意图生成、提示预设、修改与定稿 | 按章推进的交互；定稿后更新摘要、人物状态和伏笔 | 即兴模式仍需要起步资料；我们的开书流程自动补齐这些前置项 |
| [ai-novel-writer](https://github.com/KKKenChow/ai-novel-writer) | 本地浏览器、可编辑生成内容、按步骤注入写作技能包、上下文记忆 | 内置资料按任务组合；手改后记忆过期与重建 | 项目默认按世界观、人物、大纲逐步操作；我们的默认入口将这些准备折叠起来 |
| [MuMuAINovel](https://github.com/xiamuceer-j/MuMuAINovel) | AI 向导、章节编辑、重新生成、分析与长篇上下文 | 章节编辑面板、前文衔接和分析展示 | 生成即保存与作者确认需要重新区分；普通编辑后的派生记忆更新要单独处理 |

建议以 AI_NovelGenerator 的保存/版本边界和 NovelWriter 的逐章流程为主要参考，采用 ai-novel-writer 的资料包思路。继续沿用本项目 Vue + FastAPI + SQLite 的轻量方案，按目标行为实现，不因参考项目多而叠加所有功能。

## 2. 已核对的源码证据

### AI_NovelGenerator：确认稿与后续上下文

当前默认分支已重写为浏览器工作台，采用 Next.js、FastAPI 与 MongoDB，旧版保存在 `old`。因此不能把历史桌面版教程当作当前安装与交互说明。[官方说明](https://github.com/YILING0013/AI_NovelGenerator/blob/main/README.md)

章节生成和确认是不同入口；确认服务保存传入的候选正文，并检查生成依据是否变化。章节普通编辑也有版本检查与修订历史。这与“作者修改后再保存”相符。[生成/确认接口](https://github.com/YILING0013/AI_NovelGenerator/blob/main/backend/api/default_routers/writing_router.py)、[确认服务](https://github.com/YILING0013/AI_NovelGenerator/blob/main/backend/services/novel/writing_generation.py)、[章节保存](https://github.com/YILING0013/AI_NovelGenerator/blob/main/backend/services/novel/chapter_service.py)

上下文服务会从存储读取之前最近章节的当前正文，章后记录来源还会核对正文哈希。因此可参考其“读取最新保存稿”和“旧来源需复核”的实现；不能概括成编辑后所有长期记忆都会自动重新计算。[上下文服务](https://github.com/YILING0013/AI_NovelGenerator/blob/main/backend/services/novel/writing_context.py)、[来源核验](https://github.com/YILING0013/AI_NovelGenerator/blob/main/backend/services/novel/chapter_record_source.py)

### NovelWriter_public：逐章生成与定稿

项目采用 Vue 3 与 FastAPI；即兴模式支持按章输入意图，生成单章计划后写正文，另有提示词预设与编辑功能。[官方说明](https://github.com/tuxiangxianzhe/NovelWriter_public)

`generate_chapter_blueprint_single` 读取核心种子、人物、世界观、摘要与伏笔池；首章缺少前文时使用首章上下文。但核心种子与人物资料为空时仍会返回缺少前置资料的提示。本项目借鉴其按章组织方式，并把前置资料自动准备整合进开书动作。[即兴模式源码](https://github.com/tuxiangxianzhe/NovelWriter_public/blob/main/novel_generator/improv.py)

`finalize_chapter` 读取已保存的章节文件，再更新全局摘要、角色状态、向量数据，并在即兴模式中更新伏笔池。值得借鉴的是记忆读取已保存正文；本项目仍需自己的版本绑定、作者裁决和事务处理，不能仅用文件更新替代这些约束。[定稿源码](https://github.com/tuxiangxianzhe/NovelWriter_public/blob/main/novel_generator/finalization.py)

### ai-novel-writer：写作资料注入与记忆失效

README 描述可按步骤启用写作技能包，世界观、人物、大纲与章节均可手改。其后端为 FastAPI，界面为浏览器单页，数据使用本地 JSON。[官方说明](https://github.com/KKKenChow/ai-novel-writer)

模型客户端提供按创作步骤注入技能内容的回调。写作流程中，保存/导入修改稿会使对应记忆失效，后续生成检查过期标记并尝试重建。可借鉴这两种机制；读取到的生成路径在重建异常后仍可能继续，本项目必须明确排除旧记忆并提示回退范围。[模型客户端](https://github.com/KKKenChow/ai-novel-writer/blob/main/api/api_client.py)、[写作与记忆流程](https://github.com/KKKenChow/ai-novel-writer/blob/main/workflow/novel_workflow.py)

### MuMuAINovel：编辑正文与更新记忆是两条路径

README 描述智能向导、章节生成编辑、分析与写作模板。源码中，生成结果会直接写入章节；普通编辑接口保存正文和字数，而分析接口负责抽取及重建记忆。[官方说明](https://github.com/xiamuceer-j/MuMuAINovel)、[章节接口](https://github.com/xiamuceer-j/MuMuAINovel/blob/main/backend/app/api/chapters.py)

上下文可以读取上一章当前正文，同时也读取已保存的摘要。在已核对的普通编辑路径中未看到自动重建所有旧摘要的操作，因此这里只能确认“支持手改与继续生成”，不能确认“手改后所有记忆自动同步”。这也是本项目必须单独验收的地方。[编辑页面](https://github.com/xiamuceer-j/MuMuAINovel/blob/main/frontend/src/pages/Chapters.tsx)、[上下文服务](https://github.com/xiamuceer-j/MuMuAINovel/blob/main/backend/app/services/chapter_context_service.py)

## 3. 对本项目的具体调整

主流程确定为：**一句话想法 → 内置资料与 AI 自动准备 → 首章待审稿 → 作者直接修改 → 确认本章及记忆变化 → 按修改后的定稿生成下一章**。

首屏可以只有一个文本框、可选的题材/章长/风格和“生成第一章”按钮。生成后，作者主要面对正文和三个操作：“选区改写”“确认本章”“生成下一章”。人物卡、章纲、参考来源作为可展开侧栏。

内置资料分为通用写作规则与少量题材包、本书暂拟/指定设定、从确认正文积累的记忆。资料的版本、适用步骤和来源可查，作者不必自己组织提示词。

首章完整生成后可直接进入空白工作稿，原始 AI 输出另存。作者在生成期间已经编辑时，则进入候选对比；已有稿件的重生成也不得静默覆盖。

首次连接模型是一次性设置。AI 操作都在工具里完成，数据保存在本机；首版通过配置的模型服务运行推理，不承诺安装包自带可离线推理的大模型。

最重要的验收用例：AI 写“钥匙交给顾言”，作者改为“钥匙仍由林舟保管”并确认；下一章的正文、摘要和状态必须以林舟持有为依据。正文改了而旧摘要仍写顾言持有，视为流程未完成。

这些调整已纳入[产品方案](01-product-plan.md)、[技术设计](02-technical-design.md)与[开发验收](03-delivery-plan.md)。第一个开发里程碑改为“AI 首章生成与直接审改”，不再把 AI 起草排在完整设定库之后。
