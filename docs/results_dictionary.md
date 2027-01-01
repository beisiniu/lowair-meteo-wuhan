# 实验结果数据字典（results_reference/experiments/）

本目录收录论文全部离散事件仿真的汇总结果与统计汇总 JSON。所有仿真在统一的风三角执行物理与 10 min 子小时线性插值风剖面上运行；策略差异仅在放行、选线与途中处置规则。

## 文件与实验块对应

| 文件 | 实验块 | 行数（约） | 内容 |
| --- | --- | --- | --- |
| exp_E_A_2024_main.csv | E_A | 4,000 | 2024 年 100 个互不重叠 48 h 窗口（00:00 BJT 起，+6 h 排空）主测试：5 选址×6 核心策略 + M_robust 消融 + 轻小件机型对照（每窗 40 行） |
| exp_E_B_freeze_summary.csv | E_B | 58 | 2024 两次雨雪冰冻过程（02-01 起与 02-18 起各 168 h 释放 + 6 h 排空）汇总结果 |
| exp_freeze_and_sample_hourly.csv | E_B 与抽样 E_A | 11,712 | 逐小时事件交付/拒单数、队末排队、纯飞行红级与橙红暴露秒数（red_air_s/or_red_air_s/unobs_air_s）及对应小时气象（met_u10、met_u120、met_vis_m、met_fzra、met_pl 等）。用 `job_key`（如 `E_B_0`）或 `block` + `window_id` 筛选过程 |
| exp_E_C_snapshot_sens.csv | E_C | 504 | 6 个风况剧变窗扫描 37 个快照提取时刻偏移 `snap_offset_h`（-12..+24 h）：`S1_snap_scan`（原生 u10≤12 快照布尔）、`S1_u120_snap_scan`（假想 u120≤8 快照布尔）以及偏移为 NaN 的固定策略对照行 |
| exp_E_D_stress2025.csv | E_D | 560 | 2025 年 40 个互不重叠 48 h 窗口真实报文断链压力测试（含 S2_no_age、S3_no_age 对照） |
| exp_E_E_cross_district.csv | E_E | 900 | 东湖—光谷跨片区验证（30 个与 E_A 同起点同种子窗口，阈值与 λ 不重新标定） |
| exp_E_F_K_sens.csv | E_F | 432 | K=4 与 K=8（每站 3 架机不变）选址规模敏感性（24 个窗口） |
| exp_sankey_summary.json | 汇总 | — | 各策略释放风险（c1）→处置通道（c2）→结局（c3）的任务计数矩阵 M1、M2，满足 M1 列和 = M2 行和（流量守恒） |
| paper_stats_bundle.json | 汇总 | — | 论文正文与王牌图使用的全部均值、配对差值、t 分布 95% 置信区间与尾部指标汇总 |

## 主要列定义与单位

- 标识列：`window_id` 窗口编号；`t_start` 窗口起始北京时间字符串（UTC+8）；`month` 起始月份；`siting_label` 选址模型（M_static、M_mean、M_robust、M_greedy、M_rand1 或 K 敏感标签）；`run_label` 运行策略标签；`policy_name` 引擎策略名；`env_tag` 机型与载荷场景标记：`MA` 为主实验中型机 1—8 kg 货重，`MA_light`/`MB_small` 为轻小件 0.3—2.0 kg 对照。
- 机队与分配：`K_sites` 站点数，`sites` 逗号分隔站点 ID，`assigned_cells` 有分配路径的需求格数，`coverage_w_ratio` 有分配格占总服务格权重比例（未分配格订单释放时按 NO_PATH 拒绝，所有运行策略在同一选址下共享）。
- 订单结局：`released`、`delivered`、`rejected`、`unfinished`、`on_time` 为订单计数；`completion_rate` = delivered/released；`on_time_rate_released` = on_time/released（正文“准时交付率”主口径，分母含全部下达订单）；`reject_weather_n` 为 WEATHER_LIMIT 拒单/取消数（气象取消率按其汇总计算）；`mean_delivery_s`、`p90_delivery_s` 仅在已交付订单上统计（无交付窗口为空 NaN）。
- 途中处置：`diversion_abort_delivery_n` 去程途中备降中止单数；`diversion_return_land_n` 交付后返程备降架次数；`pretakeoff_switch_n` 装载后改选其他可行廊道次数；`requeue_precheck_n` 复查无替代而放回队列次数。
- 暴露审计（事后统一口径）：纯飞行区间定义为 [TAKEOFF→HANDOVER] 与 [RETURNING→LANDED]，剔除地面交接与末端等待，按 10 min 分箱积分关闭龄期惩罚的物理气象风险等级。`airborne_red_frac` = 红级在空秒数/总纯飞行秒数，`airborne_or_red_frac` = 橙或红级在空秒数/总纯飞行秒数；`airborne_unobserved_frac` = 报文龄期 >60 min 或缺失时段的在空秒数占比（盲飞指标）；`sorties_*_frac` 为经历对应暴露的架次占比。
- 运行上下文：`stale60_frac` 窗口内 age>60 min 或缺报小时比例；`stale_era5_bad_frac` 断链小时中 ERA5 风/阵风/降水达到强指标的小时占比；`prepos_trigger_frac` 预置标志触发小时比例。

## 运行策略 run_label 对照

`S0` 无气象服务门控（仅电池能量底线）；`S1_win` 窗口起始单次静态快照全局布尔；`S1_day` 每日前一日 20:00 快照全局布尔；`S_wind10` 每 10 min 仅按 10 m 风速 ≤ 机型上限门控默认航线；`S2` 逐整点更新默认航线门控并锁存一小时；`S3` 闭环多廊道多高度择优+趋势预置+装载后改选复查+60 s 途中监测备降。消融：`S3_no_div` 去途中备降，`S3_no_pre` 去趋势预置，`S3_no_age` 去报文龄期门控，`S3_fix120` 限 120 m 高度层变体，`S2_no_age` 为 S2 去龄期对照。
