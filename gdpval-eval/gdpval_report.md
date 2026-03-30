# GDPval 评估工作详细总结

## 一、GDPval 基准介绍

GDPval 是 OpenAI 于 2025 年发布的真实职业任务基准，全称 "GDP-Valuable Tasks"，论文标题为 *Measuring the Economically Valuable Work Done by AI Agents*（arXiv:2510.04374）。

**核心目标**：衡量 AI 模型完成"有经济价值的专业工作"的能力——不是回答选择题，而是像人类专家一样完成真实职业任务并输出交付物（Excel 报表、Word 文档、PPT、PDF 等）。

### 数据集构成

- **220 个任务**，涵盖 9 个行业、44 个职业
- 每个任务配有：任务描述、参考文件（平均 1.2 个，最多 17 个）、评分标准（平均 48 条 rubric，范围 14-137 条）
- 185 个任务有人类专家完成的参考答案

| 行业 | 任务数 |
|---|:---:|
| Government | 25 |
| Manufacturing | 25 |
| Finance & Insurance | 25 |
| Information | 25 |
| Professional, Scientific, and Technical Services | 25 |
| Real Estate and Rental and Leasing | 25 |
| Wholesale Trade | 25 |
| Health Care and Social Assistance | 25 |
| Retail Trade | 20 |

### 文件类型分布

**参考文件**：Excel(86)、PDF(74)、Word(67)、图片(12)、音频(10)、视频(2)、CAD(2)

**交付物**：PDF(85)、Excel(65)、Word(64)、PPT(17)、其他(16)

### 主要考察点

- 阅读理解复杂专业文档的能力
- 数据分析与计算能力（Excel 公式、统计分析等）
- 文档生成与格式化能力（按要求输出专业文档）
- 多步骤任务规划与执行能力
- 指令遵循的精确度（需要满足几十条细粒度标准）
- 联网搜索与信息整合能力

---

## 二、官方评估方式

### OpenAI 论文方式

- **执行环境**：Docker 容器，预装 LibreOffice、70+ Python 库
- **Agent 框架**：模型在沙箱中自主操作，最多 100 轮交互
- **评分方式**：成对盲评（Pairwise），GPT-5-high 作为裁判
- **评分流程**：裁判在 Docker 容器内用 LibreOffice 把文件转成 PNG 图片进行视觉比较
- **评分指标**：Win Rate = (模型赢 + 0.5×平局) / 总数

### Artificial Analysis 网站方式

- **执行环境**：E2B 云沙箱（等效 Docker），类似工具集
- **Agent 框架**：自研 Stirrup 框架（已开源）
- **评分方式**：同样是 Pairwise，裁判为 Gemini 3 Pro Preview
- **文件处理**：文档同时解析为文本和图像，传给多模态裁判

### Agent 工具集

GDPval 数据集本身不规定工具集，由各评估方自行配置。Artificial Analysis（Stirrup 框架）提供 5 个工具：

| 工具 | 功能 |
|---|---|
| **Run Shell** | 在沙箱中执行 bash 命令（代码执行、文件操作） |
| **Web Search** | Brave Search API 搜索网络，返回前 5 个结果 |
| **Web Fetch** | 抓取网页内容转 markdown |
| **View Image** | 查看沙箱中的图片文件（仅视觉模型可用） |
| **Finish** | 标记任务完成，指定提交文件 |

模型通过这些工具自主完成任务：读参考文件、写代码处理数据、生成文档、搜索网络获取信息等。

---

## 三、我们的评估方式

### 执行环境

**Docker 沙箱**（gdpval-sandbox），基于 `python:3.12-slim`，预装：

- **系统工具**：LibreOffice（文档转换）、Tesseract OCR、FFmpeg（音视频）、Poppler（PDF）、Ghostscript
- **Python 库**：pandas/numpy/scipy（数据分析）、openpyxl/python-docx/python-pptx（Office 文件）、PyPDF2/pymupdf/reportlab（PDF）、matplotlib/seaborn/plotly（可视化）、pillow/opencv（图像）、pydub/moviepy（音视频）等 40+ 库

### Agent 配置

- **框架**：Stirrup（与 Artificial Analysis 相同）
- **模型**：80A3_0317_upsampling
- **参数**：max_turns=100、max_output_tokens=65536、context_summarization_cutoff=0.7
- **工具**：与 Artificial Analysis 一致（Run Shell / Web Search / Web Fetch / View Image / Finish），差异在于他们用 E2B 云沙箱，我们用本地 Docker

### 评分方式（两种并行）

**方案 A：Pairwise 配对比较**（对标论文 Win Rate）

- 裁判：Gemini 3 Pro Preview via ichat
- 文件处理：通过 Docker + LibreOffice 将 Excel/PDF/DOCX/PPTX 转为 PNG 图片传给多模态裁判（对齐官方做法，规避文本截断问题）
- 随机化 A/B 顺序消除位置偏差

**方案 B：Rubric 逐条评分**（绝对分数，可解释性强）

- 每条 rubric 独立调用裁判评分（YES/NO/PARTIAL）
- 同样使用图片模式
- 分别对模型输出和人类输出打分，计算绝对得分率
- 可解释性强：能看到每条标准的具体得分

---

## 四、任务执行结果

### 整体完成情况

| 指标 | 数量 |
|---|:---:|
| 总任务 | 220 |
| 成功 | **174 (79.1%)** |
| 失败 | **46 (20.9%)** |

### 失败原因分析

| 原因 | 数量 | 占比 | 说明 |
|---|:---:|:---:|---|
| 达到 100 轮上限 | 27 | 59% | 任务太复杂或模型陷入循环 |
| Brave Search API 欠费 (402) | 18 | 39% | 基础设施问题，非模型能力 |
| Docker 路径错误 | 1 | 2% | 沙箱文件系统限制 |

### 按行业成功率

| 行业 | 成功率 |
|---|:---:|
| Government | 25/25 (100%) |
| Retail Trade | 17/20 (85%) |
| Manufacturing | 20/25 (80%) |
| Health Care and Social Assistance | 20/25 (80%) |
| Real Estate and Rental and Leasing | 20/25 (80%) |
| Wholesale Trade | 20/25 (80%) |
| Professional, Scientific, and Technical Services | 19/25 (76%) |
| Finance & Insurance | 17/25 (68%) |
| Information | 16/25 (64%) |

---

## 五、评分结果

### 采样策略

从 174 个成功任务中按行业比例采样 20 个（19 有效，1 个无人类答案），覆盖全部 9 个行业，同时做 Pairwise 和 Rubric 两种评分。

### Pairwise 配对比较结果

| 结果 | 数量 |
|---|:---:|
| MODEL_WIN | 10 |
| HUMAN_WIN | 9 |
| **Win Rate** | **52.6%** |

论文公开数据（参考，裁判不同不可直接对标）：

| 模型 | Win Rate |
|---|:---:|
| Claude Opus 4.1 | 47.6% |
| GPT-5 | 39.0% |
| o3 | 35.2% |
| o4-mini | 29.1% |
| GPT-4o | 12.5% |

### Rubric 逐条评分结果

| 任务（职业） | 模型得分 | 人类得分 | Rubric 判断 | Pairwise 判断 | 一致 |
|---|:---:|:---:|---|---|:---:|
| Accountants and Auditors | 48% | 32% | MODEL_WIN | MODEL_WIN | ✅ |
| Accountants and Auditors | 78% | 91% | HUMAN_WIN | HUMAN_WIN | ✅ |
| Computer and Info Systems Managers | 75% | 37% | MODEL_WIN | MODEL_WIN | ✅ |
| Child/Family/School Social Workers | 80% | 97% | HUMAN_WIN | HUMAN_WIN | ✅ |
| First-Line Supervisors of Police | 65% | 79% | HUMAN_WIN | HUMAN_WIN | ✅ |
| Administrative Services Managers | 73% | 92% | HUMAN_WIN | MODEL_WIN | ❌ |
| First-Line Supervisors of Police | 94% | 62% | MODEL_WIN | MODEL_WIN | ✅ |
| Audio and Video Technicians | 52% | 74% | HUMAN_WIN | MODEL_WIN | ❌ |
| Buyers and Purchasing Agents | 77% | 80% | HUMAN_WIN | MODEL_WIN | ❌ |
| Industrial Engineers | 72% | 75% | HUMAN_WIN | HUMAN_WIN | ✅ |
| First-Line Supervisors of Production | 67% | 78% | HUMAN_WIN | HUMAN_WIN | ✅ |
| Buyers and Purchasing Agents | 81% | 83% | HUMAN_WIN | MODEL_WIN | ❌ |
| Counter and Rental Clerks | 84% | 59% | MODEL_WIN | MODEL_WIN | ✅ |
| Concierges | 88% | 79% | MODEL_WIN | HUMAN_WIN | ❌ |
| Customer Service Representatives | 61% | 76% | HUMAN_WIN | HUMAN_WIN | ✅ |
| Financial and Investment Analysts | 60% | 84% | HUMAN_WIN | HUMAN_WIN | ✅ |
| First-Line Supervisors Non-Retail Sales | 41% | 60% | HUMAN_WIN | MODEL_WIN | ❌ |
| First-Line Supervisors Office/Admin | 77% | 97% | HUMAN_WIN | HUMAN_WIN | ✅ |
| General and Operations Managers | 68% | 71% | HUMAN_WIN | MODEL_WIN | ❌ |

### 两种评分方式对比

| 指标 | Pairwise | Rubric |
|---|:---:|:---:|
| MODEL_WIN | 10 | 5 |
| HUMAN_WIN | 9 | 14 |
| Win Rate | **52.6%** | **26.3%** |
| 模型平均得分率 | — | **70.6%** |
| 人类平均得分率 | — | **73.9%** |
| 两种方式一致率 | — | **12/19 (63%)** |

---

## 六、关键发现

1. **Pairwise 系统性高估模型表现**：7 个不一致的任务中，6 个是 Pairwise 判 MODEL_WIN 但 Rubric 判 HUMAN_WIN。Pairwise 容易被模型输出的"表面质量"（更详细、更长）迷惑，忽略细节准确性。

2. **Rubric 逐条评分更客观可靠**：模型 Win Rate 从 Pairwise 的 52.6% 降至 Rubric 的 26.3%，更接近论文中同级别模型的水平。

3. **模型与人类差距不大但一致落后**：模型平均 70.6% vs 人类 73.9%，差距 3.3 个百分点。人类在指令遵循精确度和格式规范上更稳定。

4. **图片模式评分是必要的**：纯文本方式会截断大文件（如 1500 行 Excel），导致裁判看不到关键工作成果而误判。通过 Docker + LibreOffice 转 PNG 传多模态裁判解决了此问题。

5. **失败任务中 39% 是基础设施问题**：18 个任务因 Brave Search API 欠费失败，非模型能力问题。充值后重跑预计可将成功率从 79.1% 提升至约 86%。

---

## 七、后续计划

1. 充值 Brave Search API，重跑 18 个因搜索欠费失败的任务
2. 对全部有人类答案的成功任务做 Pairwise + Rubric 评分，得到更可靠的全量数据
3. 分行业、分职业深入分析模型强弱项，指导模型改进
4. 对失败的 27 个 max_turns_reached 任务做案例分析，定位模型瓶颈
