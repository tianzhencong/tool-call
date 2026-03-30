# GDPval-AA 评估项目文档

## 一、项目概述

### 目标
复现 Artificial Analysis 的 GDPval-AA 评估，测试 AI 模型在真实工作场景中的表现。

### 参考资源
- **Artificial Analysis 榜单**: https://artificialanalysis.ai/evaluations/gdpval-aa
- **评估方法论**: https://artificialanalysis.ai/methodology/intelligence-benchmarking
- **Stirrup 框架（官方开源）**: https://github.com/ArtificialAnalysis/Stirrup
- **GDPval 数据集**: https://huggingface.co/datasets/openai/gdpval
- **GDPval 论文**: https://arxiv.org/abs/2510.04374

### 项目位置
```
/data/home/zhencontian/gdpval-eval/
├── Dockerfile              # Docker 沙箱镜像（LibreOffice + Tesseract + FFmpeg + 30+ Python库）
├── .env                    # API 配置
├── requirements.txt        # Python 依赖
├── download_dataset.py     # 下载 GDPval 数据集脚本
├── run_eval.py             # 评估主脚本
├── .venv/                  # Python 3.12 虚拟环境（用 uv 创建）
├── tasks/                  # 220 个任务数据 + 参考文件（已下载完成）
│   ├── task_index.json     # 任务索引
│   └── {task_id}/          # 每个任务的目录
│       ├── meta.json       # 元数据（prompt, rubric_json, rubric_pretty 等）
│       ├── reference_files/ # 参考输入文件
│       └── deliverable_files/ # 人类专家标准答案
└── output/                 # 评估结果（按模型分目录）
    └── 80A3_0317_upsampling/
        ├── results.json    # 该模型的评估结果
        └── {task_id}/      # 各任务的输出文件
```

---

## 二、环境搭建（已完成）

### Python 环境
- **Python 3.12**（Stirrup 要求 ≥3.12，系统是 3.11，用 uv 创建了虚拟环境）
- 激活方式: `source .venv/bin/activate`
- 已安装: `stirrup[docker]`, `datasets`, `httpx`, `tqdm`, `python-dotenv`

### Docker 镜像
- 镜像名: `gdpval-sandbox`（也有 tag `stirrup-exec-env-710c12fc`）
- 基于 `python:3.12-slim`
- 预装: LibreOffice, Tesseract OCR, FFmpeg, poppler-utils, ghostscript
- 预装 Python 库: pandas, numpy, openpyxl, python-docx, python-pptx, matplotlib, seaborn, plotly, PyPDF2, pymupdf, opencv-python-headless, scipy, scikit-learn 等 30+
- 构建命令: `docker build -t gdpval-sandbox .`

### 数据集
- 220 个任务全部下载完成，509 个参考文件，0 失败
- 包含人类专家标准答案（deliverable_files）

---

## 三、已配置的模型

### 模型 1: 80A3_0317_upsampling（当前正在跑）
```
BASE_URL=http://21.0.218.119:8080/v1
API_KEY=none
MODEL_NAME=80A3_0317_upsampling
```
- 非 thinking 模型
- 无多模态能力（不能看图片、听音频）
- MAX_OUTPUT_TOKENS=65536

### 模型 2: chengcshi_minimax_m2d5（MiniMax M2.5）
```
BASE_URL=http://astra.woa.com/astra-llm/v1
API_KEY=ac:cbc57b339740ad5f0114453a5f83f2a0
MODEL_NAME=chengcshi_minimax_m2d5
```
- Thinking 模型（支持交错思考 `<think>` 标签）
- 官方最大输出 131,072 tokens
- 只跑了 1 个任务验证环境

### Brave Search API
```
BRAVE_API_KEY=BSAHfCf6TjpgClJlqEezckjjji0ayBV
```
- 已充值（之前免费额度用完导致 35 个任务失败，已重跑）

---

## 四、评估参数配置（对齐官方）

来源: GDPval-AA 专属章节 @ https://artificialanalysis.ai/methodology/intelligence-benchmarking

### GDPval-AA 专属参数
| 参数 | 值 | 说明 |
|------|---|------|
| max_turns | 100 | Agent 最大对话轮次 |
| turns_warning | 80 | 第 80 轮起提醒剩余轮次 |
| context_summarization_cutoff | 0.7 | 上下文窗口用到 70% 时自动总结 |

### General Testing Parameters（通用参数）
| 参数 | 非推理模型 | Thinking 推理模型 |
|------|:---:|:---:|
| temperature | 0 | 0.6（或厂商建议值） |
| max_output_tokens | 16,384 | 厂商公开的最大值 |
| max_retries | 30 | API 失败最大重试 |
| shell_timeout | 300s | 单条命令超时 |

### 当前 .env 配置（80A3 模型）
```
BASE_URL=http://21.0.218.119:8080/v1
API_KEY=none
MODEL_NAME=80A3_0317_upsampling
BRAVE_API_KEY=BSAHfCf6TjpgClJlqEezckjjji0ayBV
MAX_TURNS=100
# TEMPERATURE=0  # 不设置，使用模型默认值
MAX_OUTPUT_TOKENS=65536
CONTEXT_SUMMARIZATION_CUTOFF=0.7
TURNS_REMAINING_WARNING=80
SHELL_TIMEOUT=300
MAX_RETRIES=30
```

---

## 五、当前评估进度

### 80A3_0317_upsampling
- **状态**: 正在后台运行（重启前需确认进程是否存活）
- **截至上次检查**: 79/220 完成（成功 66，失败 13）
- **失败原因**: 12 个达到 100 轮上限 + 1 个文件路径错误
- **之前的 Brave 402 问题**: 已解决（充值后无新 402 错误）
- **平均耗时**: ~712s/任务

### 恢复运行命令
```bash
cd ~/gdpval-eval
source .venv/bin/activate

# 检查是否还有进程在跑
ps aux | grep "run_eval" | grep -v grep

# 如果没有进程，继续跑（自动跳过已成功的任务）
python run_eval.py --all

# 查看进度
python run_eval.py --summary
```

### 结果文件
- 结果 JSON: `/data/home/zhencontian/gdpval-eval/output/80A3_0317_upsampling/results.json`
- 输出文件: `/data/home/zhencontian/gdpval-eval/output/80A3_0317_upsampling/{task_id}/`

---

## 六、评估脚本使用方法

```bash
cd ~/gdpval-eval
source .venv/bin/activate

# 跑单个任务
python run_eval.py --task-index 0

# 跑一段任务
python run_eval.py --task-range 0-9

# 跑全部（自动跳过已成功的）
python run_eval.py --all

# 强制全部重跑
python run_eval.py --all --no-resume

# 查看所有模型汇总
python run_eval.py --summary

# 查看指定模型汇总
python run_eval.py --model-summary 80A3_0317_upsampling
```

### 切换模型
修改 `.env` 中的 `BASE_URL`、`API_KEY`、`MODEL_NAME`，重新运行即可。每个模型的结果互不干扰，存储在 `output/{model_name}/` 下。

---

## 七、GDPval-AA 官方评估方法论

### 数据集
- 220 个任务，44 个职业，9 个行业
- 每个任务有 prompt + reference_files + deliverable_files（人类专家标准答案）+ rubric_json（评分标准）
- 数据预处理: 官方对 .pptx/.docx 做了 Microsoft Office 往返转换以提高兼容性

### 评估两阶段

#### 阶段一: 任务提交（Task Submission）
- 使用 Stirrup 框架，模型在沙箱中以 Agent 方式执行任务
- 5 个工具: Web Fetch, Web Search, View Image（仅视觉模型）, Run Shell, Finish
- 限制: 100 轮，70% 上下文触发总结，第 80 轮起警告

#### 阶段二: 配对评分（Pairwise Grading）
- 裁判模型: **Gemini 3 Pro Preview**
- 方式: 取两个模型对同一任务的输出，随机匿名化为"提交A"和"提交B"，裁判盲评谁更好
- 裁判需要多模态能力（文档渲染为图片检查排版、处理音视频）
- 文件处理: PDF/DOCX/PPTX/XLSX → 解析为文本+图片，ZIP → 解压逐文件解析，视频/音频 → Gemini 原生多模态

### 采样策略
1. **平衡采样**: 每个模型对至少比较一次，确保任务覆盖多样化
2. **主动采样**: 转向 ELO-informed，优先比较分数接近的模型对

### ELO 计算
- Bradley-Terry 模型 + 最大似然估计
- 锚定: GPT-5.1 (Non-Reasoning) = 1000
- 95% 置信区间: 1000 次 Bootstrap 重采样
- 排除平局，只用胜/负

### Intelligence Index 归一化
```
归一化分数 = clamp((ELO - 500) / 2000)
```

---

## 八、评估方案讨论（待实施）

### 核心问题: 跑完后怎么评估质量？

#### 方案 A: 配对盲评出 ELO（官方方法）
- **前提**: 需要至少 2 个模型都跑完 220 个任务 + 1 个裁判模型
- **ELO 是封闭系统**: 官方没有公开原始输出，无法直接接入他们的 ELO 体系
- **结论**: 只能建自己的"小锦标赛"，在自己跑的模型之间排名

#### 方案 B: Rubric 绝对评分
- 数据集自带 `rubric_json`（人类专家写的逐条评分标准）
- 每个任务有 14-137 条评分标准，总分 -330 到 234 不等（有扣分项）
- 用裁判模型逐条判断模型输出是否满足标准，算出绝对得分率
- **优势**: 只需要 1 个模型的输出 + 1 个裁判模型
- **可以对标**: OpenAI 论文公布了各模型 vs 人类专家的 Win Rate:

| 模型 | vs 人类专家 Win Rate |
|------|:---:|
| Claude Opus 4.1 | 47.6% |
| GPT-5 | 39.0% |
| o3 | 35.2% |
| o4-mini | 29.1% |
| GPT-4o | 12.5% |

#### 方案 C: OpenAI 官方自动评分 API
- URL: `evals.openai.com`
- 用 GPT-5-high 做模型输出 vs 人类专家输出的配对比较
- 输出 {0, 0.5, 1}（偏好人类/平局/偏好模型）
- 一致性 66%（人类内部 71%），12/220 任务无法评分
- 状态: 实验性，"不考虑它是专家评分的完整替代品"

### 裁判模型要求
- ✅ 强大的文本理解（读 rubric、评判内容质量）
- ✅ 多模态能力（审查文档排版、图片、音视频）
- ✅ 长上下文（同时塞进任务描述 + 参考文件 + 模型输出 + rubric）
- 官方用: Gemini 3 Pro（Artificial Analysis）/ GPT-5-high（OpenAI 论文）

### 裁判模型 API（待确定）
用户尚未提供裁判模型的 API，需要一个多模态强模型（如 Gemini、GPT-4o、Claude 等）。

---

## 九、多模态任务分析

### 80A3 模型无多模态能力
80A3_0317_upsampling 不能看图片、听音频。这影响的是任务执行质量（不是评估框架问题）。

### 220 个任务的模态分布
| 类型 | 数量 | 占比 |
|------|:---:|:---:|
| 📄 纯文档/表格 | 201 | 91.4% |
| 🖼 涉及图片 | 11 | 5.0% |
| 🔊 涉及音频 | 4 | 1.8% |
| 🎬 涉及视频 | 3 | 1.4% |
| 📐 涉及CAD | 2 | 0.9% |
| **多模态合计** | **19** | **8.6%** |

### 数据集无多模态标签
GDPval 数据集没有专门的模态标签字段，需要通过文件后缀自动判断。

### 评估建议
分开统计:
- **纯文档任务得分 (201个)** → 反映模型核心工作能力
- **多模态任务得分 (19个)** → 反映多模态能力（80A3 预期低）

---

## 十、待办事项

1. ⏳ **等 80A3 跑完 220 个任务**（重启后检查进程，必要时重新启动）
2. ❓ **确定裁判模型 API**（需要多模态强模型）
3. 📝 **编写评分脚本**（基于 rubric_json 的绝对评分 和/或 配对盲评）
4. ❓ **是否跑第二个模型**（MiniMax M2.5 或其他，用于配对比较）
5. 📊 **结果分析**（分模态统计、按行业/职业维度分析）

---

## 十一、常用命令速查

```bash
# 进入项目
cd ~/gdpval-eval && source .venv/bin/activate

# 检查评估进程
ps aux | grep "run_eval" | grep -v grep

# 继续跑评估
python run_eval.py --all

# 后台跑（nohup）
nohup python run_eval.py --all > eval.log 2>&1 &

# 查看进度
python run_eval.py --summary

# 查看 results.json 快速统计
python -c "import json; r=json.load(open('output/80A3_0317_upsampling/results.json')); print(f'完成:{len(r)}/220 成功:{sum(1 for x in r if x.get(\"success\"))}')"

# 清理僵尸 Docker 容器
docker ps --format '{{.ID}} {{.Names}}' | grep -v -E 'gym-|toolathlon|agent-env|anydev' | awk '{print $1}' | xargs -r docker rm -f

# 切换模型: 编辑 .env 中的 BASE_URL / API_KEY / MODEL_NAME
```
