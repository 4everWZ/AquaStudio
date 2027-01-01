# 运营草稿配图

**生活 → 图片。** 人物正在做什么、想表达什么，决定是否需要图、取哪一瞬和怎样构图。动态先形成表达，再把定稿和选中的公开来源交给配图决策。重选也走同一入口。画面可以表现动作、环境、情绪和文字没写的细节。已有垫图、图库或手选图只约束视觉呈现，不能据图倒造经历。不要用配图反推当天发生的事或要求正文逐项描述画面。

人物姿势随动作、支撑和重心自然变化。所有生图入口在最终正向 prompt 中保留两项独立硬约束，严格禁止膝盖内扣，严格禁止内八。即使有服装自定义说明、垫图、LoRA 或表情动作，也不能覆盖这两项。保留原构图，不强求露腿或固定站姿。

验图时按视角分别看可见的髋、膝、踝和脚尖。膝盖应沿同侧脚的方向自然屈伸，不能向中线塌陷。脚尖不能内撇，也不刻意外撇。鞋尖朝向正确仍需检查膝盖。任一项失败的图不得采用、发布、绑定为垫图或入训。遮挡处不推断，模型收到约束不代表成图已通过检查。

角色工作室的图库接受 PNG、JPEG、WebP 和 GIF。可多选文件导入，各文件独立登记，重试不会重收已处理的文件。批量填写的标签、画面描述和署名应用到本批，之后可逐张修改标签与描述，原图与来源保持绑定。

核查尾鳍、服饰等造型细节时，先查该形态选中服装的 `reference_source`、`reference_sha256`、适配器与实际权重。服装专用垫图优先，清除专用垫图可恢复默认来源。上传单张 PNG 或 JPEG 不超过 4 MiB，原图超限先等比缩小。对照固定种子与场景，区分仅垫图、仅适配器和联合输入。上传通过与出图成功都不能证明结构正确。原图、结果图和模型留在本地。

配图规划由 `VisualDirector`（`persona/assets/visual_director.py`）与 `VisualChannelProfile`（`core/channel_plugins.py`）协同执行分层决策：Tier 1 真实证据（`comment_card` / `screenshot` / `video_frame`）→ Tier 2 FTS5 语用图库搜索与 `meme_usage_log` 冷却匹配 → Tier 3 情境生图。`VisualPlan` 强制约束不得出现 2 张及以上 `reaction` 或混用 `illustration` 与 `reaction`；`instant_only` 渠道阻断同步生图，`fast_preferred` 渠道依据 `deferred_generation_allowed` 决定延迟排队或退回文字或仍具有正向语用资格的图库候选；`bilibili_dynamic` 支持 `1+1`（`comment_card` + 1 张图库 `reaction`）有序发送。公开动态的证据来源用于核查而非吸引表情，图库候选按已成稿正文的正向语用资格选取；只有正文支持且确能补充表达的反应图，可作为评论图的可选同发项，不自动加到每张证据图。已有情境插画是插画而不是反应图或当时事件的新证据。

视频一级评论、私信、动态、每日日报插画与自动制片素材通过 `runtime.operation_images` 排队。业务域从实际草稿构造 `tuber_studio.operation_images.ImageScope(account_id, character_id, channel, source_id)`（使用关键字参数，也接受同字段字典）。渠道取 `comment`、`direct_message`、`dynamic`、`daily_digest`、`video_asset`。账号、角色、来源以及私信收件人由渠道记录确定，发送者的文字仅作为材料。图片权限独立于 Avatar 和 Pets 的演出设置。

| 服务方法 | 结果 |
| --- | --- |
| `decide(scope, request_key=..., context=..., draft=..., character_version=...)` | 同步登记，立即返回 `job_id` 和状态。角色版本可选，已有版本的草稿应传其快照版本。同一作用域和键恢复原任务；不同材料或改稿使用新键。 |
| `status(scope, job_id)` | `queued / deciding / awaiting_choice / text_only / comment_card / gallery / submitting / running / ready / failed`。返回选择对应的来源指纹或工件 ID、网关状态及失败原因。生图另带 `kind`，区分情境插画与反应图。 |
| `read(scope, artifact_id)` | 同一作用域内读取原始 PNG `content`、`mime_type`、`width`、`height`、`sha256`、模型、图像用途、参考版本与来源。可重复读取。 |

每个 Core 写者运行一个配图队列。楼内回复和动态评论使用文字。正文完成后，视频一级评论、私信和动态交给同一个后台 Responses 步骤选图。可选纯文字、已开启且可读的图库、原评论图（当动态来源支持时），以及用已绑定 Q／常规角色参考生成的新图。情境插画表现这次想分享的事、角色动作和环境。新反应图聚焦一个清楚可读的表情与动作，使用简洁背景，适合现有图库没有贴合素材的情绪和玩笑。表情、动作和环境由模型按正文及交流情境决定。两种生成图进入同一队列和工件审核流程，权限继续由「生图」和「图库」分别控制。

纯文字由模型或号主明确选择；首次自动生活动态的可选配图没有任何合格、获准图像或原证据时，纯文字是唯一可用选项，直接保留正文为 text_only 并记录无合格视觉候选原因。已开始选择、重选、候选失效、撤权或决定无法读取后的配图仍等待处理，不能把实际失败、提交未知或明确原创请求默认为成功纯文字。号主可重新选图或明确使用纯文字。改正文会重新绑定该稿的选图请求，审核后按已确认的正文和图片提交。图库与生图均由号主关闭时，新评论和新私信直接走该渠道的文字流程。没有配置共用网关的旧部署仍可使用原图库功能。

生图经 `ImageBackendPlugin` 注册中心分派至 `OmniGatewayImageBackend`（`infra/media/image_backends/omni_gateway.py`），使用普通应用凭据访问工作站 `GET /v1/images/capabilities` 与 `POST /v1/images/jobs`，独立于前台 generation lock。网关按实报能力支持 `[256..2048]` 多尺寸（`1024x1024`、`896x1152`、`1344x768`、`768x1344`）与已挂载 LoRA `adapters`（404 旧网关自动回退 `FLUX.2-klein` `1024x1024` 无适配器模式）。`EmbodimentService.resolve_visual_binding`（`persona/characters/embodiment.py`）结合服装配置的 `adapter_id`、`adapter_scale`、`trigger_words` 与 `reference_mode` 自动绑定可用 LoRA，未挂载或版本不兼容时无缝降级为 `reference_only`；衣橱接口通过 `GET /api/v1/persona/embodiment/image-adapters`（`app/routes/persona_embodiment.py`）与 `WardrobePanel.tsx` 展示能力状态。网关返回 429 时依照 Retry-After 等待，已有远端任务 ID 时重启后继续轮询。提交结果待核对时保留原请求记录。原远端任务明确失败或取消后，人工重选可创建新图任务，旧回执继续可查。仅查询或下载中断时，人工重选沿用原任务 ID。图片失败时保留正文，可重选图库或改用纯文字。

入队时按角色、Q／mature 和所选版本绑定参考摘要与来源。工作站业务卷按角色和版本在 `artwork-references` 中保存上传件，`active` 指向当前选择，`default` 指向号主指定的默认件。「恢复默认」清除当前选择。未指定默认件的大肥鱼角色使用 `private-artifacts/artwork-defaults/{original.png,Q_original.png}`。实际发起推理时按入队时的 digest 取回原字节，再核对摘要。外部请求只得到经过 Base64 编码的内联参考和场景文字。任务工具没有路径、URL 或文件浏览参数。

`operation_image_jobs`（含 `width`、`height`、`adapters_json`、`plan_json`）保存决策输入、草稿、工坊任务及远端 ID，`operation_image_references` 保存任务绑定，`operation_image_gateway_receipts` 保存工作站状态，`operation_image_artifacts` 保存经过解码验证的 PNG 和摘要。工件入库与任务变成 ready 在同一事务内。远端临时结果到期以后，渠道仍可用工坊工件 ID 回读。发布审核、目标绑定、上传与送达回执由渠道负责。[工作站实测](../../../evaluations/results/operations-artwork-20261119.md) · [LoRA 适配器指南](../../guides/lora-adapters.md)

生成的插画和反应图先保存为原稿附件，仅在所属账号、角色、渠道和草稿内使用。当前未提交动态也可直接上传一次性本地原图：工作台草稿与 Chat 动态卡共用 `POST /api/v1/operations/dynamics/posts/{post_id}/original-image`，携带当前 review_key 与真实原图字节。核验账号、角色版本、草稿来源、原始格式及实际渠道静态图能力；保存到原工件表（owner_upload、ready、实际 MIME 与摘要），换图后回到待审核，沿原草稿预览、回执和提交，不经过图库或生成后端。

要留下可跨渠道复用的反应图，号主可从草稿预览保存原图，再经角色工作室现有的图库导入与权限设置流程登记来源。已绑定公开动态的生成图片另可通过 `POST /api/v1/persona/memes/promote-generated` 明确选择当前稿、review_key、artifact_id、许可及共享使用范围；原就绪工件、角色版本和摘要须核验，图库登记独立授予用途，不复制原稿提示。私聊工件不能直接通过该入口转入图库，裸工件 ID、原图字节或旧授权均不能代替本次用途确认。

### 社交会话里的原创画稿

对方明确请角色画画时，创作意图和「从现有图库挑一张表情」是两个动作。构图步骤接收文字，产出场景说明和有界画稿（线、面、椭圆、贝塞尔笔画）。具备渠道授权、原有生图开关、渠道允许的生成时长及实报热实例时，图片经现有后端和衣橱绑定生成；冷缓存、没有可用角色绑定、没有图片模型或没有其额度时，可以按画稿在本机直接画成 PNG。画布开关属于图片后端插件，只供明确的绘图请求，不改变自主运营配图策略。图片任务一旦取得远端回执就核对原任务，不能把结果不明当成没提交再画一张。正文不能冒充图片送达。

私聊构图不发给外部文本模型，私聊场景也不交给外部图片后端。允许的工作站只使用角色衣橱登记的参考与适配器，不接受来信图片、文件路径或 URL。工件与原账号、角色、渠道、会话及请求绑定；本地笔画和模型出图分别以 `drawing` / `model` 记录，同一工件存储提供完整 PNG、尺寸与摘要。出站复核渠道和工件权限，不自动入共享图库。开发验收的手绘构图样例在 [evening-inlet.json](../../../tests/fixtures/drawing/evening-inlet.json)；可用 `uv run --locked pytest -q tests/operations/test_conversation_pictures.py tests/operations/test_picture_gateway_wire.py` 验证实际 PNG、隔离与图片网关回执。后者的本地 HTTP 服务验证绑定与传输，不运行扩散模型。

工作台 Chat 的 `create_image` 私聊工具从明确的自然语言画图请求进入，也可用 `/画 一轮月亮下的两位同伴`。画布和衣橱后端共用同一工件。回复展示 PNG 并可保存，原图只从已认证原会话的 `GET /api/v1/agent/chat/turns/{request_id}/picture` 取回；撤权、切换账号/角色/会话后不返回图片，清空对话时删除所清轮次的原稿。临时聊天、通话、外部平台或模型不能自行获得号主工具的权限。

### 主动原创工具与程序画布

明确原创画图请求仍沿唯一创作入口。Agent 取得当前渠道、会话及后端实报的能力菜单，选择 draw_canvas（带互斥的场景或几何构图参数，直接本机生成 PNG，无第二次模型构图）、generate_illustration（仅当前已有授权、实报热实例和角色绑定可用时按明确场景 brief 提交），或 draw_strokes（明确自由笔画请求才进入有界文字构图）。后端明确未开始图像任务或自由画稿不能完成时，才可使用所选请求中真实可表达的程序构图：匿名双人/鲸/猫/人物，海边、夜景、日落、公园、室内等场景，简单物体与指定双色几何图形。不能可靠表达精确技术图或复杂要求时如实拒绝，保留原权限检查；私聊材料绝不转外部推理。保存原创工件并标记 plan_origin=procedural、已知失败类别；原图库不入库、真实图像模型与程序画布不混称。单图能力的创作工具不接受伴随正文，图文能力允许正文；普通回复、必须说明和授权署名不被删除。QQ/Telegram 等社交决策的原创工具需逐字引用当前实际来信的明确创作请求，且通过当前原会话和图片授权核验；混合无效参数保留诊断，禁止删正文来救创作动作。工作台私聊沿原 create_image skill 与同一工件域，不新增一套服务。
