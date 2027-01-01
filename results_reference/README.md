# `results_reference/` 参考结果目录说明

本目录用于存放课程论文选址与实验结果的**参考快照**，供老师在 GitHub 上直接查看表格结果，而无需先配置底座环境跑完计算。

- `siting/`：选址阶段相关的小型结果快照文件（如 `lambda_validation_table.csv`、`siting_stage_done.json`、`siting_scenario_matrices_train.npz`）。
  - 其中 `weather_regimes_train_table.csv` 的统一归档位置在 `data/weather_regimes/`，本目录不重复放置。
  - `siting_stage_done.json` 是 `run_siting_stage.py` 写出的运行完成标记与 K=6 各模型选中候选点索引对应的站点 ID 列表。
- `prepos_metrics.json`：S3 预置策略的 1 小时前区域天气升级预测模型（`met_ext/prepos_model.py`）在验证期、2024 测试期、2025 测试期的分类评估指标快照。字段结构：
  - 顶层：`threshold`（验证集 F1 选出的触发阈值，当前快照为 0.08）、`val_metrics`、`test2024_metrics`、`test2025_metrics`。
  - 每个子期字典包含 `ml_hgb`（HistGradientBoosting 主模型）、`logistic`（逻辑回归基线，若有）与 `persistence_heuristic`（持续性启发式基线）：
    - `n`：样本小时数；`prevalence`：目标事件发生率；
    - `auc`：ROC-AUC；`brier`：Brier 分数（概率校准误差，越小越好）；
    - `precision_at_theta`、`recall_at_theta`、`f1_at_theta`：按阈值触发时的精确率、召回率、F1（若模型字典含这些键）；
    - `trigger_rate`：触发预置的比例（若存在）。
- `.gitkeep`：保留空目录结构的 `.gitkeep` 标记文件（无内容）。

**重要说明**：在打包暂存时，主实验流水线仍可能继续补跑/更新最终实验结果表。本目录保留打包时刻的参考快照；仓库上传 GitHub 前，应把最终定稿实验结果 CSV 放入本目录（或对应子目录），并核对 `data/weather_regimes/` 中的表格是否与定稿数值一致。二进制 `.npz` 为训练情景可达性/送达时间矩阵缓存（`A` 形状 `(8, D, M)`、`T` 与 `w_dem`、`p_train` 等，可用 `numpy.load(...)` 读取）。


## 定稿补充结果清单
- `siting/siting_models_summary.json`：K=6 与 K=4/8 各选址模型选出的站点 ID 列表、λ 验证表（含各情景覆盖率 G_s 与损失 L_s）与选 λ 规则。
- `prepos_metrics.json` / `prepos_model.pkl`：趋势预置预测器的训练/验证/测试指标与模型文件。
- `native_platform_evidence.json`：平台原生引擎在冻雨、高空强风、常态三类窗口的对照指标、`simulate(weather=...)` TypeError 证据与源码行号锚点。
- `mechanism_climate_stats.json`、`metar_age_and_phase_by_year.csv`、`mech_wind_triangle_grid.csv`：10 年风廓线/阵风/切变平滑统计、逐年报文龄期与相态小时统计、风三角与标量模型时间误差解析网格。
- `experiments/`（实验全部完成后写入）：E_A–E_F 全部仿真汇总 CSV、逐小时冻雨过程序列、桑基矩阵与 52 条文献核验表副本（`docs/verified_references.json`）。
