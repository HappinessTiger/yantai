# 技术设计 v0.2

本文是完整目标规格，包含后续阶段的表、接口和行为。当前已实现的首章审改范围以 [M1 实现契约](05-m1-contract.md)和[使用指南](06-m1-guide.md)为准。产品范围见[产品方案](01-product-plan.md)，交付标准见[开发与验收](03-delivery-plan.md)。

## 1. 选定的技术方案

| 层次 | 选型 | 对本项目的作用 |
| --- | --- | --- |
| 界面 | Vue 3 + TypeScript + Vite | 本地浏览器中的单页写作工作台 |
| 编辑器 | Tiptap 开源编辑核心 | 段落编辑、选区、撤销、扩展检查标记；首版只开放基础格式 |
| 页面与状态 | Vue Router + Pinia | 作品切换、编辑状态、候选与检查面板 |
| 后端 | Python 3.12 + FastAPI + Pydantic | 数据接口、结构校验、模型适配、流式返回 |
| 持久化 | SQLite + SQLAlchemy 2.x + Alembic | 事务、结构化数据、版本、数据库迁移 |
| 检索 | 实体精确检索 + FTS5 trigram + 短词回退 | 首版中文名称、原文片段与设定召回 |
| AI 接入 | 独立 ProviderAdapter + HTTP 客户端 | 对接作者选定的服务，隔离具体协议、超时与流式差异 |
| 内置写作资料 | 随应用分发的版本化 JSON/Markdown 内容包 | 通用写作规则、题材预设、开书/首章/续章提示模板，按任务组合 |
| 后台任务 | SQLite 任务表 + 单进程受控执行器 | 保存任务状态、恢复索引任务、限制并发；无需独立队列服务 |
| 验证 | pytest、Vitest、Playwright | 核心数据规则、界面状态、完整创作路径 |

这是针对单人本地应用的选型判断。Vue 的组件模型与 Tiptap 的 Vue 3 集成可用于正文和侧栏交互；FastAPI 提供结构校验与接口文档；SQLite 官方将应用本地存储列为适用场景。[Vue 文档](https://vuejs.org/guide/introduction.html)、[Tiptap 集成文档](https://tiptap.dev/docs/editor/getting-started/install/vue3)、[FastAPI 文档](https://fastapi.tiangolo.com/features/)、[SQLite 适用场景](https://www.sqlite.org/whentouse.html)

2026-11-19 环境检查：已安装 Node.js v22.23.1、Python 3.12.10；尚未安装本项目依赖。实施时锁定经过兼容验证的具体依赖版本。Tiptap 的差异展示与采纳流程由应用实现，首版不依赖其付费 AI、Review 或 Compare 服务。

首版采用模块化单体：作品、编辑、记忆、检索、AI、审查、数据导入导出各有服务边界，运行时仍是一个后端。暂不引入 Redis、微服务、多 Agent 编排或图数据库。Python 用于后端和文本处理，不在浏览器运行。

## 2. 运行与目录设计

开发时前后端独立启动，前端将 `/api` 代理给本地后端。交付版本由后端提供构建后的静态页面；启动脚本启动一个本地进程，再打开浏览器，默认仅监听 `127.0.0.1`。

```text
fictionProject/
  frontend/                  Vue 应用
  backend/
    app/api/                 接口与请求校验
    app/domain/              领域类型与状态规则
    app/services/            草稿、定稿、检索、生成、审查
    app/providers/           模型服务适配器
    app/writing_packs/       内置写作资料、题材预设和提示模板
    app/storage/             ORM、查询与事务
    app/jobs/                有界后台任务
    migrations/              数据库迁移
    tests/                   关键业务验证
  evaluation/                人工标注的小型检索与审查样例
  scripts/                   启动、备份验证等脚本
  docs/                      当前设计文档
  data/                      开发数据目录，实施时加入忽略规则
```

上述是计划目录，本轮只创建文档。正式使用的数据目录可配置，默认位于用户的本地应用数据目录。数据库、备份、日志与代码分开；日志默认不写正文或完整提示词。

模型地址和模型名由配置指定；密钥仅由后端读取本机私有配置或环境变量，不进入前端持久存储、作品导出或日志。设置页可测试连接；联网调用由作者主动触发生成/审查动作。外部资料和正文作为数据传给模型，不允许其中的文字更改工具权限或自动写入事实。

“内置 AI”落实为应用内的模型连接、任务编排、资料准备和审改入口。首版默认连接作者配置的模型 API，保留接入本地模型服务的适配点；不将大模型权重打包进安装文件。作者首次设置一次连接，以后在同一写作台完成生成与修改。

### 2.1 首章的一次点击与内置资料

`start_book` 任务接收一句话想法和可选的题材、章长、风格等参数，顺序执行：选择写作包 → 生成必要的起步资料 → 形成首章计划 → 生成首章正文 → 打开待审工作稿。每步保存产物和状态，失败只重试未完成步骤，不重复创建作品或覆盖作者已修改的资料。

每个阶段开始时冻结其实际输入版本；作者在阶段运行中修改资料，旧结果只能作为待比较提案，不能自动推进或覆盖。任务自身写入起步资料后，下一阶段以新的资料版本为基准；最终自动打开工作稿核对的是正文生成阶段的基准，不能一直沿用开书时的初始版本。任何暂拟资料的有效变更也递增作品 `context_version`。

起步资料只包含当前需要的少量人物、规则、故事方向与本章计划；后续规划滚动补充。首章无历史正文时直接走这个路径，不依赖向量索引、完整人物图谱或已填好的全书大纲。

内置包保存 `id, version, name, genres, applicable_tasks, rules, examples, defaults`，正文与规则有明确边界。用户可以为作品启停或覆盖条目，软件升级不静默改变已有作品绑定的包版本。运行清单保存包版本与内容哈希，确保可追溯。

初始资料分为作者给定约束和 AI 暂拟内容；暂拟内容允许作为首章试写上下文，但不进入正式事实库。作者确认本章时一并展示本章相关的暂拟设定，未来剧情计划仍留在规划层。规则包、参考资料都不能自动推翻作者已经确认的世界事实；冲突需要显示并形成修订提案。

本地服务使用同源访问检查与启动会话凭据保护写接口，不提供用户注册系统。未来开放局域网或公网需另行设计认证与多用户隔离。

## 3. 数据的权威边界

| 层 | 权威内容 | 允许如何改变 |
| --- | --- | --- |
| 作者资产 | 已确认的作品定位、设定、章纲、叙事约定 | 作者直接修改或采纳结构化提案，保存版本 |
| 工作内容 | 工作草稿、AI 候选、起步资料提案、未确认的事实提案 | 初次生成可按作者触发的任务创建待审稿；不会自动成为已发生剧情 |
| 正式内容 | 当前有效定稿、作者确认的事实/认知/伏笔事件 | 显式定稿或设定修订事务 |
| 派生内容 | 摘要、搜索分块、向量、节奏标记、状态快照 | 依据来源重建；不能覆盖原稿或自动裁决真相 |

“作者资产”不全是“已发生剧情”：章纲是意图，隐秘设定是世界真相，定稿是读者实际可读的文本，三者分别标注。正文也可能包含谎言、不可靠叙述或角色猜测，抽取结果必须保留类型并经作者裁决。

## 4. 核心数据字典

所有作品相关数据均带 `work_id`；采用稳定 ID 关联，不用“第几章”当外键。章节调序只改变排序键，不改变 ID。跨作品关联必须由数据库约束和服务层双重阻止。

以下为逻辑模型；包含多个集合的行可在实现时拆为主表与子表，避免把可查询关系全部塞进 JSON。

| 对象 | 必需字段与含义 |
| --- | --- |
| Work | `id, title, genre, canon_version, context_version, created_at, archived_at`；前者记录正式事实版本，后者记录影响生成的资产变化 |
| WritingPack / WorkPackBinding | 包 ID、版本、规则、适用题材与任务；作品绑定版本、启停项和用户覆盖项 |
| SetupProposal | `id, work_id, run_id, version, proposed_profile, proposed_entities, proposed_rules, proposed_outline, status`；AI 起步资料单独保存，作者已编辑的字段不能被重试覆盖 |
| AssetRevision | `id, work_id, asset_type, asset_id, parent_id, schema_version, content, created_at`；定位、风格、设定卡和规划的不可变版本 |
| Entity / EntityAlias | `id, work_id, kind, name, profile_revision_id`；别名独立索引，允许同名但提示消歧 |
| OutlineNode | `id, work_id, parent_id, type, sort_key, revision_id, related_chapter_id`；类型为全书、卷/阶段、章节、场景 |
| Chapter | `id, work_id, volume_id, sort_key, title, draft_document, draft_version, final_revision_id`；草稿当前态与定稿指针分离 |
| ChapterRevision | `id, work_id, chapter_id, parent_id, document, plain_text, content_hash, origin, created_at`；保存时点不可变 |
| SourceRef | `id, work_id, source_type, source_revision_id, block_id, start_offset, end_offset, quote, quote_hash`；引用精确版本与原文 |
| FactAssertion | `id, work_id, subject_id, predicate, value, truth_kind, valid_story_from, valid_story_to, time_precision, introduced_chapter_id, canon_from, canon_to, review_status` |
| AssertionSource | `assertion_id, source_ref_id`；一条断言可以有多个来源；来源失效不抹去其他来源 |
| KnowledgeState | `id, work_id, holder_type, holder_id, assertion_id, stance, from_chapter_id, until_chapter_id, story_time, source_ref_id, canon_from, canon_to` |
| NarrativeThread | `id, work_id, type, title, reader_expectation, priority, target_from_chapter_id, target_to_chapter_id`；计划与实际状态分开 |
| ThreadEvent | `id, work_id, thread_id, action, chapter_id, source_ref_id, note, canon_from, canon_to`；记录埋设、推进、回收、放弃或重新设计 |
| GenerationRun | `id, work_id, task_type, chapter_id, base_draft_version, canon_version, context_version, input_manifest, provider, model, prompt_version, stage, stage_artifacts, status, usage, error`；多步开书保存阶段产物 |
| Candidate | `id, work_id, run_id, document, completeness, base_selection, applied_revision_id`；`base_selection` 含基础版本、范围和原文哈希 |
| ReviewRun / ReviewIssue | 审查绑定草稿版本和上下文版本；问题含 `category, severity, message, source_refs, suggestion, disposition, disposition_reason` |
| ChangeProposal | `id, work_id, source_revision_id, proposed_operation, payload, status, author_decision`；AI 抽取或人工录入的待裁决记忆变化 |
| CanonCommit / CanonChange | `id, work_id, request_key, previous_version, resulting_version, chapter_revision_id, decisions, created_at`；记录一次正式内容变更及明细 |
| DerivedArtifact / ArtifactSource | 摘要、索引、快照的内容、状态、模型/算法版本，以及全部输入的精确版本依赖 |
| Job | `id, work_id, kind, payload, status, attempts, lease_until, idempotency_key, last_error`；重启后识别未完成任务 |

事实的 `truth_kind` 区分世界事实、人物信念、传闻等；人物信念通过认知记录指定持有人。`stance` 区分知道、相信、怀疑、已否定，未记录不等于不知道。读者暴露记录可用 `holder_type=reader`；计划揭露仍留在章纲中。

来源的逻辑 `source_revision_id` 在物理表中实现为正文版本或资产版本的外键，并用 CHECK 保证恰有一个非空；与 `work_id` 组成复合外键，避免只有字符串类型标签而无法约束来源。所有不可变版本均保留，不因归档实体或章节而级联删除。

故事时间可用作者定义的时间轴键和说明；时间未知时为空，区间精度需显式记录。`canon_from/canon_to` 表示这条记录在软件的哪些正式版本中有效，与故事中生效的时间是两回事。

MVP 的认知管理先覆盖作者标出的关键秘密；不试图自动追踪每个角色脑中的所有信息。关系、位置、能力和物品归属先用带类型的断言与事件表达，无需图数据库。

## 5. 编辑、版本和来源定位

编辑器 JSON 是正文唯一可编辑表示，保存段落块 ID；`plain_text` 由确定性转换派生，用于搜索、字数和导出，不能另设独立编辑入口。首版格式仅包含段落、标题及少量基础行内样式。

自动保存使用 `draft_version` 乐观锁：请求必须带基础版本，成功后版本递增；过时请求返回 `409 VERSION_CONFLICT` 和最新版本，不采用最后到达者覆盖的策略。前端串行发送保存，只显示服务器确认过的“已保存”。中文输入法组合输入结束后再提交。

浏览器 IndexedDB 暂存未确认的草稿，记录作品、章节和基础版本。重连或重启时比对版本，有冲突则让作者对比或另存；不无条件重放覆盖。数据库中按周期与关键操作保存不可变快照，定稿、候选应用、发起生成、人工检查点均保留快照，避免每个按键复制整章。

来源使用不可变版本 ID、块 ID、原文引句与哈希。位置偏移按同一套 Unicode 码点规则计算，前端负责和编辑器位置转换。正文被修改后，旧引用仍可打开旧版本；不能把旧坐标直接套在新正文上。重新匹配失败就显示来源待核对。

章节生命周期：没有定稿时只有草稿；定稿后保留正式版本；修改定稿形成新的修订草稿，两者并存。恢复旧版本同样产生新的草稿版本，不删除后续历史。首版以归档为主要移除动作，不做默认级联删除。

## 6. 一次定稿如何安全生效

首章或新空章的初次生成完整结束后，只有目标草稿仍为空、基础版本和上下文均未变化时，才能自动创建标注“待审核”的工作稿。原始 AI 输出另存为不可变候选。若作者已输入内容、任务已取消或响应不完整，则保留为任务结果或对比候选，不覆盖编辑器。

重生成或修改已有文本时，“采用候选”先检查草稿版本、上下文版本和选区哈希，只写工作草稿。任何不一致都返回差异对比入口，禁止旧候选静默覆盖。初次展示可直接编辑，只是减少了一次界面点击，不合并候选、草稿和定稿的存储边界。

定稿分为预览和提交：

1. 作者点击“确认本章”后，先完成输入法组合输入，提交编辑器尚未保存的修改并等待服务端保存成功，再冻结返回版本的草稿快照；保存失败或冲突时停留在编辑界面。记录 `draft_version`、内容哈希、`canon_version`、`context_version`。所有抽取与检查基于这份快照；原始 AI 稿的旧抽取结果不能沿用。
2. 在同一个审阅面板显示该快照的检查结果、相关起步设定和事实/认知/伏笔变更摘要。作者可批量确认明确项，也可补录、逐项拒绝或暂缓；冲突、信念和关键规则变化单独列出。
3. 生成绑定版本的提交预览。检查未完成或模型失败必须显式显示；作者仍可走人工核对路径。
4. 最终提交前再次保证编辑器没有未保存的改动，并核对三个版本与预览内容哈希；审阅期间继续编辑或保存版本变化就要求刷新预览。
5. 在一个 SQLite 事务内保存定稿指针、已采纳变更、作者处理记录、提交日志和派生更新任务；递增作品版本。
6. 事务完成后返回“已定稿”，后台更新摘要与索引。派生更新失败显示待更新，可以重试，不回滚已保存的作者文本。

提交带幂等键；相同请求重试返回同一结果，相同键配不同内容返回冲突。外部模型调用在事务外执行，不持有长时间数据库写锁。

暂缓的事实提案不会进入已确认事实库；定稿原文仍可按出处检索，并显示“记忆提取未完全核对”。检索结果明确区分原文证据与已确认断言，避免模型把缺失记忆当成否定事实。

“生成下一章”绑定刚确认的定稿版本。派生记忆未就绪时，先等待其更新，或明确回退到该版本的确认正文与有效事实；必须排除原始 AI 稿和已过期摘要。若有效来源放不进模型上下文且记忆重建失败，则提示重试或缩小任务，不继续使用旧摘要。

正式改动早期章节或世界设定时，事务中同步标记依赖旧来源的摘要、检索块和快照过期。依赖被撤销来源的事实须重新确认；仍有有效来源的事实保留其来源关系。后续章节保留正文和定稿状态，增加复查提示；明确引用的章节优先展示，后续章保守列为潜在影响范围。

不能保证找到所有隐含剧情依赖，因此界面不显示“所有后果已自动修复”。本版使用版本快照与变更日志，无需搭建完整事件溯源框架。

## 7. 检索和生成上下文

### 7.1 先过滤，再召回

每次检索都固定作品、目标章节、正式版本和任务类型。默认历史证据仅来自目标章之前的有效定稿及已确认设定；当前工作草稿单独列为待写内容，后续定稿不当作当前角色已知历史。

在插叙场景中进一步应用故事时间和角色认知边界；时间不足时返回未知/待核对。规划任务可以读取未来章纲和作者秘密，并明确标记为计划或不可揭露信息；当前正文任务只取本章需要的约束，生成后仍检查信息泄露。

首版召回顺序：作者手选参考资料 → 实体名称与别名 → 当前章关联实体状态和到期伏笔 → 近期有效摘要与必要前文 → 关键词原文片段。各项去重并保留来源。

FTS5 trigram 用于中文子串检索，但不足三个字符的全文查询不会命中，所以两字人名必须走实体别名索引，并提供参数化、按作品限制范围的短词文本查询。不能只接上默认 tokenizer 就声称支持了中文检索。[SQLite FTS5 文档](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)

后续向量召回通过统一 Retriever 接口追加，不改变事实权威与过滤规则。所有摘要和索引都是可重建派生数据；过期数据排除，必要时回退到原文并提示召回范围缩小。

### 7.2 每次生成记录可查看的资料清单

上下文清单包含：作者当前要求、作品定位、叙事约定、本章章纲、视角与认知、相关事实、近期正文、伏笔、手选资料。每项记录来源 ID、版本、用途、是否允许在正文揭露。

预算公式：`可用输入 = 模型上下文上限 - 最大输出预留 - 安全余量`。必须包含系统指令和协议开销。先保证作者要求与关键约束，再分配历史材料；必要材料放不下时提示缩小任务，不静默丢弃。

按供应商可用 tokenizer 计量；没有准确 tokenizer 时采用明确标注的保守估算并预留余量，不把汉字数直接当 token 数。在完整条目或段落边界裁剪材料，显示未纳入的资料。

### 7.3 AI 能力与任务协议

首版主任务为 `start_book` 和 `draft_next_chapter`；前者自动串联起步资料、首章计划与首章正文，后者装配确认稿与有效记忆后生成续章。内部能力包括 `brainstorm`、`outline`、`draft_chapter`、`rewrite_selection`、`query_memory`、`extract_changes`、`review_consistency`。这些是受控的功能调用，由同一服务编排，无需多个自治 Agent。

适配器接口至少包括：能力描述、连接测试、流式生成、结构化生成、取消。结构化输出用明确 Schema 校验；无法通过时最多进行一次纠正尝试，仍失败就保留原响应供查看，但不写入业务数据。上下文中的引用 ID 必须属于本次提供的材料。

首版每本作品同时运行一个生成任务；允许作者继续编辑。后台取消后停止接收和应用迟到结果；明确说明本地取消不保证供应商停止计费。HTTP 暂时失败的有限重试需记录，无法确认上游是否执行的生成请求不盲目重发。

任务状态：`queued → running → completed / failed / cancelled / interrupted`。仅收到协议定义的完整完成标志、且无截断状态时才生成完整候选。部分文本可供人工复制，但不进入正常的整章采纳流程。重启后将未完成外部生成标为中断，重试由作者触发。

模型调用记录服务商、模型、提示词版本、输入版本清单、耗时和返回的 token 用量。费用只有在配置了有效单价时才估算，并显示“估算”；不配置时仅显示用量。

## 8. 一致性检查设计

确定性检查负责已结构化的数据：跨作品引用、版本过期、单一物品同时归属、明确时间区间冲突、作者定义的数值规则。模型负责从正文提出可能的状态变化、因果问题和认知疑点；不能把模型抽取结果直接升级成数学或事实结论。

问题项必须有类型、严重程度、说明、当前原文位置、对应设定/前文来源和建议。只有单边证据时标记依据不足。严重程度不等于模型置信度，不伪造百分比。

作者处理结果：修正文稿、修正设定、有意保留、误报、稍后处理。有意保留需保存理由并绑定来源版本；相关来源变化后旧豁免失效。再次审查不得覆盖作者已作出的有效裁决。

## 9. 首版 API 草案

所有作品资源接口前缀为 `/api/works/{work_id}`，正文只展示其后路径。错误返回稳定的 `code`、面向作者的 `message` 和可恢复信息；验证失败返回 422，版本/依赖冲突返回 409。

| 方法与路径 | 请求要点 | 返回/行为 |
| --- | --- | --- |
| `POST /api/book-starts` | 一句话想法、可选配置、幂等键 | 原子创建作品、空首章、开书任务；返回 ID 后异步生成，不在事务内调用模型 |
| `GET /api/writing-packs` | 可选题材/任务 | 可用内置包及版本，不要求用户逐条配置 |
| `POST /api/works` | 书名；其他可选 | 建立作品 |
| `GET /api/works` | 分页 | 作品概要，不带全书正文 |
| `GET/PATCH /profile` | 修改带预期资产版本 | 读取/更新定位与约定，保留版本 |
| `GET/PATCH /setup-proposals/{id}` | 起步资料预期版本与作者修改 | 修改递增 `context_version`；仍不直接改变正式事实 |
| `GET/PATCH /writing-pack-bindings` | 包版本、启停和覆盖项 | 本书写作包配置，变更后递增上下文版本 |
| `GET/POST /entities` | 类型、名称、别名 | 实体列表/创建 |
| `PATCH /entities/{id}` | 预期版本、更新内容 | 设定修订与影响提示 |
| `GET /facts` | 实体、目标章、故事时间 | 对应范围的断言、认知与出处 |
| `POST /fact-change-previews` | 人工或 AI 提案、基础版本 | 提供事实变更及影响预览 |
| `POST /fact-changes` | 预览 ID、作者裁决、幂等键 | 独立设定修订事务 |
| `GET/POST/PATCH /outline-nodes` | 目标节点、父节点、排序、版本 | 规划管理；修改单项时带节点 ID |
| `GET/POST /chapters` | 卷、分页/标题 | 章节概要/创建 |
| `GET/PATCH /chapters/{id}/draft` | `expected_version, document` | 当前草稿/条件保存 |
| `GET /chapters/{id}/revisions` | 分页 | 历史快照与定稿版本 |
| `GET /chapters/{id}/revisions/{revision_id}` | 精确版本 ID | 查看版本全文与当前稿差异 |
| `POST /chapters/{id}/restore-draft` | 来源版本、当前草稿版本 | 从历史内容生成新草稿 |
| `POST /context-preview` | 章 ID、任务、手选资料 | 有来源和预算说明的上下文清单 |
| `POST /generation-runs` | 类型、章、基础版本、输入、幂等键 | 持久任务 ID；续章任务必须绑定前文确认版本 |
| `GET /generation-runs/{id}` | 任务 ID | 当前状态、候选引用、用量与错误 |
| `GET /generation-runs/{id}/events` | SSE 游标 | 进度、文本、完成/失败；断线可查任务结果 |
| `POST /generation-runs/{id}/cancel` | 任务 ID | 幂等取消 |
| `POST /candidates/{id}/apply` | 预期版本、整章/选区、编辑后的候选 | 条件更新草稿，不更新正式事实 |
| `POST /chapters/{id}/review-runs` | 草稿版本、检查范围 | 绑定版本的检查任务 |
| `PATCH /review-issues/{id}` | 作者处理结果、说明、预期版本 | 保留裁决记录 |
| `POST /chapters/{id}/finalization-previews` | 已保存的草稿版本/内容哈希、提案与裁决 | 校验并冻结完整定稿预览；客户端先提交所有未保存修改 |
| `POST /chapters/{id}/finalizations` | 预览 ID、版本、幂等键 | 原子定稿、记忆变化、更新任务 |
| `GET/POST/PATCH /threads` | 台账内容、预期版本；修改带条目 ID | 伏笔计划管理；实际进展经正式变更提交 |
| `GET /search` | 查询、目标章、过滤条件 | 按作品隔离的来源片段 |
| `GET /sources/{id}` | 来源 ID | 来源版本与引句上下文 |
| `POST /import-previews` | 上传文件、编码选择 | 章节切分、数量、冲突预览 |
| `POST /imports` | 预览 ID、目标、幂等键 | 导入为工作草稿 |
| `POST /exports` | 正文格式、章节范围、草稿/定稿选择 | TXT/Markdown 或结构化作品数据包 |

全局另设 `/api/model-config`、`/api/model-config/test`、`/api/jobs/{id}`、`/api/backups`、`/api/restore-previews`、`/api/restores`。恢复操作必须先生成可审阅的清单并保存恢复前备份。

接口草案需在实现时生成 OpenAPI，统一单资源路径、分页和错误契约。尤其是概要表中的批量管理写法，落地为明确的集合创建和 `/{id}` 修改接口。

## 10. 数据持久化、备份与未来批次

SQLite 显式开启外键约束，配置并验证事务行为，采用短写事务和有界锁等待。ORM 不替代数据库约束。[SQLAlchemy SQLite 文档](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html)

备份使用 SQLite 在线备份接口获得一致快照，并包含清单、Schema 版本与完整性校验值；不在运行中只复制 `.db` 文件。恢复先校验，再进入维护状态、保存当前备份并恢复数据；不能覆盖正在写入的数据库。[SQLite Backup API](https://www.sqlite.org/backup.html)

正文导出是便携阅读副本，不能替代包含设定、版本、裁决与来源的完整备份。JSON 作品数据包带格式版本；再次导入分配新作品 ID并重映射内部引用，避免混入现有作品。

P1 批次生成必须顺序运行，并建立批次临时记忆：后一章可参考前一候选，但这些内容标记为未确认。批次中的草稿不会提前进入正式记忆。作者驳回或修改前面的章节后，依赖它的后续候选全部标记待重做；允许按连续前缀确认，不能接受缺少依赖的后章而静默跳过前章。批次能力沿用单章的版本、采纳和定稿规则。
