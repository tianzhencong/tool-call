# GDPval 评估工作对话记录与状态

## 最后更新时间
2026-03-27

## 一、当前文件结构

```
/data/home/zhencontian/gdpval-eval/
├── run_eval.py                    # 任务执行脚本（Stirrup框架）
├── grade_pairwise.py              # Pairwise 配对评分（图片模式）
├── grade_rubric.py                # Rubric 评分（旧版，纯文本模式，一次评所有条目）
├── grade_rubric_image.py          # Rubric 评分（新版，图片模式，逐条评分）
├── gdpval_report.md               # 汇报总结（需更新评分准确性分析）
├── Dockerfile                     # Docker 沙箱环境配置
├── .env                           # API 配置（BASE_URL/API_KEY/MODEL_NAME等）
├── tasks/                         # 220个任务数据
│   ├── task_index.json
│   └── {task_id}/
│       ├── meta.json              # 含 prompt, rubric_json, sector, occupation
│       ├── reference_files/       # 参考文件
│       └── deliverable_files/     # 人类专家答案（185个任务有）
└── output/
    └── 80A3_0317_upsampling/
        ├── results.json           # 任务执行结果（220个全部完成）
        ├── pairwise_grades.json   # 单任务pairwise测试结果
        ├── pairwise_sample20.json # 20个采样任务的pairwise评分结果
        └── rubric_comparison.json # 19个任务的rubric逐条评分结果（模型+人类对比）
```

## 二、任务执行状态（已完成）

- 总任务: 220
- 成功: 174 (79.1%)
- 失败: 46
  - max_turns_reached: 27 (59%)
  - Brave Search API 欠费 402: 18 (39%)
  - Docker路径错误: 1 (2%)
- 进程已结束，results.json 包含全部 220 条记录

## 三、Pairwise 评分状态（已完成）

- 从成功任务中按行业比例采样 20 个（19有效，1个无人类答案）
- 图片模式（Docker + LibreOffice → PDF → PNG）
- 结果: MODEL_WIN=10, HUMAN_WIN=9, Win Rate=52.6%
- 文件: output/80A3_0317_upsampling/pairwise_sample20.json

## 四、Rubric 逐条评分状态（已完成）

- 19 个任务全部完成
- 图片模式，每条 rubric 单独调用裁判
- 分别对模型和人类输出评分
- 结果:
  - 模型平均得分率: 70.6%
  - 人类平均得分率: 73.9%
  - Rubric 判断: MODEL_WIN=5, HUMAN_WIN=14
  - Rubric Win Rate: 26.3%
  - Rubric vs Pairwise 一致率: 12/19 (63%)
- 文件: output/80A3_0317_upsampling/rubric_comparison.json

## 五、关键发现

### 评分方式对比
- Pairwise Win Rate (52.6%) 系统性高估模型表现
- Rubric Win Rate (26.3%) 更保守客观
- 7个不一致中6个是 Pairwise 判 MODEL_WIN 但 Rubric 判 HUMAN_WIN

### 图片模式的问题（已发现，待修复）
1. **文件名/sheet名丢失**: 图片模式下裁判看不到文件名和sheet名，导致相关rubric误判
   - 例: 第一题 "文件名是Sample" 裁判判NO（实际文件名就是Sample.xlsx）
   - Gemini自己也说 "it is not possible to verify the file"
2. **应该文本+图片同时传**: 对齐网站做法 "parsed as both text and as images"
   - 文本提供: 文件名、sheet名、精确数值
   - 图片提供: 格式、布局、图表、颜色等视觉信息

### 视觉类rubric评分验证
- 全部10453条rubric中14.9%涉及视觉/排版
- 19个评估任务中11个有视觉相关rubric
- Gemini能从PNG准确识别: 图表类型、条件格式颜色、流程图结构、嵌入图片/logo
- 模型在流程图/信号图/嵌入图片方面做得不错
- 模型在Excel PivotChart/动态图表方面有问题（图表标题有但数据为空）

### 人工验证的两个案例
1. **审计抽样任务** (83d10b06): Rubric和Pairwise都判MODEL_WIN
   - 模型优势: 样本量计算详细，地域覆盖更全
   - 模型缺陷: 计算需65个样本但只选了14个（Gemini没抓到这个矛盾）
   - 人类优势: 正确选了65个样本，文件名正确
2. **P&L报表任务** (7b08cd4d): Rubric和Pairwise都判HUMAN_WIN
   - 模型缺陷: 费用总额多处错误，Net Income分项错误，输出两个重复文件
   - 人类优势: 数据准确，格式满分

## 六、ichat API 配置

```python
_ICHAT_SOURCE = "tau_bench_eval"
_ICHAT_APPID  = "appav8emxwlpbxpzk0h"
_ICHAT_APPKEY = "WsAdTMgPAhEeArIkhSSYiEtGJCWshnIM"
_ICHAT_URL    = "http://ichat.woa.com/api/chat_completions"
_JUDGE_MODEL  = "gemini-3-pro-preview"
_DOCKER_IMAGE = "gdpval-sandbox"
```

支持多模态: content数组里交替放 text 和 image_url（已验证）

## 七、官方评估方式调研结论

### 论文（OpenAI）
- 裁判: GPT-5-high
- 评分方式: Pairwise，裁判 prompt 未公开
- PNG转换: 是给Agent自检用的（A.3），不是给裁判用的
- 裁判具体怎么处理文件: 未公开

### 网站（Artificial Analysis）
- 裁判: Gemini 3.1 Pro Preview
- 任务执行框架: Stirrup（开源），评分代码: 未开源
- 文件处理: "Document-based files are parsed as both text and as images"
- 具体实现细节: 未公开

### 第三方（botschen/gdpval_eval）
- 有评分代码但只是纯文本pairwise，无多模态
- grading prompt 很简洁，无参考文件

## 八、待完成事项

1. **修复 grade_rubric_image.py**: 加入文件元信息（文件名、sheet名）到prompt，实现"文本+图片"模式
2. **更新 gdpval_report.md**: 加入评分准确性分析章节
3. **可选**: 充值Brave Search API，重跑18个搜索欠费任务
4. **可选**: 对全部有人类答案的成功任务做评分（当前只评了19个采样）

## 九、后台进程状态（关机前）

- run_eval.py: 已完成，无进程
- grade_rubric_image.py: 已完成，无进程
- 所有结果已保存到JSON文件

## 十、重启后恢复操作

1. 读取此文件了解上下文
2. 检查 results.json / pairwise_sample20.json / rubric_comparison.json 确认数据完整
3. 继续待完成事项
