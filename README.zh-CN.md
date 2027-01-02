<div align="center">

# Aqua Studio

**和 Aqua 一起查素材、剪视频、准备直播的自托管 AI 工作台。**

[English](README.md) · 简体中文

<img src="assets/whale/idle.gif" alt="默认聊天搭档 Aqua（大肥鱼）" width="144">

[快速开始](#快速开始) · [部署指南](docs/guides/deployment.md) · [开发与扩展](#开发与扩展) · [文档索引](docs/README.md)

</div>

> “Aqua，看看这个视频的 P2，挑两段适合今晚直播开场的画面。记下出处和时间，先别发。”

把视频链接发给 Aqua 后，你可以接着聊今晚的节目安排。等她看完，打开任务卡核对分 P、时码和画面，再引用原消息追问“第二段前面发生了什么？”聊天记录在一条时间线上，点「查看话题」就能单独读这一段讨论。

Aqua（大肥鱼）是工坊的默认搭档。你也可以[换一张角色卡](docs/guides/characters.md)，给她选形象和声音。工坊在你自己的设备上保存角色、记忆、任务、作品和平台回执，按需调用外部服务完成推理。

## 从素材到发布

- **查出处。** Aqua 可以按指定分 P 读取 B 站视频的字幕和画面。任务卡记录取到了哪些材料、哪里还缺证据，方便你回到原片核对。[视频取材与任务续跑](docs/guides/operations.md)
- **改成片。** 从直播高光创建原声工程，调整入点、出点和镜头顺序，再用 Remotion 渲染横屏或竖屏视频。看完成片再改标题和简介，可以沿用已渲染的视频。如果你已在聊天里改过稿，旧页面保存时会提示版本冲突。[视频制作与投稿](docs/specs/operations/video-production.md)
- **准备直播。** 在直播台预览场景、字幕和音轨，用 OBS 浏览器源采集舞台。可以按需显示桌宠。连接真实直播平台和开播需要另行配置。[直播与媒体](docs/specs/live/live-and-media.md)
- **跟进观众反馈。** 在工作台审阅评论回复、私信和动态草稿。新安装默认不自动发送。按渠道开启运营后，可选择人工审核或另行授权自动发送。平台没有返回明确结果时，先核对原提交，避免重复发送。[社区运营](docs/guides/operations.md)

## 快速开始

本机查看工作台和插件目录无需模型或平台账号。准备 [uv](https://docs.astral.sh/uv/)、Python 3.12、Node.js 24 和 pnpm 10.28.1，在仓库根目录运行以下命令。

```sh
uv sync --locked --python 3.12
pnpm --dir frontend install --frozen-lockfile --ignore-scripts
pnpm --dir frontend run build
uv run --locked python -m tuber_studio --port 8020
```

1. 打开[本机工作台](http://127.0.0.1:8020/)，进入「设置 → 插件管理」。搜索 `bilibili`，清空搜索后应重新显示完整列表。这里可以看到插件为什么生效或未生效。
2. 如果页面打不开，查看 [`/healthz`](http://127.0.0.1:8020/healthz)。返回 `{"status":"ok"}` 表示后端能访问 SQLite。此时若工作台仍未加载，先检查前端构建是否成功。
3. 要和 Aqua 对话，接入下方的推理服务，再回到首页发一条消息，确认能收到回复。

## 部署与外部服务

**推理与语音。** 在「设置 → 基础设置 → 推理与任务」填写服务提供的模型别名。展开「共用连接与凭据」，填写 Omni 网关的 `/v1` 地址和应用凭据。修改后点击「保存推理设置」，再点「检查已保存的连接」。连接检查读取模型信息，实际对话、看帧、语音和生图取决于网关提供的能力。[服务接入契约](docs/specs/foundation/omni-deployment.md)

**平台与渲染。** 使用 B 站账号前，到「设置 → 账号与登录」扫码并核验，再按需设置运营权限。插件开关不会授予发布权限。导出成片需要单独准备 [Remotion 渲染器](remotion-studio/)，工作台预览使用前端自己的依赖。

**远程访问。** 默认仅监听本机回环地址。通过代理或远程登录需要管理令牌，默认保存在 `runtime/admin-token`。显式设置 `TUBER_ADMIN_TOKEN` 后，本机访问也需要令牌。部署 HTTPS、备份运行数据或升级工作站前，请阅读[部署指南](docs/guides/deployment.md)和 [Compose 配置](deploy/omni/README.md)。

## 开发与扩展

[React 工作台](frontend/)和聊天入口共用 [FastAPI 后端](src/tuber_studio/)的业务规则、授权与审计。Python Agent 分别跟踪每条消息和长期任务，SQLite 保存进度与回执。了解实现可从[分层架构](docs/specs/foundation/architecture.md)、[Agent 协议](docs/specs/foundation/agent-runtime.md#agent-protocol-v1)和[控制面](docs/specs/foundation/control-plane.md)读起。

可移除插件的专属代码和资源放在同一个 [`src/tuber_studio/plugins/<id>/`](src/tuber_studio/plugins/) 目录。以 [QQ](src/tuber_studio/plugins/qq/) 和 [Bilibili](src/tuber_studio/plugins/bilibili/) 为例，`manifest.json` 声明插件身份，`backend/` 提供实现。普通设置由工作台根据公开的 Schema 生成表单，只有扫码登录等特殊交互才需要 `frontend/`。增删插件后重新构建前端。[插件接入与测试](.agents/skills/tuber-plugin-development/SKILL.md)

完成快速开始后，可在仓库根目录运行以下检查。完整清单见[提交前检查](docs/guides/deployment.md#提交前检查)。

```sh
uv sync --locked --group dev --python 3.12
uv run --locked python tools/ci/export_openapi.py --check
uv run --locked python tools/ci/check_style.py
uv run --locked pytest -q
pnpm --dir frontend run typecheck
pnpm --dir frontend run test
```

## 项目进展与相关仓库

长话题跨设备恢复、真实平台投稿与私信发送、长时间直播仍需分项验证。[当前计划](docs/plans/current.md)列出未完成事项和验收条件，[工作站交接](docs/handoff.md)记录部署基线，[验收记录](evaluations/results/)保留各次实测结果。

- [omni-avatar-api](https://github.com/4everWZ/omni-avatar-api) 提供独立部署的推理与媒体服务。
- [AquaAvatar](https://github.com/4everWZ/AquaAvatar) 是独立的 Windows 桌宠应用。使用工坊内嵌桌宠无需安装它。

## 致谢与许可

Aqua 的六种默认 GIF 取自 [YunYueSama 的图集](https://github.com/YunYueSama/codex-deepseek-pet)，经裁帧、缩放和重新编码。来源与修改详见[形象说明](third_party/whale-avatar/UPSTREAM.md)和[素材清单](assets/whale/manifest.json)。

工坊自有代码和文档采用 [MIT 许可](LICENSE)。第三方材料各自沿用原许可，详见 [Codex 声明](third_party/openai-codex/NOTICE)、[Live2D 模型记录](assets/whale/community-live2d.json)和[录音来源](config/voices.json)。
