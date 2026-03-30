# GDPval Local Eval v2 Scoring Architecture

This document explains the v2 scoring redesign added on top of the current
local GDPval evaluation codebase.

The goal of v2 is to improve scoring accuracy by separating:

1. hard structural checks that can be verified deterministically
2. content checks that need a judge model
3. visual/professional-quality checks that need multimodal review


## Why v1 was inaccurate

The original scoring stack had two main issues:

### 1. Pairwise judging over-weighted overall impression

The original `grade_pairwise.py` compared whole submissions primarily from
rendered images. This often favored outputs that were:

- longer
- more polished
- more detailed
- more "consulting-like"

even when they missed explicit hard requirements.

### 2. Rubric judging forced the judge to infer metadata from screenshots

For criteria like:

- correct file type
- basename matches expected name
- exact worksheet names
- first worksheet name
- column existence
- no Excel formula errors

the v1 image-based judge could only guess from screenshots. This caused
avoidable mistakes.


## v2 design principles

v2 follows these principles:

1. **Do not ask the judge to infer metadata that code can extract**
2. **Route each rubric item to the cheapest and most reliable evaluator**
3. **Use structured evidence before multimodal judgment**
4. **Use pairwise judgment after rubric and hard-failure summaries, not before**


## New v2 components

### 1. `artifact_parsers.py`

Purpose:

- parse files into structured metadata
- extract text where possible
- produce a normalized representation for downstream scoring

Supported types:

- spreadsheets: `.xlsx`, `.xls`, `.xlsm`, `.csv`
- documents: `.docx`
- presentations: `.pptx`
- pdf
- text-like formats
- images
- binary fallback

Typical extracted spreadsheet metadata:

- `sheet_names`
- `sheet_names_normalized`
- `first_sheet_name`
- `headers`
- `sample_rows`
- `formula_cells`
- `formula_error_cells`
- `merged_ranges`


### 2. `prepare_task_bundle.py`

Purpose:

Build a single structured evidence file for each task:

`output/{model}/{task_id}/task_bundle.json`

The bundle contains:

- task prompt
- rubric
- reference artifacts
- human deliverables
- model deliverables
- source paths

This becomes the canonical input for all v2 scoring.


### 3. `criterion_router.py`

Purpose:

Route each rubric item into one of four modes:

- `programmatic`
- `hybrid`
- `textual`
- `visual`

Routing is heuristic-based for now, but already improves accuracy by moving
hard structural checks away from the judge model.


### 4. `programmatic_checks.py`

Purpose:

Evaluate rubric items that can be checked deterministically.

Currently supports:

- single `.docx` file checks
- allowed Excel extensions
- basename matching
- worksheet existence
- first worksheet name
- column existence
- formula-error absence
- page/slide limits

These checks emit structured results instead of forcing the judge model to
guess from screenshots.


### 5. `grade_rubric_image.py` (v2 orchestrator)

The file name is unchanged to minimize disruption, but its internal logic is
now v2-style:

1. build/load task bundle
2. route each rubric item
3. use programmatic checks when possible
4. use multimodal judging only for non-programmatic items
5. score model and human separately
6. compare rubric winner against pairwise verdict

The v2 LLM rubric judge supports:

- `PASS`
- `PARTIAL`
- `FAIL`
- `INSUFFICIENT_EVIDENCE`

This is better than forcing a confident yes/no answer when evidence is weak.


### 6. `judge_pairwise_v2.py`

Purpose:

Improve pairwise comparison by using rubric summaries and hard-failure
evidence before asking the judge to compare submissions.

Instead of pure visual impression, the judge receives:

- task prompt
- structured rubric summary
- model hard failures
- human hard failures
- selected visuals

This should reduce false `MODEL_WIN` judgments caused by style and verbosity.


## v2 data flow

```text
run_eval.py
  -> output/{model}/{task_id}/raw files

prepare_task_bundle.py
  -> task_bundle.json

grade_rubric_image.py
  -> rubric_comparison_v2.json

judge_pairwise_v2.py
  -> pairwise_v2.json
```


## Practical scoring policy in v2

### Programmatic checks are authoritative for hard structure

Examples:

- file extension
- basename
- worksheet names
- first worksheet
- page count
- formula errors

### LLM judging is reserved for:

- semantic correctness
- completeness of textual sections
- professional formatting/style
- visually assessed deliverable quality

### Pairwise judging should no longer be the only source of truth

Recommended reporting now includes:

1. hard-check pass rate
2. rubric score rate
3. pairwise win rate


## Known current limitations

v2 is implemented, but the local environment still matters.

### Dependency gaps

If these are missing, parsing quality will degrade:

- `python-docx`
- `pymupdf` (`fitz`)
- `python-pptx`
- `openpyxl`
- `Pillow`
- system `pdftotext` (from `poppler-utils`)

### Bundle quality depends on actual task files

If a task directory has no model output files, the task bundle will be
generated, but model-side scoring will have nothing useful to inspect.

### Pairwise v2 expects rubric v2 output

`judge_pairwise_v2.py` is most useful after rubric v2 results exist.


## Recommended next steps

1. Install missing parsing dependencies locally
2. Run v2 on a task with real model outputs
3. Expand programmatic checks for Excel-heavy tasks
4. Add richer evidence retrieval for hybrid criteria
5. Later, migrate `grade_pairwise.py` to use v2 summaries by default


## Suggested local commands

Build a bundle for one task:

```bash
python gdpval-eval/prepare_task_bundle.py \
  --task-id <task_id> \
  --model-name 80A3_0317_upsampling
```

Run rubric v2 for one task:

```bash
python gdpval-eval/grade_rubric_image.py \
  --model-name 80A3_0317_upsampling \
  --task-id <task_id>
```

Run pairwise v2 for one task:

```bash
python gdpval-eval/judge_pairwise_v2.py \
  --model-name 80A3_0317_upsampling \
  --task-id <task_id>
```


## Summary

v2 improves accuracy by introducing a proper scoring middle layer:

- parse artifacts first
- route criteria by type
- apply deterministic checks where possible
- use multimodal judgment where necessary
- use rubric summaries to guide pairwise comparison

This is the main architectural change required to move from
"judge sees screenshots and guesses" toward a more reliable local GDPval-style
evaluation system.
