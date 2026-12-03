# 渐进知识库调研（2026-12-03）

## 需求定义

这里的“渐进知识库”指：知识库内容按学习阶段/难度分层，检索只使用学习者当前
阶段允许的材料；掌握后再解锁下一层。它不是单纯的“向量库更大”，也不是把
长文档摘要成树，而是把**学习进度**和**检索范围**连起来。

DeepTutor 现有能力里，最接近的是 **Mastery Path**：

- 学习目标拆成知识点（knowledge points）和主题（topics）；
- 每个知识点有学习阶段、掌握度证据和到期复习；
- 主题可以绑定知识库/文件范围，检索时按当前主题取材料；
- 但知识库文档本身没有“阶段/难度”元数据，检索也不会按学习者阶段自动过滤。

## 现有 GitHub 方案

### 1. OpenViking（volcengine）

- 定位：面向 AI Agent 的上下文数据库，用虚拟文件系统组织知识。
- 渐进点：L0 摘要 → L1 概览 → L2 全文，按需逐层加载，减少一次性上下文。
- 适配性：思路最接近“渐进加载”，但它是独立服务/独立存储层，需要替换
  DeepTutor 的 LlamaIndex 检索与上下文拼装；没有现成 DeepTutor 适配器。
- 结论：值得关注，不适合现在直接接入。

### 2. Deep-Memory

- 定位：自演化知识积累 + 混合检索（ChromaDB + BM25 + BGE rerank）。
- 渐进点：原始笔记 → 精炼知识的冷/热分层，长期积累。
- 适配性：解决的是“知识怎么长出来”，不是“按学习阶段限制检索范围”；
  技术栈与 DeepTutor 的 LlamaIndex 索引不同，接入等于再养一套 RAG。
- 结论：不匹配当前需求。

### 3. Karpathy Wiki / dsh-learn-wiki

- 定位：Markdown 知识 wiki 的 ingest → compile → query → lint 流程。
- 渐进点：L0–L3 分层上下文、按 token 预算加载、渐进披露。
- 适配性：文档型知识管理，和 DeepTutor 的笔记本/知识库/多用户工作区不是
  同一套数据模型；需要重写导入、权限和检索。
- 结论：可借鉴“分层摘要 + 按需展开”，不适合直接落地。

### 4. R3-RAG / NaviRAG / GraFine

- 定位：研究型 RAG，分阶段推理-检索、图导航、检索时细化。
- 渐进点：把“先查什么、再查什么”训练进模型。
- 适配性：需要 GPU 训练/强化学习或图索引，代码是研究原型；DeepTutor 当前
  是单机 8 GB、CPU embedding 的家用部署，无法承担。
- 结论：暂不考虑。

### 5. DeepTutor Mastery Path（上游已有）

- 已有知识点地图、主题材料、学习阶段、掌握度证据、主题级知识库范围。
- 缺的是“文档/块级阶段标签”和“按阶段自动收窄检索”。
- 这是最合适的落点：如果上游以后给 KB 文档加 stage/tag 元数据，渐进知识库
  可以复用现有 Mastery Path，而不必新造一套。

## 工作量评估

要在本 fork 里自己实现最小版本，至少需要：

1. 索引层：给文档/块增加 stage/tag 元数据，并让 BM25/向量检索支持过滤；
2. 检索层：按当前学习者阶段和主题组合过滤，处理“当前阶段没有材料”的回退；
3. 数据层：已有 12 个文件的索引需要迁移/重建，版本回滚要兼容；
4. 前端：给知识库文档加阶段标签、给学习页加解锁/查看下一阶段的入口；
5. 权限：多用户下阶段配置不能互相污染；
6. 测试：索引、检索、Mastery Path 绑定、主题材料生成的回归测试。

这会同时改索引、检索、前端和数据模型，属于中等偏大的改动；与上游
LlamaIndex/Mastery Path 的后续更新也容易冲突。按“大改动先看别人成功落地”
的原则，目前没有可直接复用的实现，暂缓自研。

## 建议

**暂缓写代码，先用零代码方式试点：**

- 按阶段拆成多个知识库，例如“新概念 1 基础”“新概念 1 进阶”；
- 在 Mastery Path 的主题里只绑定当前阶段的知识库；
- 学习者完成当前主题的无提示检查后，再手工把下一阶段知识库授权给账号；
- 观察一两个单元后，再决定是否值得做文档级 stage 元数据。

**重新评估的触发条件：**

- 上游 Mastery Path 增加文档/来源级 stage 或 scope 元数据；
- OpenViking 提供稳定的 Python API 和轻量部署方式；
- 现有 12 个文件的课程材料需要更细的难度分层，手工拆库维护不动了。

## 参考

- OpenViking（volcengine）: https://github.com/volcengine/OpenViking
- Deep-Memory: https://github.com/kevintsai1202/deep-memory
- Karpathy Wiki: https://github.com/SherwinQ/karpathy-wiki
- R3-RAG: https://github.com/Yuan-Li-FNLP/R3-RAG
- GraFine: https://github.com/asmath472/GraFine
- DeepTutor Mastery Path（本仓库）: `deeptutor/learning/`、`deeptutor/capabilities/mastery/`
