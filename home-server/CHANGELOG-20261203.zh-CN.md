# 2026-12-03 — 中英混合朗读与选区工具栏

本文记录 `home-server/2026-11-30` 分支新增的改动，面向技术读者；不包含密钥、
个人数据或部署凭据。

## 概要

- 朗读现在会把回复拆成较短的语言片段，并保持原文顺序播放。
- 英文由本地 Piper `en_GB-alba-medium` 合成。
- 中文由微软 Edge `zh-CN-XiaoxiaoNeural` 合成，并由本地 TTS sidecar
  解码、拼接。
- 选区工具栏的新顺序为：**问 Dito**、语言/伙伴下拉、**添加到对话框**、
  **朗读选区**。
- 已移除“只读英文”的过滤。中英混合内容会保留，由 sidecar 按语言片段
  路由，前端负责预取下一段。

## 前端改动

### `web/components/voice/SpeechButton.tsx`

- 先按句子、再按语言片段切分：
  - 英文片段每次最多 120 个字符；
  - 中文片段每次最多 60 个字符；
  - 总朗读文本上限为 4,000 个字符，与原朗读限制一致。
- 每个 TTS 请求只包含一种语言，因此英文片段不必等待同一段里的中文请求。
- 当前片段播放时预取下一片段。
- 使用一个已解锁的 audio 元素和 Blob URL；保留播放速度、自动播放、
  停止清理和选区朗读行为。
- 停止时中止正在进行的请求、释放 object URL、清空媒体源，让后端可以取消
  合成。

### `web/features/chat/components/SelectionActions.tsx`

- 选区操作从左到右调整为：
  1. 问 Dito
  2. 问其他人（下拉箭头）
  3. 添加到对话框
  4. 朗读选区
- 下拉菜单改为与工具栏左边缘对齐。
- 保留原有的“按下工具栏不丢失选区”行为。

## TTS sidecar

新增一个小型伴随服务 `piper-tts`，向 DeepTutor 暴露 OpenAI 兼容的
`POST /v1/audio/speech`。它不是 DeepTutor 后端的替代品，而是一个
HTTP TTS 网关：

- 启动时加载 Piper `en_GB-alba-medium` 并常驻内存。
- 按语言片段切分输入。
- 英文片段：本地 Piper 合成。
- 中文片段：Edge `zh-CN-XiaoxiaoNeural`，用 ffmpeg 解码为 PCM。
- 按原顺序拼接，片段间加短停顿，最终输出 MP3。
- 返回 `audio/mpeg`，兼容 DeepTutor 现有的 stream token 接口。

sidecar 配置为 2 GiB 内存、2 CPU。早期 512 MiB 的限额对部分混合语言请求
过小，曾导致容器被 OOM 杀死；现在的 2 GiB 是有意设置的。英文-only 请求
只走本地 Piper 路径。

部署示例放在 `home-server/deploy/piper-tts/`。该目录不包含模型、API key
或用户数据；使用前请替换占位 API key 和模型路径。

## 行为与限制

- 大多数英文回复从本地开始朗读约需 0.3～0.5 秒。
- 中文片段依赖 Edge，短段完整生成通常约 1.6 秒。
- 一次混合测试段落的服务端端到端耗时约 3.1～3.6 秒；这是部署实测，不是
  固定保证。
- 如果第一段是英文，首声是本地速度；如果第一段是中文，首声必须等待 Edge。
- 预取可以避免后面的中英文片段被整段串行等待，但中文仍依赖网络和 Edge
  可用性。
- 音色会在语言边界切换；混合句可能出现句中音色变化。这是“英文保持本地、
  中文保持自然”的折中。
- Edge TTS profile 仍保留在模型目录中，可手动回滚。Edge 不可达时没有自动
  的 provider fallback。

## 已做验证

- 使用 `/deeptutor` basePath 执行 `npm run build` 成功。
- Piper sidecar 健康检查返回 `ok`。
- sidecar 直接测试：
  - 纯英文：`audio/mpeg`，本地路径；
  - 纯中文：`audio/mpeg`，Edge 路径；
  - 混合：`audio/mpeg`，按顺序拼接。
- DeepTutor `/api/voice/tts` 与 `/api/voice/tts/stream` 对英文、中文、混合
  文本均返回 200。
- 浏览器对一个 1,581 字符混合回复的朗读发出多次 200 请求，没有 502。
- 测试请求期间 TTS sidecar 保持健康，没有触发 2 GiB 限额。

## 回滚

- 前端：使用部署记录中的上一个 DeepTutor 镜像 tag。
- TTS provider：在模型目录中重新启用 `Microsoft Edge (free)` profile；
  仅在 sidecar 配置改变时重启 sidecar。
- sidecar：旧镜像和 quadlet 保存在部署备份目录；模型文件不在本仓库。
