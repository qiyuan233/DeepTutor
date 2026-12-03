[中文](README.md) · [English](README.en.md)

# DeepTutor 本地部署分支

> 这是 `qiyuan233/DeepTutor` 的个人 fork，基于 [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) v1.7.4。
> 这个分支服务于本地 DeepTutor 部署，重点覆盖英语学习、备课和本地知识库检索等技术场景。
> **不是上游官方发布**；遇到问题请先区分是本分支改动还是上游行为。

<p align="center">
  <a href="https://github.com/HKUDS/DeepTutor">上游项目</a> ·
  <a href="home-server/README.md">部署与回滚说明</a> ·
  <a href="home-server/skills-selected.json">技能清单</a> ·
  <a href="home-server/WEEKLY-MAINTENANCE.md">周维护清单</a>
</p>

## 这个分支改了什么

| 时间 | 方向 | 改动 | 目的 |
| --- | --- | --- | --- |
| 2026-11-30 | 学习记忆 | mastery 记忆摘要改为**回答后异步**，使用任务模型 `qwen-flash` | 不再让摘要阻塞回答，避免 reasoning token 挤占摘要导致 `MemoryTruncated` |
| 2026-11-30 | 本地 embedding | 接入 Ollama **BGE-M3 F16（1024 维）**，旧 Q4 profile 已清理 | 去掉 DashScope 查询超时；模型常驻，查询约 0.1–0.2 秒 |
| 2026-11-30 | 检索可靠性 | embedding 失败时回退 **BM25-only** | 单次向量查询失败不再让整轮知识库检索报错 |
| 2026-11-30 | 反向代理 | Next.js `basePath` / WebSocket `/ws` / `/api` / `/files` 前缀处理 | 支持在 `/deeptutor` 子路径下正常工作和聊天 |
| 2026-11-30 | 检索性能 | 打开中的聊天页通过 WebSocket lease 固定知识库索引 | 页面打开时保持索引热加载，关闭后释放 |
| 2026-11-30 | 稳定性 | LLM/embedding 超时、流式响应和多用户访问的本地加固 | 适配单机 8 GB 环境 |
| 2026-11-30 | 技能 | 精选 EduHub 技能并授权给学习账号 | 英语作业批改、抽认卡、阅读、学习习惯、苏格拉底式引导、课程备课 |
| 2026-12-01 | 知识检索 | 增加只读 `knowledge_search` 工具 | 聊天中可直接检索本地知识库，且不写数据 |
| 2026-12-01 | 运维隐私 | 周报和运维报告移出公共 web root，改为私有文件 | 减少公开暴露，报告只从宿主/Cockpit 查看 |
| 2026-12-03 | 朗读 | 中英混合分段朗读：英文走本地 Piper alba，中文走 Edge 晓晓；前端按语言片段预取；停止时取消合成 | 英文本地低延迟，中文更自然，长回复不等待整段 |
| 2026-12-03 | 选区工具栏 | 顺序改为“问 Dito / 下拉 / 添加到对话框 / 朗读”；菜单左对齐 | 朗读按钮在最右，问 Dito 在最左，操作更顺手 |
| 2026-12-03 | 闪卡导出 | 新增墨墨记忆卡（Markji）文本导出，与 Anki 并列在笔记本导出菜单 | 导出后可直接在墨墨「批量制卡 → 从文本导入」，不必再转换格式 |
| 2026-12-03 | 技能 | 新增本地课程导师 `course-tutor` 并授权给学习账号 | 课程材料内先提示后答案、标注出处、最后做一次无提示检查 |
| 2026-12-03 | 实验 | 完成 Chopper 0.31B 压缩/重排实验 | 结论：暂不替换现有检索；详见实验报告 |
| 2026-12-03 | 研究 | 调研渐进知识库的现有 GitHub 实现 | 暂无低成本、可维护的落地方案，暂缓等上游 |
| 2026-12-03 | 文档 / 仓库 | 补充双语变更文档；整理 `main` / `homeServer` / `originalBackup` 分支 | 代码、官方快照和默认展示分支职责清晰 |

详细的前端/后端改动和文件列表见 [`home-server/README.md`](home-server/README.md)。

## 闪卡导出（墨墨记忆卡）

笔记本页面有闪卡时，右上角导出菜单会出现 **导出闪卡（墨墨记忆卡）**，与
Anki 导出并列，按钮风格一致。导出的 `.txt` 使用墨墨批量制卡格式：

- `###` 开头的行为章节名（按笔记页面分组）
- 单独一行的 `===` 分割卡片
- 单独一行的 `—` 分割正面和背面
- 分隔符前后保留空行，避免被 Markdown 当成标题下划线

导入时在墨墨网页版选择「新建牌组 → 批量制卡 → 从文本导入」，并确认三个
下拉框分别为 `###`、`===`、`—`。一次导入进入一个牌组；先导入 3 张测试卡
确认拆分正常，再导入正式文件。卡片正文里如果本来就有分隔符行，导出器会在
行首加一个零宽空格，保持可见文字不变，但不会误拆卡。

## 实验与研究

- [Chopper 实验报告](home-server/CHOPPER-EXPERIMENT-20261203.md)：0.31B 压缩/重排模型的质量、资源和时延对比，以及是否替换现有检索的结论。
- [渐进知识库调研](home-server/PROGRESSIVE-KB-RESEARCH-20261203.md)：现有 GitHub 方案、与 DeepTutor Mastery Path 的关系，以及暂缓实施的理由。

## 运行架构

- **DeepTutor**：Next.js 前端 + FastAPI 后端，Podman rootless 容器，数据挂载在 `/data/services/deeptutor/data`。
- **Caddy**：对外入口，DeepTutor 挂在 `/deeptutor/` 子路径。
- **Ollama**：本地 BGE-M3 embedding，host 网络，常驻模型；当前 F16 常驻；旧 Q4 已清理。
- **Piper TTS sidecar**：独立的 rootless 容器，英文 `en_GB-alba-medium` 本地合成，中文转发 Edge `zh-CN-XiaoxiaoNeural`，按语言片段拼接。
- **NLTK 数据**：持久卷 `/app/data/nltk_data`，供 BM25 重建使用。
- **数据库/索引**：SQLite 会话库、LlamaIndex FAISS 索引；旧索引版本保留，可回滚。

这个分支不包含 API key、模型目录、聊天记录、知识库数据或个人文档。

## 快速部署

家用部署的 quadlet、Caddyfile、metrics 和周维护说明都在 [`home-server/`](home-server/)：

```sh
# 后端语法检查
python -m compileall deeptutor

# 前端（需要 Node 环境）
cd web && npm run build
```

生产机的具体镜像名、卷路径、回滚命令见 [`home-server/README.md`](home-server/README.md)。
部署前请先阅读该文件，并确认 `/data` 备份可用。

## 版本发布

推送形如 `v1.7.4-home.20261203` 的 tag 会自动创建 GitHub Release：

```sh
cd /data/build/dt-fork-custom
git tag -a v1.7.4-home.20261203 -m "Markji export + course tutor"
git push ssh-fork v1.7.4-home.20261203
```

工作流：`.github/workflows/home-release.yml`。它会优先使用
`home-server/releases/<tag>.md`；没有这个文件时，使用 **tag message** 里的
增量说明，并附上相对上一个 `v*-home*` tag 的提交记录。后续发版可以这样写：

```sh
git tag -a v1.7.4-home.20261210 -m "本版改动：
- ...
- ..."
git push ssh-fork v1.7.4-home.20261210
```

修改 `home-server/releases/<tag>.md` 并 push 会通过
`.github/workflows/sync-release-notes.yml` 同步更新已有 Release 的说明。

上游的 Docker / PyPI / desktop 发布 workflow 会跳过带 `-home` 的 tag，不会误发上游制品。
这是 fork 自己的版本序列，和上游 `HKUDS/DeepTutor` 的 Releases 分开。

## 备份与回滚

- 镜像：`localhost/deeptutor:1.7.4-adaptive`
- 数据备份：`/data/backups/deeptutor-20261130-local/`
- 自定义分支：`homeServer`
- 官方仓库快照：`originalBackup`（2026-12-03 为上游 `main` `122cd9846e`）
- `main`：已用 `homeServer` 内容替换，作为默认展示分支
- 回滚前先停服务、确认镜像 tag 和数据 tar；不要直接覆盖正在使用的数据卷。

## 已选技能

已安装到管理员技能库并授权给学习账号：

1. `english-homework-grader` — 3–6 年级英语作业/听写批改
2. `flashcard-deck` — 单词/语法抽认卡与间隔重复
3. `unblock-reading` — 中文默认的阅读卡点辅导
4. `study-habit-coach` — 学习习惯与轻量周计划
5. `socratic-tutor` — 引导式提问
6. `lesson-plan-studio` — 课程备课
7. `language-tutor-en` — 成人英语/Chinglish 纠正
8. `course-tutor` — 本地课程导师（不是 EduHub 技能）：课程范围内先提示后答案、标注出处、Learn/Answer 双模式、最后做一次无提示检查

选择理由、跳过项和版本记录见 [`home-server/skills-selected.json`](home-server/skills-selected.json)。
`course-tutor` 的源文件在 [`home-server/skills/course-tutor/SKILL.md`](home-server/skills/course-tutor/SKILL.md)，属于纯文本技能，不执行脚本、不访问网络。

## 和上游同步

- 上游使用 Apache-2.0 许可；本分支保留上游版权和许可。
- 每周先比较上游 release/main，再决定是否合并；维护者 CI/labeler 提交不自动合并。
- 自定义文件（记忆、RAG、TTS、前端 basePath、多用户访问）与上游冲突时手工解决，并在合并后跑后端编译、前端构建、知识库查询和 WebSocket 检查。
- 维护流程见 [`home-server/WEEKLY-MAINTENANCE.md`](home-server/WEEKLY-MAINTENANCE.md)。

## 目录

```text
deeptutor/        FastAPI 后端与自定义逻辑
web/              Next.js 前端
home-server/      本地部署、回滚、技能和周维护说明
assets/           上游资源与多语言 README
```

## 上游文档

完整功能、安装方式和多语言文档请看上游：

- https://github.com/HKUDS/DeepTutor
- https://deeptutor.info
- 上游简体中文说明：`assets/README/README_CN.md`

## License

Apache License 2.0。上游代码版权归 HKUDS/DeepTutor 及其贡献者；本分支的修改同样按 Apache-2.0 发布。
