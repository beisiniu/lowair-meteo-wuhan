# 气象分型表与选址 λ 验证表说明

本目录存放论文选址阶段的两份核心小表（复制自项目 `results/` 当前快照）：

1. `weather_regimes_train_table.csv`：基于训练年份（2016–2021）逐小时风向量与气象特征做 KMeans（K=8，`seed=42`）聚类得到的 8 类气象分型中心特征表。
   - 注意风向分量约定：吹向速度分量 `u_e120_ms = -U120 * sin(wd120)`、`v_n120_ms = -U120 * cos(wd120)`；`wd_from_mean_deg` 是由均值向量反算的来向角 `(atan2(-u_e, -v_n))`（0–360°）。
   - `u10_ms` 是 10 m 风速标量 `wind_speed_10m` 的簇均值（不是东西向分量）；`u120_mag_ms` 是簇均值向量模长 `hypot(u_e120, v_n120)`（与 `u120` 标量均值略有差异，属正常的向量合成现象）。
2. `lambda_validation_table.csv`：CVaR 尾部风险权重 λ 在验证期（2022–2023）上的验证表现与 MILP 求解状态表。
   - 当前快照列名为 `val_CVaR20_loss`（历史运行命名），最新 `run_siting_stage.py` 源码中字段名为 `val_CVaR25_loss`（对应源码参数 `alpha_cvar=0.25`）；两者都代表对服务损失 `L = 1 - G` 尾部均值的估计，**具体列名与数值请以同一次运行生成的 CSV 和最终论文表格为准**（本仓库发布前会对齐主实验最终输出）。

逐列单位与定义详见 `../data_dictionary.md`。
