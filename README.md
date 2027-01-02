<div align="center">

# Aqua Studio

**A self-hosted AI workbench for VTubers and channel owners.**

English · [简体中文](README.zh-CN.md)

<img src="assets/whale/idle.gif" alt="Aqua, the default animated chat companion" width="144">

[Quick start](#quick-start) · [Deployment](docs/guides/deployment.md) · [Development](#develop-and-extend) · [Documentation](docs/README.md)

</div>

> “Watch the second part of this video. Pick two moments I could open tonight’s stream with. Give me the timestamps and keep the notes private.”

Send Aqua a video link and keep planning the show while she watches. When the notes arrive, check the timestamps and reply to the original message with “What happened just before the second clip?” Choose **View topic** (查看话题) to read that exchange on its own.

Aqua (大肥鱼) is the default AI companion. You can bring your own [character card, artwork and voice](docs/guides/characters.md). Studio keeps your character, memory, tasks, drafts and publishing records on your machine. It calls a separate gateway for model inference.

## From an idea to a live show

| When you want to… | What you can do |
| --- | --- |
| Research a story | Review available subtitles and video frames, trace a suggestion back to its timestamp, and check on [background research](docs/guides/operations.md) in the Activity panel. |
| Cut a video | Edit shots in a [Remotion project](docs/specs/operations/video-production.md). Preview a landscape or portrait cut, then revise the title and description without rendering the video again. |
| Prepare a stream | Add the [stage](docs/specs/live/live-and-media.md) to OBS as a browser source with captions, audio and an optional animated pet. Going live requires a separate platform connection. |
| Follow up with viewers | Review Bilibili comment threads, private messages and draft posts. Check the [publishing record](docs/guides/operations.md) to see what the platform confirmed. |

Automatic sending is off by default. Review drafts manually or authorize automatic sending per channel. If the platform gives no clear answer, Studio checks the original submission before retrying.

## Quick start

Use [uv](https://docs.astral.sh/uv/), Python 3.12, Node.js 24 and pnpm 10.28.1. From a fresh checkout, run these commands at the repository root.

```sh
uv sync --locked --python 3.12
pnpm --dir frontend install --frozen-lockfile --ignore-scripts
pnpm --dir frontend run build
uv run --locked python -m tuber_studio --port 8020
```

1. Open the [local workbench](http://127.0.0.1:8020/). Under **Settings → Plugins** (设置 → 插件管理), search for `bilibili`, then clear the search to restore the full list. No model or platform account is required.
2. If the page fails to load, check [`/healthz`](http://127.0.0.1:8020/healthz). A response of `{"status":"ok"}` confirms that the server can query SQLite. Check that the frontend build succeeded, too.

## Connect Aqua

For chat and generation, connect to an [Omni gateway](docs/specs/foundation/omni-deployment.md). Available voice, vision and image features depend on the services it provides.

1. Go to **Settings → Basic settings → Inference and tasks** (设置 → 基础设置 → 推理与任务). Expand **共用连接与凭据**, enter the gateway’s `/v1` URL and application credential, and select the model aliases your service provides.
2. After editing, click **保存推理设置** to save your changes. Click **检查已保存的连接** to test the connection, then try a private chat. Ask Aqua to draft two opening lines for your next stream.
3. To use Bilibili, open **Settings → Accounts and sign-in** (设置 → 账号与登录) and scan the QR code to verify your account. Publishing permissions are separate from the plugin switch.

**Video export** requires a separate [Remotion renderer](remotion-studio/). The workbench includes its own preview player.

Direct loopback access works without a token by default. Remote or proxied access requires the admin token from `runtime/admin-token`. Setting `TUBER_ADMIN_TOKEN` explicitly also requires it locally. See the [deployment guide](docs/guides/deployment.md) and [workstation Compose setup](deploy/omni/README.md) for HTTPS, persistent storage and backups.

## Develop and extend

The [FastAPI backend](src/tuber_studio/) serves the built [React workbench](frontend/) and stores business data in SQLite. Chat, the UI and scheduled work use the same [domain controls](docs/specs/foundation/control-plane.md). Start with the [architecture](docs/specs/foundation/architecture.md) and [Agent Protocol v1](docs/specs/foundation/agent-runtime.md#agent-protocol-v1).

A removable plugin lives in one directory under [`src/tuber_studio/plugins/`](src/tuber_studio/plugins/). It includes `manifest.json` and `backend/`. Studio renders ordinary settings from the plugin’s schema. Add `frontend/` only for custom interactions such as QR sign-in. Compare [QQ](src/tuber_studio/plugins/qq/) with [Bilibili](src/tuber_studio/plugins/bilibili/), then follow the [plugin development guide](.agents/skills/tuber-plugin-development/SKILL.md). Rebuild the workbench after adding or removing a plugin.

After the quick start, run these checks from the repository root. See the [full checklist](docs/guides/deployment.md#提交前检查) for CI.

```sh
uv sync --locked --group dev --python 3.12
uv run --locked python tools/ci/export_openapi.py --check
uv run --locked python tools/ci/check_style.py
uv run --locked pytest -q
pnpm --dir frontend run typecheck
pnpm --dir frontend run test
```

## Project status and related projects

See the [current plan](docs/plans/current.md) for open work, including cross-device chat recovery, live publishing and messaging checks, and long broadcasts. The [workstation handoff](docs/handoff.md) tracks the deployed build. Browse [test reports](evaluations/results/) for measurements. Most project documentation is in Chinese.

- [omni-avatar-api](https://github.com/4everWZ/omni-avatar-api) runs the inference and media gateway.
- [AquaAvatar](https://github.com/4everWZ/AquaAvatar) is a standalone Windows companion. Studio’s embedded pet works without it.

## Credits and license

Aqua Studio’s original code and documentation are licensed under the [MIT License](LICENSE). See the [Codex notices](third_party/openai-codex/NOTICE) for bundled third-party materials.

We cropped, resized and animated frames from [YunYueSama’s atlas](https://github.com/YunYueSama/codex-deepseek-pet) for the six default GIFs. See the [artwork credits](third_party/whale-avatar/UPSTREAM.md) and [asset manifest](assets/whale/manifest.json). The [optional Live2D model](assets/whale/community-live2d.json) and [voice recordings](config/voices.json) have separate terms.
