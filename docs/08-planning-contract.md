# 全书规划与区域地图实现契约

用户选择：可编辑的区域地图（州、府、县归属及连接），全书分卷路线加第一卷逐章展开。沿用本地 Vue/FastAPI/SQLite。地图为小说地理示意，不代表实测比例或真实行政边界。

## 流程

新建作品可输入最多 30,000 字符的灵感或完整纲要。默认“先生成规划”，保留“直接生成首章”。已有作品可打开“全书规划”，修改总纲、生成两张图、编辑并确认。确认的规划用于后续正文，不自动生成整卷正文、不改已有章节。

原 `works.idea` 继续作为总纲，避免两份权威原文；Work DTO 增加 `idea_hash`（UTF-8 原文的 SHA256）。新增表保存规划、规划版本、任务与候选，不重建旧作品/正文表。不可读取或改动用户的模型配置来测试。

## JSON 文档

所有 ID 为文档内唯一、稳定的简短字符串；字符串均按纯文本渲染。

```ts
interface PlanDocument {
  title: string
  premise: string
  world_rules: string[]
  characters: { id: string; name: string; personality: string; goal: string }[]
  volumes: {
    id: string; title: string; summary: string
    start_chapter: number; end_chapter: number
    chapters: {
      id: string; number: number; title: string; summary: string; goal: string
      location_ids: string[] // 引用县 ID
    }[]
  }[]
  regions: {
    id: string; name: string; kind: '州' | '府' | '县'; parent_id: string | null
    description: string; x: number; y: number // 0–100，示意位置，非经纬度
    landmarks: string[] // 该区域主要地点的文字说明
  }[]
  links: {
    id: string; from_id: string; to_id: string // 两个不同县 ID
    kind: '相邻' | '道路' | '水路'; description: string
  }[]
}
```

上限：8 卷、第一卷 1–60 章（未指定时建议 12）；后续卷初始为卷级路线，可按批展开为从起始章连续排列的章节前缀，单卷最多 1,000 份章纲，整个文档最多 100,000 字符。尊重总纲明确的卷章安排，不为满足默认数量擅自压缩作者指定范围。卷章范围从 1 开始、按顺序连续且不重叠；第一卷逐章覆盖完整范围。地区最多 60 个，至少包含一条“州→府→县”；州无父级，府归州，县归府，各上级至少有一个下级，层级不会形成环。角色最多 12 个；世界规则最多 16 条；连接最多 100 条。每个章节引用至少一个有效县。正文规划、地图使用同一套 ID；删除被引用地点前需改好关联。正文中的未来事件属于计划，不能当成已发生事实。

## DTO 与 API

```ts
interface PlanJob {
  id: string; work_id: string
  status: 'queued'|'running'|'completed'|'failed'|'cancelled'|'interrupted'
  stage: string; message: string; error: string | null
  candidate_id: string | null; applied: boolean
  kind: 'full'|'volume_expansion'; volume_id: string | null
  range_start: number | null; range_end: number | null
  instruction: string // 冻结的本次要求，供重新打开后恢复重试
}
interface PlanCandidate {
  id: string; work_id: string; document: PlanDocument
  base_version: number; source_idea_hash: string; created_at: string
  kind: 'full'|'volume_expansion'; volume_id: string | null
  range_start: number | null; range_end: number | null
}
interface PlanState {
  work_id: string; version: number // 没有规划为 0
  document: PlanDocument | null
  source_idea_hash: string | null
  confirmed_version: number | null
  stale: boolean // 当前规划依据的总纲与当前作品总纲不同
  updated_at: string | null
  job: PlanJob | null // 最新任务，刷新后可继续查询
  candidate: PlanCandidate | null // 最新未采用候选
}
```

- `PATCH /api/works/{id}/outline {idea,expected_hash}` → Work。CAS 修改总纲，最多 30,000 字符；改变后旧规划显示过期，原稿保留；旧章候选不能绕过来源校验。
- `GET /api/works/{id}/plan` → PlanState。
- `PUT /api/works/{id}/plan {document,expected_version,expected_idea_hash}` → PlanState。显式保存编辑版本并绑定当前总纲，保留不可变历史。过期规划可在作者审改后保存为依据当前总纲的新版本。
- `POST /api/works/{id}/plan/confirm {expected_version,expected_idea_hash}` → PlanState。确认当前有效规划；未来正文引用该冻结版本。
- `POST /api/planning-jobs {work_id,expected_version,instruction?}` → PlanJob。调用已配置模型，输入完整总纲、写作包、已有规划（如有）与已有确认正文的有限摘要/原文；说明已有正文优先于新增规划，不擅自改变。
- `POST /api/volume-expansion-jobs {work_id,volume_id,expected_version,chapter_count?,instruction?}` → PlanJob。只对有效确认规划的后续卷追加下一批章纲，默认 12、每次 1–20 章，要求最多 3,000 字符。复用任务表与候选表，模型仅返回该批新章节，由程序合并，已存在章纲和其他资产不变；必须主动采用和确认。详见[后续卷展开指南](13-volume-expansion-guide.md)。
- `GET /api/planning-jobs/{id}` → PlanJob；`POST /api/planning-jobs/{id}/cancel` → PlanJob。
- `GET /api/planning-candidates/{id}` → PlanCandidate。
- `POST /api/planning-candidates/{id}/apply {expected_version}` → PlanState。校验基础规划版本、总纲哈希和生成使用的确认正文来源。
- `POST /api/works/{id}/plan/demo {expected_version}` → PlanState。仅允许 source=demo 且规划为空，加入固定示例图，不调用模型。不能伪装基于任意总纲的 AI 输出。

错误仍为 `{code,message}`。保存/采纳/确认使用短事务。正文、规划（含卷展开）、记忆与局部改写每作品最多一项活动任务；取消/关闭/失败不覆盖规划；首个规划在版本仍为 0 且来源未变时自动进入待审草稿；重生成及后续卷展开只产生候选供对比采用。状态由服务器提供，刷新后可恢复任务与候选入口。无有效完整 JSON 或引用不一致时任务失败，不显示成功地图。

## 与正文生成衔接

没有规划的旧作品仍沿用旧流程。已有规划时，正文生成要求当前规划已确认且总纲未过期。冻结并提供固定设定、相关人物、当前卷及当前章路线、相关县与上级/连接；可带全书各卷的简短方向但明确防止提前剧透。首章不必再生成另一套互相冲突的 AI 起步资料。

正文候选校验包括总纲哈希和确认规划版本；生成期间规划或总纲变化时，迟到结果只能查看，不自动覆盖/直接采纳。规划变更不自动重写已确认正文；界面提示作者复核已有正文。

## 界面

独立 `PlanningWorkspace.vue`：总纲编辑、章节路线、世界地图三页签；路线图与地图可缩放、平移、选择节点及编辑属性，地图可拖动县节点调整示意坐标。提供新增/删除节点与连接的基本操作、显式保存/确认、重新生成候选预览。人物和世界规则可编辑。点击章节能查看关联县，地图展示所属州府、主要地点和连接图例。提供下载结构化 JSON 和当前 SVG。

规划编辑保留本机恢复稿并标示未保存状态；离开工作台前先保存或保留草稿，失败不能静默丢失。程序刷新不得覆盖未保存编辑；使用可比较的 version/source_idea_hash。

## 所有权与验证

- 后端代理：`backend/`，规划模式/模型调用/SQLite/API/正文上下文衔接及关键回归测试。
- 前端代理：`frontend/`，页面与交互，可委派地图组件。
- 主代理：根目录与文档、集成/验证，避免并发改代理文件。

验证新增表兼容旧库、结构/引用校验、候选和取消竞态、总纲与规划 CAS、确认规划进入正文上下文、保存与刷新恢复。用隔离数据与模拟模型，不调用真实模型。界面构建必过；浏览器控制若仍不可用则明确记录验证限制。
