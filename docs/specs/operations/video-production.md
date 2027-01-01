# 自动制片与视频投稿契约

公开选题也可用于[长图文与专栏](articles.md)。创作场次选中长图文时交给文章域，视频模式、模板、渲染与投稿开关均不参与。 两域观众评论反馈共用[原生评论生命周期](comment-operations.md)的当前来源资格；明确撤回的原生来源不能继续选题、生成或使用旧稿投稿，已完成作品与历史回执保留。

## 验收现状

本版支持独立选题、原声高光复剪、讲述混剪、按版本复核、投稿回查与单因素对照。两支本地样片及验证边界见[本版验收](../../../evaluations/results/20261218-code-to-video.md)。历史实模配音、ASR 与平台记录仅供对照。本版尚未向平台投稿，见[当前计划](../../plans/current.md)。

## 1. 目标与系统边界

本规范定义工坊自动化视频创作与投稿流水线。整体沿用工坊「核心持有状态与授权、推理与媒体服务解耦」原则：

- **频道分流与工坊控制面（`core/editorial.py` + `L3/L4`）：** 区分 `comment`（单视频 1–3 句短评）、`dynamic`（单点心情/轻量随想/成片预告）与 `video`（多镜叙事弧与高视觉信息增益成片，如 LoRA 微调前后对比、看片盘点、开源项目架构与 UI 演示、深度科普），持有选题来源、剧本与分镜 JSON、视频渲染作业状态机、发布模式开关（人工预览审阅 vs 自动投稿）、幂等投稿意图与平台回执。
- **推理与配音（外部 Omni 网关）：** `/llm/v1/responses`（`llm-default`）支持 Two-Stage Director（Stage A 章节大纲 -> Stage B 逐章分镜）输出结构化 Remotion JSON；`POST /v1/audio/speech` 负责生成高质量口播 WAV。
- **独立渲染工作器（Remotion）：** 通过受控本地子进程或专用构建镜像运行 `remotion render`，由 `remotion-studio/` 声明式模板清单（`src/templates/manifest.json`）与组件注册表（`src/templates/registry.ts`）按帧驱动渲染，支持 `1920x1080`（`16:9`）与 `1080x1920`（`9:16` 竖屏）画幅。
- **投稿执行（Web API / `biliup` CLI）：** 作为 `plugins/bilibili/backend` 下的独立受控适配器调用，按单次凭据生命周期复用工作站本地已登录 B 站凭据，仅在状态机完成终态核验后写入平台回执。

## 2. 制片流程与分镜

```text
[1. 自主选题或手动策划]  ──► video_topic + assess_editorial_channel + remotion_research.py
        │  (watched_video / public_incident / GitHub 仓库深度抓取 / allowlist 工坊文档 / 本地 UI 截图)
        ▼
[2. Two-Stage Director 剧本策划]  ──► remotion_planner.py (Stage A 章节大纲 -> Stage B 逐镜填充)
        │                              6 种视频模式 × 3 档时长预设 × 12 种插件模板（16:9 / 9:16）
        ▼
[3. 原声按入出点，讲述按配音时长]  ──► /v1/audio/speech + remotion_audio_qc.py + VideoAudioPackPlugin
        │                                     生成 narration.wav, audioEnvelope[], bgm.wav, 5 路 SFX, SRT/VTT
        ▼
[4. Code-as-Video 多镜动效渲染]
        └─► Remotion Studio (`dark_tech` / `aqua_light` / `cinema`, `registry.ts`, 虚拟运镜, 转场层, 节拍步进 reveal_step)
            + 媒体槽位插件 `VisualDirectorMediaSlotPlugin` + 浮动去框 `AquaOverlay` & 自适应 `SubtitleBar`
        │
        ▼
[5. FFmpeg 混音、Contact Sheet 与 VLM 审片]  ──► loudnorm 归一化 + 响度/时长质检 + contact_sheet.png + 可选 VLM 评审
        │
        ▼
[6. 审核/自动投稿分支 (preview_review vs auto_publish)]
        ├─ preview_review: 停留在「视频稿件队列」，等待工作台人工预览后确认发布
        └─ auto_publish:   仅在来源全公开、质检通过且无风控冷却时触发幂等投稿
```

### 2.1 结构化剧本与分镜契约（Code-as-Video Props）

模型仅生成受 Strict Schema 约束的**场景数组**与口播文本，不直接写任意可执行脚本或 shell 命令：

| 字段 | 说明 |
| --- | --- |
| `title` / `summary` / `tags` | 投稿标题（<=80 字）、简介（附公开来源 URL）、分区与标签。 |
| `video_mode` / `duration_preset` | 6 种创作模式（`commentary` / `daily_vlog` / `watched_roundup` / `project_showcase` / `explainer` / `self_intro`）、3 档时长预设（`short` 4–6 镜 / `standard` 8–12 镜 / `deep_dive` 12–18 镜）与画幅预设（`ASPECT_PRESETS`：`landscape_1080p`、`landscape_720p`、`portrait_9_16_1080p` `1080x1920`）。 |
| `scenes[]` | 有序场景列表（支持 1–24 镜），每项指定由 `VideoPluginHub` 注册的模板（10 个内置模板：`TitleCard`、`CodeWalkthrough`、`ChartCompare`、`MemeCutaway`、`QuoteSpotlight`、`TimelineSummary`、`ChapterBumper`、`ArchitectureFlow`、`UIShowcase`、`KineticStatement`，新增可组合 `MotionScene`、展示插件模板 `SocialThreadCard`、`UpdateSpotlight`，或运行期动态注册的 `VideoTemplatePlugin`），以及 `chapter_title`、`theme`（`dark_tech` / `aqua_light` / `cinema`）、`transition`、`camera_motion`、`avatar_layout`。 |
| `scenes[].visual_props` | 支持扩展结构：`chapter_number`、`stat_callout`、`diagram_nodes[]`、`diagram_edges[]`、`code_steps[]`、`ui_focus_regions[]`、展示插件字段（`thread_items[]`、`before_after`、`spotlight_points[]`、`extra_props`）、上传图片 `uploaded_image_file` 与上传短视频片段 `uploaded_video_file`（每任务最多 12 份上传媒体，图片 `<=8MB`，`.mp4`/`.webm` `<=30MB`）。 |
| `scenes[].original` | 原声镜头的 `clip_id`、`start_ms`、`end_ms`。对应已登记的独立高光，禁止任意路径、替换原画或同时添加口播。 |
| `scenes[].lines[]` | 原声及明确静默的自由动效镜头传空数组。讲述镜头使用口播台词（每镜最多 16 句），含 `avatar_cue`、`emphasis[]`、`reveal_step`、`visual_focus` 与逐句音效 `sfx`（`none` / `pop` / `whoosh` / `chime` / `chapter_hit`）。 |
| `sources[]` | 引用的公开来源标识（含 `observation` 公开非虚构观察记录、`brief_text` 最多 30000 字、`reference_urls` 最多 6 条与 `include_workspace_docs` 白名单仓库文档）；所有扩展视觉字段（含插件自定义字段、节点、代码步进、标注与焦点区）均经过 `assert_public_video_sources` 隔离校验，严禁引用 `owner` 记忆、凭据或 `dm_inbox` 私聊原文。 |

### 工程编辑与版本

工作台从视频详情读取 `job.revision`，在 `PATCH /api/v1/operations/videos/{job_id}/plan` 提交 `expected_revision`。Chat 的 `video_workspace` 用 inspect 获取同一修订。通用编辑缺少修订返回 422，旧修订返回 409。保存发生在原件引用事务内，写入时再核对身份、授权、状态和版本。包装编辑还核验成片审核版本，标题、简介和标签的变动可复用原编码，审核绑定随稿件更新。脚本简介最多 1,000 字，提交时另核对平台限制。标签去除首尾空白后不允许重复、井号前缀或内含逗号。

### 投稿前：先看成片，再写包装

在「视频 → 对应任务 → 成片预览与发布 → 稿件元数据」选择受众，生成标题和简介候选。每组文案以及每个建议标签给出对应分镜；可按问题、演示路线或原片主题取舍。选择候选只填入编辑框，保存后复用现有成片并重新绑定人工复核版本。旧版本不能覆盖已改稿。Chat 的 `prepare_video_metadata` / `save_video_metadata` 与工作台使用同一服务。发布前可用 1–10 个普通标签；当前两个投稿适配器的简介上限均为 250 字，超长先修改，保留片中来源与署名。

「查公开活动」只读[官方活动目录](https://www.bilibili.com/blackboard/activity-list.html)的前三页，按片中具体术语和当前展示时间筛选，显示链接、检索时间和命中主题。标题里的“AI”等宽泛词不能单独触发推荐。平台拒绝或网络中断时不重试绕过；界面区分无匹配、部分返回和不可用。目录展示期不等于征稿截止；请从活动规则核对指定话题、分区、时长、原创／首发、独家与账号资格，在创作中心手动选择。附有近期正式规则的候选可用成片实测时长、画幅筛查，干跑结果不算实测。账号资格、另行公告的截止与新增授权保留人工核对；过核验有效期后不再展示缓存条款。该查询不携带账号、稿件或普通标签；选词、存稿、查询均不会报名或发送。投稿页还须单独处理[创作声明](https://www.bilibili.com/opus/1208869908996161576)。开源 [biliup](https://github.com/biliup/biliup/blob/master/crates/biliup/src/uploader/bilibili.rs) 也分别存储普通 tag 与 mission 字段；工坊不从 tag 推断活动 ID。

### 2.2 Audio-First 节拍同步、包络闪避与视觉质检

1. **Audio-First 对齐与包络提取：** 逐句调用 TTS 合成 WAV，使用保留音高的 FFmpeg `atempo` 调整讲述语速（默认 1.25 倍，允许 0.5–2 倍），读取变速后的实测音频帧数并填充气口停顿；随后通过 `extract_audio_envelope` 计算逐帧平滑语音包络 `audioEnvelope[]`，在 Remotion 中驱动 BGM 自动闪避（说话时压低至 `~0.07`，停顿/章节过门升至 `~0.22`）与浮动 `AquaOverlay` 声纹光环。原声镜头保留裁切后的真实时码与音轨。工作台「环境就绪度与制片策略」及 Chat 持久控制项 `system.video.default_narration_speed` 共用策略。生成接口和工具允许传 `narration_speed` 覆盖当次讲述速度，工程清单记录实际倍率；变速参与配音复用身份，盲评副本默认沿用源工程速度。历史未记录速度的音轨按 1 倍认定。
2. **多音效与 BGM 套件：** `prepare_bgm_and_sfx_kit` 优先通过 `VideoPluginHub.audio_packs`（如 `FilesystemAudioPackPlugin` 读取 `assets/bgm/<pack_id>/pack.json` 并经符号链接校验）加载自定义套件，未显式选择时可复用 `assets/bgm/*.wav` 或合成 Lo-fi 和弦铺底与 5 路短音效（`transition`、`whoosh`、`pop`、`chime`、`chapter_hit`）。
3. **媒体槽位与 Contact Sheet / VLM 审片：** 工程生成阶段通过 `VideoPluginHub.media_slots`（如 `VisualDirectorMediaSlotPlugin` 以 `video_asset` 渠道生成 `1344x768` / `768x1344` 封面或 B-roll，并在未启用生图或后端不可用时无阻塞跳过）；渲染后处理阶段调用 `extract_scene_contact_sheet` 为每个分镜截取 45% 位置代表帧并拼合 `contact_sheet.png`（通过 `/api/v1/operations/videos/{job_id}/media/contact_sheet` 提供预览），支持触发非阻塞 `POST /api/v1/operations/videos/{job_id}/visual-review` 检查版式与单调性风险。

### 2.2.1 自由动效与可编辑时序（隔离候选）

Agent 与工作台共用制片领域：`video_workspace` 读取当前真实已登记模板、音轨包、构思参考及 Node/浏览器/FFmpeg/FFprobe 渲染环境就绪状态；指定账号/角色/版本工程后读镜头与工件，按 `expected_revision` 修改镜头或完整脚本，结构变化须重生成工程，按确切当前版本导出可编辑 ZIP。过期工程版本与撤回、异账号或角色素材拒绝。能力咨询不建立任务；实际创作在原 `video_production` 工具集内独立策划、生成、按需渲染或导出，只有明确要求投稿才进入原审阅边界。工具能力仅代表已具备接口或环境，不证明实际模型构思、本人试用或剪映本体打开。真实启用就绪后由[成长观察](../foundation/agent-runtime.md)产生可选生活事实。

参考 [video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft)（公开源码，Apache-2.0；音轨和演示媒体另有许可，未引入外部原件）。现有分镜、原声高光、主题与模板插件不变。新增 `MotionScene` 是可组合的场景图而非固定镜头卡；元素类型、父子分组、图层入出点、坐标/尺寸、可编辑文字/数字/真实数据、矢量路径、图/视频和文本遮罩、确定性关键帧缓动、独立相机与音效均由结构化契约管理，模型不得写执行脚本或任意路径。明确无声分镜有实际目标时长，讲述仍按真实配音，而原声不替换原画。当明确选择强节拍时，以已有音轨包真实PCM分析网格，静默片段末端可对齐节拍，原声和台词帧长不篡改；失配明确报错。用户在既有镜头编辑入口预览同一 Remotion shot、修改图层/轨道/关键帧并保存；生成当前版本可导出同源时间轴与完整可编辑工程，包括源码、原有依赖锁、已准入素材、字幕和音频，公开来源和原稿权限在导出时复核。现有注册音轨包通过列表与策划/脚本编辑 `audio_pack_id` 明确选择；非法或已撤回条目拒绝，不静默改用另一音轨。清空选择复用默认策略。`GET /motion-references` 提供上游 Apache-2.0 文档元数据（124 条镜头、150 个风格、10 类）；构思参考不执行代码、不下载演示、不自动生成版权音乐。模型自主决定镜头的真实结构；用户可在编辑器查看并选择 `recipe_reference`，不能把参考索引误认为 150 个逐项复制模板。所有图层直接编辑，预览实例按需打开，不同时挂载全片多个播放器。

`GET /{job_id}/media/timeline` 返回由实际 Remotion props 编译的绝对帧 `shots/motion_layers/captions/narration/music/sfx/transitions`。`POST /{job_id}/export-editable` 与 `GET /{job_id}/media/editable` 制作、回读绑定本版的 ZIP；改稿必须重新生成，不可返回旧版本。此 ZIP 还包含 `tools/export_jianying.py`；用户在本地显式运行使用 pyJianYingDraft 0.3.1 生成独立原生草稿，不自动安装到系统剪映目录、不投稿。无字幕无音轨的 visual plate 仍保留原图、镜头、运镜与图层内动画；原生草稿逐镜切 plate、字幕和原声/讲述/Music/SFX 各有独立轨道，帧时间换算用各起止点而非累计舍入。BGM 使用同帧钟语音闪避音轨，可在剪映调整整段；原始音轨与所有内部 motion layers 仍在可编辑 Remotion 工程。原生草稿本地路径绑定，移动后需重新按本地导出生成；内部 motion layer 不声称变成剪映原生关键帧。后处理按真实画面长度裁切音轨，原生贴合测试与最终同源音频攻击另核验。当前仅为隔离候选；真实 363 帧音画、浏览器编辑/刷新、独立原生草稿与 75 帧原声及字幕验收见[Code to Video 验收](../../../evaluations/results/20261218-code-to-video.md#2026-12-31自由动效与分轨验收)。外部模型输出速度、完整构思质量、上游 150 种视觉逐项复核、Windows 剪映本体打开仍未验。

### 2.3 工作台辅助接口与本地 UI 截屏

- `POST /api/v1/operations/videos/pitch-ideas`：结合已看视频、公开记忆与输入提示，产出跨 `video` / `dynamic` 渠道的选题建议（`VideoIdeaPitch[]`）。
- `POST /api/v1/operations/videos/{job_id}/capture-ui`：仅限本机回环地址（`127.0.0.1` / `localhost`）的 Playwright Chromium 1920x1080 截屏，直接存入任务的 `public/uploads/` 供 `UIShowcase` 聚焦高亮。
- `POST /api/v1/operations/videos/{job_id}/uploads`：支持上传公开参考图片（PNG/JPEG/WebP）与 `.mp4`/`.webm` 录屏片段（Magic-byte 校验，`<=30MB`），并在生成工程时自动绑定未手动指定的视频片段。

### 2.4 运营时段复盘

自然收尾冻结截至运营结束时的七天公开记录，并单独标出触发收尾的本轮活动。角色从实际观看内容、互动回执和待审选题中挑具体片段，为动态和视频写一份共同的剪辑稿。画面有片名、作者、原话或阅读证据与出处，待审选题保留待审状态。投稿简介用角色自己的话介绍本片，投稿标签包含「大肥鱼」与「deepseek」。自动与手动制作均沿用现有配音、时间轴、渲染和投稿入口。同一账号、角色与定时任务键重复准备时复用已有稿件，并保留第一次冻结的事实、剪辑稿与之后的人工修订。

数据图显示传入原值。零值没有柱形，负值从零基线向左延伸，不同单位仅列原值。普通策划降级时可用文字呈现来源已有的观察点。渲染节点使用安装在本地的 Remotion CLI，生成工程带有模板组件、锁文件和素材目录，可在仓库依赖版本下编辑与重渲。干跑可用于工程预检，取得实际成片后才能投稿。[Remotion 命令文档](https://www.remotion.dev/docs/cli/render) · [Mux 的数据视频实例](https://www.mux.com/blog/visualize-mux-data-with-remotion)

### 2.5 选题、复剪和反馈

工作台、日程和管理员 API 使用同一个 `VideoEvolution`。状态按账号、角色与版本隔离。协议在 `core/video_creation.py`，插件在 `app/plugin_wiring.py` 装配。各来源、反馈读取与实验因子分别在注册表隔离执行。模板、素材槽位、音轨包仍由视频插件中心提供。

以下路径相对 `/api/v1/operations/videos`。操作流程见[制作、审核和比较视频](../../guides/operations.md#制作审核和比较视频)。

| 入口 | 行为 |
| --- | --- |
| GET 根路径、POST /opportunities、DELETE /opportunities/{key} | 读取候选、添加公开线索、撤回该线索。其他来源包括完整公开观看、公开记忆、获准的虚构日常、已保存的高光和已核实投稿下的观众留言。虚构故事标明出处，不能充当现实经历的凭证。 |
| POST /select-topic | 以来源 ID 绑定策划。重复选择复用工程，保存选题依据和自主选择时的问题、发展、预期观感。自动调度可放弃本轮。撤回、记忆变化及故事可见性在后续制作和投稿前复核。 |
| POST /from-highlight | 以高光 ID 和可选区间转成原声分镜。旧素材缺少创作者归属时仅可手动处理。保留原场时码，把片内的台词、弹幕与情绪换算到镜内。 |
| POST /{job_id}/review | 绑定成片摘要与版本。记录叙事、画面、声音三项和复核意见。退回必填原因。改稿或重渲后保留历史，旧结论失效。 |
| GET /{job_id}/evolution、POST /{job_id}/feedback/refresh | 返回当前版本的反馈、可比较因素与实验记录。读取原回执时也可复用同次公开核查结果。只保存核实稿件编号、作者和公开状态后的非负整数指标及已收录的同稿公开评论，连续相同快照合并。保留零值，缺项留空。 |
| POST /{job_id}/experiments | 记录假设，在独立工程中仅改一个字段。内置因素按分镜提供句间停顿、转场停顿或原声首镜入点。复制已质检的逐句音轨前预留空间、核对摘要。 |
| GET /{job_id}/experiments/{key}/play/{side}、POST /{job_id}/experiments/{key}/vote | 双方通过质检后按固定随机顺序播放 A、B。检查版本、模板、原始配音和上传素材，改稿后需重新比较。一次记录选择和意见，可都不采用。可迁移的节奏值只影响后续选题策划，不改号主策略，私下意见不进入公开提示。 |

同一工程按镜头 ID 记录受影响范围，复用未变的配音与裁切素材，最终视频仍整体编码。渲染输入检查素材、字幕与镜头时码，输出核对实际解码帧数、音轨静音和削波风险。叙事与字幕遮挡需看成片。反馈用于发现新问题和复盘，累计播放或互动数不说明某次改剪的因果效果，也不能推算逐秒流失。

收件链已经核验过账号作品、公开楼层和发言者时，复用该条原楼观察进入创作选题，不另发起评论轮询。保留 BV 与原评链接、实际文字和身份绑定；同账号同角色的历史公开制片回执可以证明工坊投稿，不绑定回执的账号视频仅称为账号投稿。工坊回执不证明角色自主作者。由公开观察晋升的账号反馈在选题、规划、脚本编辑、生成和续跑按当前凭据绑定账号、角色及可核验原楼复查，当前无账号或旧账号不同不允许借原观察的账号继续；普通无账号公开来源仍不受该专属规则影响。角色版本更新不重新消费已处理的同一反馈。普通互动可留在原楼，由角色选择具有具体问题或改进价值的后续作品，无策划判断时不把反馈自动变成制片任务。没有原楼绑定的旧反馈样本保留人工复盘，不自动选题。生成和复核时核对原楼文字及归属是否变化。新反馈派生稿初始留审（视频 preview_review，文章 draft），不自行继承外发授权；号主审核并明确确认时仍走现有投稿入口。

### 2.6 成片来源复核

- 制片按任务绑定账号、角色和角色版本。公开记忆由 Persona 按引用偏好投影，策划输入的记忆标识、内容版本与偏好版本单独保存，复制实验工程时沿用。改写脚本或移除引用字段不能消除原授权约束。引用观察记录须仍可公开、未归档且属于当前创作身份。
- 工程清单绑定实际装入的图库表情、角色动画、原声高光及裁切区间。自动选图和指定素材共用图库授权，内置清单不能复活已删除、停用、撤回或仅限互动的素材。渲染前校验工程参数、素材和动画帧，渲染完成时再次检查来源。无法确认图库来源的旧工程需重新生成。
- 复核与投稿共用来源校验。历史决定保留在 `review.history`，`review.source_error` 说明当前阻断原因。来源失效时不能通过复核或提交，当前创作身份仍可退回修改。关闭自动投稿仍可策划、渲染和复核。

## 3. 凭据复用与发布控制开关

### 3.1 凭据隔离（不落仓库、不进提示词）

- 沿用本地秘密存储中的 B 站登录凭据（`SESSDATA`、`bili_jct`、`DedeUserID`），优先走原生 Web 投稿接口；调用 `biliup` CLI 时仅在受限临时目录现生成一次性 `cookies.json`（权限 `0600`）并在 `finally` 中立即清理，日志严格脱敏。

### 3.2 发布模式与幂等回执

- 策略 `video_production.publish_mode` 默认为 `preview_review`。工具只排审。工作台人工投稿必须带已通过复核的版本与成片摘要。审核、确认投稿和平台受理分开记录。
- 自主制片在任务创建时记录发布模式。允许自主投稿时，可在质检通过后按当前授权直接提交。定时收尾另核对服务端窗口。手动高光转制与实验副本默认留审。统一由 `publication_gate` 给出阻断原因，提交前再次检查 T2 授权、急停与验收模式、额度和冷却、账号、角色、素材、文件版本及已有回执。退回或失效的复核会阻止提交。
- Web 上传分片完成后，写入账本和 `publishing` 状态在同一事务内预约一次 `add/v3` 提交。`canonical_intent("bilibili", "video_publish", content_hash, character_id)` 按账号和成片去重。明确拒绝仅可由原任务在当前绑定身份和原回执匹配时人工确认重投。提交结果不确定时置为 `publish_uncertain`，回查原提交，保留禁止重复投稿的状态。
- 正确的 BV 或 AV 回执将本地任务置为 `published`，`platform_state=submitted` 表示创作中心已受理。`POST /api/v1/operations/videos/{job_id}/publish/recheck` 只读核对原编号与作者，确认匿名可见后才记录 `public_visible` 和公开地址。

## 4. 模块布局与验收入口

- `POST /api/v1/agent/digest/{day_key}/promote-video`：将日报中的公开非虚构 `ObservationItem` 转为带 `"observation"` `PublicSourceRef` 的结构化制片简报（严格拒绝 `scope="owner"` 或 `fictional=True`）。
- **L0 频道分流与视频插件契约：** `src/tuber_studio/core/editorial.py`、`src/tuber_studio/core/video_plugins.py`
- **L3 技能模块化拆分与插件中心：**
  - `src/tuber_studio/agent/skills/video_plugins/`（`hub.py`、`builtin_templates.py`、`showcase/{social_thread,update_spotlight,visual_director_slot,audio_packs}.py`）
  - `src/tuber_studio/agent/skills/remotion_assets.py`（严格 Schema、素材暂存、上传校验、公共文本隔离收集）
  - `src/tuber_studio/agent/skills/remotion_research.py`（GitHub 深度抓取、白名单仓库文档、回环 UI 截屏）
  - `src/tuber_studio/agent/skills/remotion_planner.py`（Two-Stage Director、6 模式电影级兜底、选题 Pitch、场景默认值规范化）
  - `src/tuber_studio/agent/skills/remotion_audio_qc.py`（逐帧包络、Lo-fi BGM + 5 路 SFX 套件、Contact Sheet、可选 VLM 审片）
  - `src/tuber_studio/agent/skills/remotion_video.py`（状态机编排与 `TaskRuntime` 工具注册）
  - `src/tuber_studio/agent/skills/creation/`（选题依据、实验记录、反馈与偏好）
  - `src/tuber_studio/agent/skills/remotion_original.py`、`remotion_project.py`（高光引用、配音复用与工程生成）
  - `src/tuber_studio/agent/skills/remotion_review.py`、`remotion_inputs.py`（版本复核与素材校验）
  - `src/tuber_studio/agent/skills/remotion_sources.py`（工程来源与授权复核）
  - `src/tuber_studio/agent/skills/remotion_publication.py`（投稿授权、幂等事务与回执核对）
- **L4 HTTP 路由：** `src/tuber_studio/app/routes/video_production.py`、`video_evolution.py`（`/api/v1/operations/videos/*`）、`src/tuber_studio/app/routes/observations.py`（`/api/v1/agent/digest/{day_key}/promote-video`）
- **回归测试：** `tests/agent/test_video_plugins.py`、`tests/agent/test_remotion_cinematic_pipeline.py`、`tests/agent/test_heartbeat_and_remotion.py`、`tests/agent/test_video_rich_inputs.py`、`tests/agent/test_remotion_dynamic_memes.py`、`tests/app/test_video_production_routes.py`、`tests/architecture/test_layer_boundaries.py`、`tests/architecture/test_plugin_boundaries.py`
