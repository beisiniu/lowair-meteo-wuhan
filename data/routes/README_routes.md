# 航线库摘要与抽样统计说明

## 本目录文件（随 git 仓库分发）
- `route_library_summary.json`：由路线库预计算脚本 `code/scripts/precompute_wuhan_routes.py` 生成的总体摘要（主片区与验证片区）。
- `route_option_statistics.csv`：从本地 `route_lib_main.pkl` 与 `route_lib_validation.pkl` **直接统计生成**的 tidy 长表（列：`case_role, record_type, variant, metric, value, unit, n_basis`）。
- `route_option_statistics_summary.json`：与 CSV 同源计算的紧凑计数摘要（便于程序直接读取空路径对数与每对选项数分布）。

**大型二进制缓存 `route_lib_main.pkl`（约 10.54 MB）与 `route_lib_validation.pkl`（约 15.12 MB）不放入 git 的 `data/` 目录。** 它们作为航线几何缓存放在 Release 数据压缩包 `meteo_lowair_data_bundle_v2.zip` 的 `route_libraries/` 目录下供直接复核，也可以用 `code/scripts/precompute_wuhan_routes.py`（需要课程底座 `lowair`）重新生成。

## 路线选项变体（variants）定义
来自 `code/met_ext/routes_wuhan.py` 中的 `VARIANTS`（巡航高度 `z_c` 为局部地面以上高度 AGL 的 NAP 标高设定）：

| `variant` | 巡航高度 `z_c`（m） | 路径策略 `RoutePolicy` | 暴露惩罚权重 `risk_lambda` | 含义 |
| --- | --- | --- | --- | --- |
| `z80_short` | 80 | `SHORTEST` | 0.0 | 80 m 层最短路径 |
| `z120_short` | 120 | `SHORTEST` | 0.0 | 120 m 层最短路径（排序时优先置为默认参考选项） |
| `z120_lowpop` | 120 | `LOW_EXPOSURE` | 8.0 | 120 m 层低合成暴露路径 |
| `z180_lowpop` | 180 | `LOW_EXPOSURE` | 5.0 | 180 m 层低合成暴露路径 |

- 空间模型参数：`grid_step_m = 25.0` m，`buffer_m = 8.0` m，`vertical_clearance_m = 8.0` m，航线候选起终点为候选屋顶 `Site` 与匹配屋顶接收点 `Receiver`（接收点最大匹配距离 150 m，需求网格步长 25 m 用于空间模型；需求属性格本身 100 m）。
- 每条选项由底座 `plan_route` 计算几何；若 `not p.ok` 或巡航点为空或 `horizontal_m < 30 m` 则舍弃，并对近似相同几何去重；若一对起终点没有任何可用选项，**保留空列表 `[]`，不伪造未经避障验证的直线航线**。

## 配对规模与每对选项数分布
- **主片区（main）**：候选点 50、匹配接收点 300，共 **15,000 对**（50×300）；**空路径对数 = 650**；非空路径对 = 14,350；航线选项总数 = **40,840**；平均每对选项数 = **2.7227**。
  - 每对选项数分布：0 项 650 对；1 项 922 对；2 项 1,974 对；3 项 9,846 对；4 项 1,608 对。
- **验证片区（validation）**：候选点 50、匹配接收点 451，共 **22,550 对**（50×451）；**空路径对数 = 1,774**；非空路径对 = 20,776；航线选项总数 = **57,020**；平均每对选项数 = **2.5286**。
  - 每对选项数分布：0 项 1,774 对；1 项 623 对；2 项 4,495 对；3 项 15,225 对；4 项 433 对。

## `route_option_statistics.csv` 指标字典
- `case_role`：`main` 或 `validation`。
- `record_type`：
  - `pair_summary`：配对层面汇总（`variant = ALL`）；
  - `pair_option_count_distribution`：每对可选航线数分布（`metric = pairs_with_<k>_options`，`value` 为满足条件的配对数，`unit = pairs`）；
  - `variant_summary`：按单一 `variant` 统计全部该变体航线选项；
  - `all_variants_summary`：合并全部变体后的航线选项统计（`variant = ALL`）。
- `metric` 与 `unit`（当 `record_type` 为变体汇总时，`n_basis` 为该组航线选项条数）：
  - `route_option_count`（`options`）：该组出现的航线选项条数（注意：一个变体在同一配对中因几何签名去重最多出现 1 次，故各变体计数之和 = 总选项数 40,840 / 57,020）。
  - `horizontal_m_min / p50 / p90 / max`（`m`）：水平航线长度 `horizontal_m` 的最小值、中位数、90 分位数、最大值。
  - `climb_m_min / mean / max`（`m`）：航线爬升高度 `climb_m` 的最小、均值、最大值。
  - `descent_m_min / mean / max`（`m`）：航线下降高度 `descent_m` 的最小、均值、最大值。
  - `pop_proxy_min / p50 / mean / p90 / max`（`synthetic_weight_proxy`）：航路暴露代理 `pop_proxy` 的分布摘要。
  - `over_water_frac_mean`（`fraction_0_1`）：航线穿越水体合并多边形的长度占比均值。
  - `cruise_height_zc_agl_m`（`m_agl`）：该组巡航高度 `z_c` 的中位数（用于核对变体标高）。
- **重要说明 `pop_proxy` 单位**：`pop_proxy` 是航线中心线两侧 50 m 缓冲走廊与各 100 m 需求网格重叠面积比例的加权和（权重为缩放后的合成需求权重，在 `build_wuhan_bundle` 中将已匹配需求权重总和缩放至 100,000 以兼容底座接口）。它是**合成相对暴露代理指标**，不代表真实人口数量或人员密度。

## Release zip 中 `route_libraries/route_lib_*.pkl` 结构
pkl 内为 Python `dict`（仅在信任来源时加载 pickle）：
- `lib`：`dict`，键为 `(site_id, receiver_id)` 元组，值为选项字典列表（可能为空列表 `[]`）。每个选项字典含：
  - `variant`（变体名）、`z_c`（巡航标高 m）、`poly_xy`（水平巡航折线点 `[(x, y), ...]`，局部米制投影坐标，保留 1 位小数）、
  - `horizontal_m`（水平距离 m）、`climb_m`（爬升 m）、`descent_m`（下降 m）、`pop_proxy`（合成暴露代理）、`over_water_frac`（跨水长度占比 0–1）。
- 其他键：`site_ids`、`receiver_ids`、`receiver_xy`、`site_xy`、`site_roof`、`receiver_roof`、`cell_to_receiver`、`wall_s`（预计算耗时 s）、`grid_step_m`（25.0）、`variants`（变体名列表）。
