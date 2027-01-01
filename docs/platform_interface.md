# 实训底座 `lowair` 与气象扩展 `met_ext` 接口契约文档

本文档说明**课程实训底座框架（简称 `lowair`）**与本仓库气象扩展层 **`met_ext`** 的分工边界、依赖的底座符号及数据结构约定，帮助读者在不获取课程底座源码的情况下理解“底座提供什么、本文增量做了什么”。

## 1. 边界原则与版权说明
- 本公开仓库**不包含、也不重新分发**课程实训平台 `lowair` 的源代码（原项目目录 `platform_src` 不入库）。
- 本文所有气象保障功能均以**独立 Python 包 `met_ext`** 实现，**不修改 `lowair` 底座源文件**：动态仿真通过子类化底座 `_Engine` 并复用其调度器、队列纪律、SimPy 事件机制与指标构建器完成；航线路径通过调用底座空间模型与图搜索规划器预计算得到。
- 使用完整仿真功能前，须通过课程实训渠道合法获得底座框架 `lowair`，并将其所在目录（包含 `lowair/` 包的目录，或底座的 `src/` 目录）加入 Python 模块搜索路径：
  - 方式一：设置环境变量 `PYTHONPATH` 指向该目录；
  - 方式二：设置环境变量 `LOWAIR_SRC` 指向该目录（本仓库提供的 `code/scripts/precompute_wuhan_routes.py` / `run_siting_stage.py` 等脚本会自动将其加入 `sys.path`）。若底座源码包名为 `lowair`，请确认 `import lowair` 能够成功。
  - 注意：在本公开仓库代码注释和脚本变量名中，底座包名统一写作 `lowair`。

## 2. 扩展层模块清单与对底座的依赖程度
在仓库根目录执行时，令 `sys.path` 包含 `<仓库根>/code`（本仓库脚本会自动加入），即可 `import met_ext`。

| 模块文件（`code/met_ext/`） | 主要职责 | 是否依赖底座 `lowair` |
| --- | --- | --- |
| `__init__.py` | 包说明与版本标识 | 否 |
| `wind.py` | 气象来向→吹向风矢量（`u_e=-U sin(wd), v_n=-U cos(wd)`）、蟹形修正风三角地速、矢量切变率、折线航向与风修正时间 | 否（纯 NumPy） |
| `weather_loader.py` | 读取 ERA5 与严格因果 METAR CSV 并按 `time` 合并为统一 DataFrame（`load_merged_weather`），转换为风险数组字典（`to_w_arrays`），并提供小时到 10 分钟子区间的插值函数 `interpolate_w_arrays` | 否（仅 NumPy/pandas） |
| `risk_rules.py` | 四级气象风险分级向量函数（绿/黄/橙/红）、`AircraftEnvelope` 数据类、`FC30_REF`/`SMALL_REF` 包线参考、`to_platform_aircraft` 转换 | 风险计算本身**不依赖**；仅 `to_platform_aircraft()` 内按需导入 `lowair.schemas.AircraftConfig` |
| `scenarios.py` | 训练期风向量与气象特征 KMeans 气象分型（默认 K=8）、分型概率与预测标签、分层抽样 | 否（NumPy/pandas/scikit-learn） |
| `siting_models.py` | 两阶段字典序 MILP 选址模型（`static_calm`、`mean_exp`、`cvar_robust` CVaR 尾部风险）及贪心/随机基线 | 否（NumPy/SciPy `scipy.optimize.milp`） |
| `prepos_model.py` | S3 预置策略的 1 小时前区域天气升级预测（`HistGradientBoostingClassifier` 对比逻辑回归与持续性启发式）与特征构造 | 否（NumPy/pandas/scikit-learn） |
| `pair_table_builder.py` | 对一组候选航线选项按小时预计算去程/回程时间、风切变/风险等级、能量裕度、可选标志等张量 `PairOptTable` | 调用 `build_pair_opt_table` 时惰性导入 `.sim_engine.PairOptTable`，从而间接依赖 `lowair` |
| `routes_wuhan.py` | 将 OSM 地理 JSON 转换为底座 schema（`Building, DemandCell, Site, Receiver` 等），用底座规划器构建 4 变体航线库并计算走廊 `pop_proxy` | 是（导入期即依赖 `lowair`） |
| `platform_objects.py` | 不重新做几何规划，直接由气象选址/选线结果组装底座原生 `Solution`、`NetworkResult`、`TaskSet` 等对象 | 是（导入期即依赖 `lowair`） |
| `sim_engine.py` | 动态气象离散事件引擎 `DynamicMeteoEngine`（继承底座 `_Engine`）：小时风场更新、动态选线/高度、释放/派遣门控、备降与绕飞恢复、预置与公平暴露审计；入口 `run_dynamic_simulation` | 是（导入期即依赖 `lowair`） |
| `experiment_harness.py` | 可复用实验组装层：载入案例上下文、生成 Poisson 任务、按方案做静态分配与预置计算、组装各策略并调用 `run_one_policy` 输出扁平化指标 | 是（导入期即依赖 `lowair`） |
| `exp_worker.py` | Windows `spawn` 安全的多进程 worker（`init_worker`、`run_job` 等）：在 worker 进程内缓存只读数据并分发单个气象窗口/子实验任务，返回普通 dict/list 记录 | 任务运行时依赖 `lowair`（导入期仅标准库；内部路径按原工作区 `platform_src/src`、`met_deps`、`results/` 约定） |

## 3. 依赖的底座模块与符号契约

以下符号均从 `met_ext` 的实际 `import` 语句和调用点逐一核对整理（不同年份/版本的课程底座若类字段略有差异，应以底座自身定义为准）。

### 3.1 `lowair.schemas`（Pydantic 风格数据模型）
`met_ext` 依赖这些对象支持关键字构造、`model_copy(update=...)` 和 `model_dump(mode='json')`：

- **几何与网络对象**：
  - `RdGeometry(type='Polygon', coordinates=[ring])`：`.type`、`.coordinates`（嵌套列表坐标，`.coordinates[0]` 为外环点列，每个点可按 `[0]`, `[1]` 索引取 x、y）。
  - `Building(building_id, footprint_rd, ground_nap_m, roof_max_nap_m, source_year, quality_flags, source_feature_id)`。
  - `DemandCell(cell_id, polygon_rd, year, population_count, housing_count, demand_weight, receiver_id)`：扩展层依赖 `.cell_id`、`.receiver_id`、`.demand_weight`、`.polygon_rd`。
  - `Receiver`（由 `match_receivers_with_report` 返回，不直接手工构造）：扩展层读取 `.receiver_id`、`.position_rd`（可索引 `[0]`, `[1]`）、`.roof_nap_m`。
  - `Site(site_id, roof_id, building_id, position_rd, roof_nap_m, usable_area_m2, geometry_screen_status, rejection_reasons, permission_status, capacity_assumed, cost_assumed)`。
- **路径规划参数与路线对象**：
  - `RouteConfig(grid_step_m, cruise_nap_m, vertical_clearance_m, buffer_m, policy, risk_lambda)`。
  - 枚举与状态：`RoutePolicy`（用到 `SHORTEST`、`LOW_EXPOSURE`）、`GeometryScreenStatus`（`PASSED`）、`PermissionStatus`（`UNKNOWN`）、`EvidenceStatus`（`ASSUMED`）、`ModelStatus`（`FEASIBLE`）。
  - `Route`：字段含 `route_id, from_id, to_id, polyline_rd_nap, policy, cruise_nap_m, horizontal_m, vertical_m, flight_s, exposure_metrics, checks, model_status, evidence_status, input_hash`（见 `platform_objects.py` 模板构造）。
- **选址解、网络与任务集**：
  - `Assignment(cell_id, site_id, service_mode, delivery_s_without_queue, weight)`；`ServiceMode`（`FLIGHT`, `LOCAL`）。
  - `CoverageMetrics(total_weight, covered_weight, coverage_ratio, uncovered_by_reason, unknown_cell_count, no_receiver_cell_count, served_cell_count)`。
  - `Solution(solution_id, algorithm, selected_sites, assignments, objective, coverage_metrics, status, solver_message, mip_gap, dual_bound, runtime_ms, stage_status, input_hash, k, budget_assumed, seed, uncovered_cells)`；用到 `SitingAlgorithm.MILP`、`SolverStatus.OPTIMAL`。
  - `NetworkResult(network_id, scenario_id, case_id, candidates, receivers, cells, routes, edges, grid_meta, warnings, input_hash, runtime_ms)`。
  - `ServiceEdge(candidate_id, cell_id, receiver_id, service_mode, outbound_id, return_id, delivery_s_without_queue, sortie_flight_s, eligible, reason_codes, input_hash)`。
  - `TaskSet(task_set_id, scenario_id, case_id, tasks, params, hash, generated_at)`。
  - `Task`：由底座/实验组装层构造（`experiment_harness.generate_poisson_tasks` 创建任务对象）。
- **仿真配置、航空器与仿真结果**：
  - `SimulationConfig`：含 `.horizon_s` 等仿真参数（由 `experiment_harness.make_sim_config` 与底座定义共同决定）。
  - `AircraftConfig(template_id, cruise_speed_mps, climb_rate_mps, descent_rate_mps, takeoff_s, landing_s, turnaround_s, loading_s, handover_s, endurance_s, reserve_ratio, max_payload_kg, max_wind_mps, fleet_per_site)`：仿真器运行时还读取 `self.aircraft.max_payload_kg`、`loading_s`、`handover_s`、`turnaround_s`。

### 3.2 `lowair.schemas.common` 与 `lowair.schemas.objects`
- `lowair.schemas.common`：
  - `ErrorCode`：用到 `NO_RECEIVER`、`NO_PATH`、`PAYLOAD_LIMIT`、`WEATHER_LIMIT` 等错误码（`_resolve` 与运行期拒绝路径返回 `ErrorCode`）。
  - `EventType`：用到 `DELIVERED`、`REJECTED`、`LOADING`、`TAKEOFF`、`LANDED`、`HANDOVER`、`RETURNING` 等枚举（代码以 `str(ev.type)` 与 `str(EventType.DELIVERED.value)` 比较，并要求事件 `.type` 与该字符串形式兼容）。
  - `EvidenceStatus`、`ModelStatus`、`RoutePolicy`、`ServiceMode`、`SolverStatus`、`TaskStatus`。
- `lowair.schemas.objects`：
  - `ExposureMetrics(evaluated, length_weighted_density, corridor_population_est, detour_ratio, known_exposure, unknown_length_fraction, unknown_corridor_area_fraction, assumed_exposure)`。
  - `RouteChecks(obstacle_conflicts, corner_cut, vertical_segment_ok, endpoint_connected, smoothed_revalidated, weather_ok, payload_ok, endurance_ok, sla_ok)`。

### 3.3 `lowair.hashing`
- `stable_hash(obj) -> str`：对可序列化字典生成确定性哈希字符串（`met_ext` 取其前 16 位拼接 ID）。

### 3.4 `lowair.receivers.service`（屋顶接收点匹配）
- `RoofFace(roof_id, building_id, polygon_xy_rd, vertices_xyz_nap, normal, tilt_deg, usable_area_m2, source_geometry_lod)`：候选屋顶面模型；`vertices_xyz_nap` 为顶点三维列表，`normal` 为单位法向量（屋顶水平取 `[0,0,1]`）。
- `match_receivers_with_report(cells_raw, faces, max_distance_m=150.0, buildings=blds, route_config=rc) -> (recs, mcells, report)`：
  - 输入原始需求格 `cells_raw`、候选屋顶面 `faces`、最大匹配距离（默认 150 m）、建筑列表与 `RouteConfig`；
  - 返回匹配后的接收点列表 `recs`、匹配后的需求格列表 `mcells`（非空 `.receiver_id`）、匹配报告字典 `report`（`routes_wuhan.py` 提取其中数值/字符串标量存入摘要）。

### 3.5 `lowair.routing.*`（空间网格模型、图构建与航线规划）
`routes_wuhan.py` 在 `build_route_library` 中按以下契约调用（全部在底座内部完成几何避障与图搜索）：
1. `from lowair.routing.grid import build_spatial_model`
   - 调用：`model = build_spatial_model(blds, cells, bbox, rc, margin_m=10.0)`（`bbox` 为局部米制 `[xmin, ymin, xmax, ymax]`）。
   - 扩展层访问：`model.geometry.supporting_building(x, y, z, r)`，用于查询接收点坐标附近（半径 `r` 米，此处 `0.5`）的支撑建筑 ID，以构造终点 `Endpoint`。
2. `from lowair.routing.graph import build_graph`
   - 调用：`graph = build_graph(model, policy, risk_lambda)`（`policy` 为 `RoutePolicy`，`risk_lambda` 为暴露惩罚系数）。
3. `from lowair.routing.planner import Endpoint, plan_route`
   - 起点/终点构造：`Endpoint(s.site_id, x, y, z_roof, building_id, 'site')` 与 `Endpoint(r.receiver, x, y, z_roof, supporting_building_id, 'receiver')`（构造参数顺序为：标识 ID、x、y、标高 z、所属建筑 ID、端点类型字符串）。
   - 规划调用：`p = plan_route(model, graph, src, tgt)`。
   - 返回值 `p` 需具备：`p.ok`（布尔，是否找到可行路径）、`p.cruise_points`（巡航水平点序列，元素支持 `pt[0]`, `pt[1]` 索引）、`p.horizontal_m`（水平长度 m）、`p.climb_m`（爬升 m）、`p.descent_m`（下降 m）。

> 边界说明：底座的标高/坐标内部命名常带 `nap`/`rd`（如 `z_roof_m` 映射到 `roof_nap_m`），在本案例局部平底下 `ground_nap_m = 0.0`，所以局部 NAP 标高数值上等于相对局部地面的高度。

### 3.6 `lowair.simulation.engine` 与 `lowair.simulation.metrics`（动态离散事件底座）
`sim_engine.py` 导入：
- `HORIZON_EPS`：浮点时间比较用极小时间裕量（用于 `stop_s + HORIZON_EPS`）。
- `_Engine`：底座仿真引擎基类。
- `rec_task`：函数，`rec_task(rec) -> task_state`，把运行时任务记录转换为可放入 `SimulationResult.task_states` 的底座任务状态对象。

`DynamicMeteoEngine(_Engine)` 对 `_Engine` 的具体契约要求：
1. **构造函数**：`super().__init__(scenario_id, solution, network, task_set, config, aircraft)`。
2. **基类提供的方法（子类直接调用或重写时通过 `super()` 调用）**：
   - 生命周期/运行钩子：`eng._prepare()`、`eng._release_process(rec)`（生成器/SimPy 进程）、`eng._finalize()`。
   - 释放、服务与状态辅助：`super()._on_release(rec)`、`super().serve(rec, drone_id)`（基类实现异步生成器服务流程）、`self._emit(EventType.X, rec=rec, payload={...})`、`self._sleep(seconds)`（SimPy 超时生成器，产出布尔成功标志）、`self._mark_delivered(rec)`、`self._reject(rec, ErrorCode.WEATHER_LIMIT)`、`self.observe_queue()`。
   - 状态刷新配合：子类重写 `_resolve(self, rec)`、`dispatchable(self, rec, now)`、`next_expiry(self, dispatcher, now)`、`expire(self, dispatcher, now)`、`serve(self, rec, drone_id)` 等钩子（这是本文增量接管动态气象门控的核心扩展点）。
3. **基类初始化的属性/容器（子类直接读写）**：
   - 输入映射：`self.assignments`（键 `cell_id` → `Assignment`）、`self.edges_by_pair`（键 `(site_id, cell_id)` → `ServiceEdge`，`edge.outbound_id` / `edge.return_id`）、`self.routes`（键 `route_id` → `Route`，含 `.flight_s`）、`self.cells`（键 `cell_id` → 需求格对象）。
   - 运行状态：`self.records`（任务运行时记录列表，`rec` 具有 `cell_id, site_id, service_mode, mass_kg_assumed, loading_s, handover_s, turnaround_s, last_leg_s, outbound_s, return_s, service_s, sortie_s, delivered, delivered_at, due_s, released, rejected` 等属性）、`self.events`（事件列表，事件对象含 `.time_s`、`.sequence`、`.type` 等，按 `(e.time_s, e.sequence)` 排序）。
   - 队列与调度器：`self.dispatchers`（字典：`site_id` → 调度器对象 `d`，含 `.queue`、`.run()` SimPy 进程、`.wake()` 唤醒方法）。
   - 其他字段：`self.env`（SimPy 环境：支持 `env.process(...)` 与 `env.run(until=...)`）、`self.stop_s`（仿真结束时刻，秒）、`self.config.horizon_s`。
   - 注意 `sim_engine.py` 中通过局部别名 `d` / `self` 访问的 `observe_queue`、`total_drones`、`peak_queue` 等属性亦来自底座初始化或运行期状态更新。
4. **指标与结果组装**：`from lowair.simulation.metrics import build_metrics`
   - 调用关键字参数（AST 核对自 `sim_engine.py`）：`released`, `not_released`, `delivered`, `on_time`, `rejected`, `unfinished`, `local_delivered`, `flight_delivered`, `delivery_times`, `total_drones`, `peak_queue`。
   - 构造 `SimulationResult` 的关键字参数（AST 核对）：`result_id`, `solution_id`, `task_set_id`, `scenario_id`, `events`, `task_states`, `metrics`, `config`, `input_hash`, `runtime_ms`, `warnings`（另传 `task_states=[rec_task(r) for r in eng.records]`，以及位置参数或 `scenario_id=scenario_id` 等，以 `sim_engine.py` 末尾代码为准）。
   - `run_dynamic_simulation(scenario_id, solution, network, task_set, config, aircraft, env_spec, opt_tables, weather_arrays, policy, **engine_kwargs) -> (SimulationResult, dict)`：
     第二个返回值 `dict` 是气象增量附加信息（含逐小时统计 `hourly_rows`、空中橙/红风险暴露审计等；策略间公平暴露审计在飞行结束后依据底座 `TAKEOFF`/`LANDED` 事件时间戳统一积分计算）。

## 4. `met_ext` 传给底座扩展逻辑的增量数据结构
理解底座与增量的分工，还需了解增量自定义的内存结构（不需要 `lowair` 内部字段参与序列化）：

- **`PairOptTable`**（定义于 `sim_engine.py`）：表示某个 `(site_id, cell_id)` 对在时间轴 `H`（小时）与候选航线选项 `R`（条）上的预计算数组表：
  - 主要数组属性：`out_s`、`ret_s`（形状 `(H, R)`，去/回程飞行秒数）、`level`（`(H, R)` 物理气象风险等级整数）、`gate_ok`（`(H, R)` 布尔门控）、`m_e_wh`（参考载荷能量裕度 Wh）、`p_over_eta`（`(H, R)` 功率/效率项，用于按实时载荷计算能量）、`pop_cost`（暴露代理成本）、`route_len`（水平距离 m）、`z_c`（选项巡航高度 m）；一维标志 `pre_hold`（预置保持标志，默认与 `level` 同形状 `(H, R)`）、`allowed_alt_band`（`(R,)` 布尔）。
  - 标量参数：`e_budget_wh`（可用续航能量预算 Wh，默认 2500.0）、`payload_slope`（载荷能耗斜率，默认 0.3）、`max_payload_kg`（默认 30.0）、`last_leg_s`（末端接驳秒数）、`default_idx`（默认选项下标）。
  - 方法：`energy_margin_wh(r, h, mass_kg=None) -> float`（若传 `mass_kg` 且有 `p_over_eta`，按 `1 + payload_slope * (mass/max_payload)` 修正能耗并加 10% 裕度系数后从 `e_budget_wh` 扣除）。
- **`weather_arrays`**：来自 `weather_loader.to_w_arrays(...)` 的字典，键为 `u10, u80, u120, wd10, wd80, wd120, gust10, precip, rain, t2m, vis_m, t_metar, fzra, fzdz, pl, ts, refzra, ra, snow_flag, fg, cloud_min_agl_m, cloud_bkn_agl_m, metar_age_min, trend_fzra`（均为按小时排列、长度 `H` 的浮点数组）。

## 5. 运行时目录契约与公开仓库布局的差异（实操提示）
为了保持 `met_ext` 源码原样，`weather_loader` 和 `experiment_harness` 保留了原工作区目录名。在公开仓库根目录下，可运行下面的纯本地准备脚本建立映射（不联网、不改动 `data/` 原文件）：

```python
from pathlib import Path
import shutil, sys

root = Path.cwd()  # 在公开仓库根目录运行
sys.path.insert(0, str(root / "code"))  # 让 import met_ext 生效
# 若使用底座：sys.path.insert(0, r"<你的 lowair src 目录>")  # 或在 shell 中设置 PYTHONPATH / LOWAIR_SRC

# 1) weather_loader 需要的 met_data/ 两份小时 CSV
(root / "met_data").mkdir(exist_ok=True)
for sub, fn in [("era5", "era5_2016_2025_hourly.csv"), ("metar", "metar_sim_causal_2016_2025_hourly.csv")]:
    dst = root / "met_data" / fn
    if not dst.exists():
        shutil.copy2(root / "data" / sub / fn, dst)

# 2) experiment_harness.load_case_context 需要的 work/... 地理 JSON
geo_out = root / "work" / "B_wuhan_geo" / "output"
geo_out.mkdir(parents=True, exist_ok=True)
for fn in ["wuhan_main_case.json", "wuhan_validation_case.json"]:
    dst = geo_out / fn
    if not dst.exists():
        shutil.copy2(root / "data" / "geo" / fn, dst)

# 3) 航线库缓存 route_lib_<role>.pkl（若已从 Release zip 解压到 route_libraries/）
(route_dst := root / "met_data" / "routes").mkdir(parents=True, exist_ok=True)
for role in ["main", "validation"]:
    dst = route_dst / f"route_lib_{role}.pkl"
    src = root / "route_libraries" / f"route_lib_{role}.pkl"
    if not dst.exists() and src.exists():
        shutil.copy2(src, dst)
```
随后：
```python
from met_ext.weather_loader import load_merged_weather, to_w_arrays
from met_ext.experiment_harness import load_case_context  # 需已能 import lowair
df = load_merged_weather(root)
ctx = load_case_context(root, role="main")
```
`met_data/`、`work/` 均已加入 `.gitignore`，不会污染公开仓库。
