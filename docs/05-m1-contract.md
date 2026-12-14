# M1 实现契约

本轮实现本地可运行的 AI 首章审改版，并提供基础的确认、续章和 TXT 导出。完整事实台账、语义检索和模型审稿仍属后续。模型通过兼容 chat/completions 的服务接入；没有密钥时只提供明确标注、不调用模型的示例作品。

## 技术与任务边界

- 前端：`frontend/`，Vue 3 + TypeScript + Vite，使用 Tiptap 的基础段落编辑，支持中文输入法。
- 后端：`backend/`，FastAPI + httpx，SQLite 可先使用标准库 sqlite3 实现短事务与条件更新。
- M1 正文以纯文本为权威表示，编辑器仅开放段落；JSON 富文本及 ORM 迁移属于后续，避免当前同时维护两个可编辑真源。
- 根目录脚本、依赖安装、集成、文档与浏览器验证由主代理负责。前后端代理只修改自己目录。
- 不创建 Git 仓库或分支，不发布到云端，不调用未经用户配置的付费模型。

## 公共 DTO

所有 API 返回 JSON；异常为 `{"code":"VERSION_CONFLICT","message":"中文说明"}`，409 用于版本冲突。所有路径为 `/api`。

`Settings = {base_url:string, model:string, has_api_key:boolean}`。密钥不从 API 返回、不写日志。`base_url` 为兼容服务的 API 根路径（如以 `/v1` 结尾），后端追加 `/chat/completions`，也接受已带完整路径的地址。

`Work = {id:string,title:string,idea:string,genre:string,target_words:number,setup:object|null,source:"ai"|"demo",created_at:string,updated_at:string,chapters:Chapter[]}`。

`Chapter = {id:string,work_id:string,number:number,title:string,content:string,draft_version:number,confirmed_revision_id:string|null,confirmed_content:string|null,has_unconfirmed_changes:boolean,updated_at:string}`。

`Revision = {id:string,chapter_id:string,title:string,content:string,kind:string,created_at:string}`。

`Job = {id:string,work_id:string,chapter_id:string,status:"queued"|"running"|"completed"|"failed"|"cancelled"|"interrupted",stage:string,message:string,text:string,candidate_id:string|null,applied:boolean,error:string|null}`。

`Candidate = {id:string,chapter_id:string,content:string,base_draft_version:number,created_at:string}`。

`setup` 固定为 `{premise:string,characters:[{name:string,description:string}],world_rules:string[],chapter_goal:string}`；AI 暂拟资料在界面明确标注，不等于已发生剧情。

## API

| 请求 | 返回/行为 |
| --- | --- |
| `GET /health` | `{status:"ok"}` |
| `GET /settings` | Settings |
| `PUT /settings {base_url,model,api_key?}` | Settings；省略 api_key 保留原值；显式空字符串清除密钥 |
| `POST /settings/test` | `{ok:boolean,message:string}`；仅在用户点击时测试连接 |
| `GET /works` | `{works:Work[]}`，按最近更新排序；M1 小规模数据可包含章节 |
| `POST /works {idea,genre?,target_words?,title?}` | Work；创建空首章，默认章长 2000，界面可选 1500/2000/3000/4000；题材可选通用/玄幻/武侠/都市/悬疑，默认通用 |
| `POST /works/demo` | 创建标注示例的作品，含一章可审改正文与固定 setup；不调用模型 |
| `GET /works/{id}` | Work |
| `POST /generations {work_id,operation:"first"|"regenerate"|"next",chapter_id?,instruction?}` | Job；first 自动补起步资料后写首章；next 要求前章最新稿已确认；同作品最多一项运行中生成 |
| `GET /jobs/{id}` | Job；前端每 800–1200ms 轮询，text 为逐步积累的正文预览 |
| `POST /jobs/{id}/cancel` | Job；取消后迟到输出不能成为可采纳候选 |
| `GET /candidates/{id}` | Candidate |
| `POST /candidates/{id}/apply {expected_version}` | Chapter；同时检查候选基础版本，冲突返回409，禁止静默覆盖 |
| `PATCH /chapters/{id} {content,title?,expected_version}` | Chapter；乐观锁保存并保留历史快照 |
| `GET /chapters/{id}/revisions` | `{revisions:Revision[]}` |
| `POST /chapters/{id}/restore {revision_id,expected_version}` | Chapter；恢复为新草稿，保留旧历史 |
| `POST /chapters/{id}/confirm {expected_version}` | Chapter；确认已经保存的最新快照，保留正文与版本 |
| `GET /works/{id}/export` | TXT 下载；使用当前已保存稿，按章排序，界面标明包含待审稿 |

## 必须成立的规则

1. 初次生成/新空章仅在草稿仍为空且版本未变时自动创建待审稿。原始 AI 候选单独保存。已有稿的重生成一律预览比较后采用。
2. 接口变更版本使用短事务 compare-and-swap；多标签页冲突不能用自动重试覆盖。候选过期可查看/复制，不能伪装为安全覆盖。
3. 前端自动保存串行化；确认、切章、续章、恢复和采用候选前先保存全部输入并等待成功。失败保持编辑文本，错误可见。
4. 当前草稿写入 IndexedDB 或本机浏览器持久缓存并携带基础版本；重启恢复时对比服务器版本，不能覆盖新稿。退出操作前存在未保存内容时提示。
5. 生成取消、中断、超时、模型未配置、结构化输出异常都显示真实状态。没有收到完整完成信号/因长度截断的正文不得自动当作完整章节。
6. 模型调用真实可配置。通用写作包及玄幻/武侠/都市/悬疑四类题材预设随代码提供，首章按“起步资料→正文”两步执行；不强制作者预填设定。
7. next 上下文只引用确认后的正文，不引用原始候选或未确认新稿。M1 暂以有界的确认原文承接，不宣称已实现长期语义记忆；暂拟 setup 若可能与已确认正文冲突，则不作为权威状态。
8. 示例入口固定标注“示例，不调用 AI”；真实生成不能降级成示例文本并宣称成功。
9. 密钥只存后端本机私有配置（运行目录加入忽略规则），API 不返回，任何生成异常不得回显 Authorization 等请求信息。限制本地 Host/Origin，开发允许 localhost/127.0.0.1:5173。
10. 可用环境变量 `FICTION_DATA_DIR` 指定隔离数据库目录。后端启动将未完成外部生成标记 interrupted，不自动重新调用模型。

## 设计方向

产品暂名“砚台”。中文桌面写作工作台：深蓝侧栏、浅灰工作区、白色正文纸面、紫蓝强调色。新建入口突出一句话输入；写作时正文为主，右侧为创作资料与 AI 操作，底部明确保存状态。所有可见按钮应有真实行为，无占位的不可用管理菜单。手机宽度下侧栏可折叠，主要操作仍可达。
