# 2026-12-31 共享图库 · 社区目录与动作语用

隔离开发基线 6075e57e，生产版本 024ec728（06:50 完成切换）。正式图库、账号、GPU 与公开消息均未修改；公开目录仅索引订阅已上线。Windows 临时独立副本使用既有 Python 环境，数据存到 pytest 临时库。

## 真实公开源

实际运行项目既有 safe_fetch_bytes、RemoteManifestSourcePlugin 和新增原生目录解析，不请求原图字节。目录修订两次读取使用固定历史版本，模拟同一个订阅的版本更新（给解析器相同逻辑 URL），而非合成数据。

| 来源 | 旧修订 | 新修订 | 旧项数 | 新项数 | 新增 / 改动 / 撤回 | 获准下载候选 |
| --- | --- | --- | ---: | ---: | --- | ---: |
| [EDMOK/blue-fish-archive](https://github.com/EDMOK/blue-fish-archive) | bbc927df5e095e47c603060ea418a22058f21f8a | d62163ec038b8406690689a3f9c308133a1e620f | 353 | 395 | 42 / 0 / 0 | 0 |
| [Loping151/dsh-nekowhale-stickers](https://github.com/Loping151/dsh-nekowhale-stickers) | d20124c7880a1b06378a0f6ec35dcc4c34263f69 | 8daf4961af71a0a9c216b273d538ada0058ec42f | 320 | 322 | 2 / 0 / 0 | 0 |

实际再读 [EDMOK 线上 JSON](https://fisharchive.cc/stickers/index.json) 和 [Loping 作者索引的 main 原始 JSON](https://raw.githubusercontent.com/Loping151/dsh-nekowhale-stickers/main/meta/nekowhale.json)，首读分别 395 / 322，二次刷新两个均 not_modified，未返回新库存和可下载候选。EDMOK 是混角色目录；Loping 包含 286 单人和 36 双人项。目录级授权或标签的授权不当作图片授权，图库可发数不相加，不纳入 Aqua LoRA。

回归测试用隔离订阅检查迭代新增、同条改动、撤回、重复、拒绝静默转为下载清单、禁止自动核准及零原图读取。既有明确许可的通用 entries 格式和 [issue 32 的 CC0](https://github.com/lmy414/ai-girl-stickers/issues/32) 保持原流程。

## 真图与动作证据

对既有捆绑目录中的 8 张 CC0 WebP、已登记的 nap.png 与 motion-sleep.gif 做了实际像素审看，未下载第三方新图、未将其认作本角色新资产。nap.png 为趴卧睡觉，GIF 首帧站立、中途坐卧、末帧趴卧；GIF 取实际播放时间的首中末，完整解码得到三帧，静图得到一帧。多帧 dHash 不相同的睡眠静图和动图，明确同一动作语用组后，在短名单只保留一个代表；同一会话送达后两个版本共同冷却，另一账号仍能选用，重复回执只结算一次，人工动作组及独立表达字段不会被自动重写。null 是选图服务的实际合法终态。

8 个像素审看后手工标注的示例场景：被熟人戳鼻子、赖床、想吃蛋糕、累趴了、送花、电脑出错、喊话、思考。以这些实际图片和图库服务做候选检索；初次 top-1/top-3 都是 7/8，漏召回喊话图（“我有话喊”与“喊话”标签字序相反）。通用的短动作词邻近字符覆盖低权重修复后，开发样本 top-1/top-3 都是 8/8；另有通用隔词／逆序及远距不匹配检查。它只是候选召回，最终选择仍允许 null。样本是已知语境的开发验收，不是未知对话盲测、图像模型生成效果或生产 VLM 准确率。没有测出的真实使用场景不视为已有覆盖。

## 回归边界

初次 132 项后端回归全部通过，含图库、源插件、采集、API、结构守卫、私信和动态。最后的短动作召回修订另跑图库与私信/动态相关回归，70 项全部通过（73.43s）。实际 Python OpenAPI 导出确认 MemeInteractionLabels、MemeLabelEdit、MemeUpload 三个 schema 均含四个新字段。唯一集成分支实际生成 schema，统一后端98项通过，修复唯一跨测试 fixture 引入问题后针对性71项通过；Wechaty 10项、前端15项及 typecheck/Vite 构建均通过。Edge 实际工坊私有请求绘制、PNG 解码、原图下载一致与刷新回读通过；没有平台发送。未调用现有生产视觉模型，未测试真实 QQ/TG 平台收发/原生播放。

## 正式工作站读回

12/31 02:48 完整回退快照 `f64ec55a-20261230T184852Z` 已核（205,379,113 bytes，原库 840,814,592 bytes，验证标记存在）。Windows SSH 桥中断在阅读器与微信宿主启动后，应用和 HTTPS 未启动；06:50 恢复连接，从原切换状态接力，不重复备份。`024ec728` 四服务全部 healthy、TLS `/dafeiyu/healthz` 返回 ok。切换前后原唯一启用 19:00–23:00 排班/90分钟动态间隔、授权、100 条意图（65 发布/34 待审/1 回执不明）及 5 条持久审核队列的状态/原回执相同，5 个外部社交适配器均 offline，闭窗内不发。

实际登记 `EDMOK 公共表情索引` 395 项、`Loping151 猫鲸动态表情索引` 322 项，均首读新增全部目录项、12h周期、`metadata_only=true`、`auto_approve=false`、无错误；两次同步 processed/accepted/added_inbox/auto_approved=0。生产共享图库37、待审20前后相等，未新增可发送图片。标签与动作组仍需获准模型在真实图库重标，原生表情及跨端真实播放等待账号再联调。
