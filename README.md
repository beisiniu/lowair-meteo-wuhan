# 低空气象保障：选址选线仿真平台气象扩展——公开数据与实验代码

> 本仓库配套课程论文的公开数据与实验代码，论文研究主题为：
> **“面向城市低空飞行安全的气象风险分析与保障方案设计——基于选址选线仿真平台的气象扩展实验”**。
>
> 仓库仅包含研究数据、增量代码、接口说明与参考结果，不包含作者个人信息或论文文档本体。

---

## 1. 项目简介与研究内容

本研究在课程实训低空物流选址选线仿真平台（底座 Python 包名 `lowair`）之上，以**不修改底座源码**的独立扩展包 `met_ext` 叠加气象风险分析与运行保障模块，围绕“气象风险识别 → 气象分型 → 选址 MILP → 动态离散事件仿真保障策略评估”展开：

1. **多源气象数据与严格因果对齐**：
   - 使用 2016–2025 年共 10 年武汉 ERA5 逐小时再分析数据（**87,672 小时**，网格 `30.5°N, 114.25°E`）与 NOAA NCEI ISD 武汉天河站（站号 **`57494099999`**，USAF `574940` / WBAN `99999`）METAR 报文。
   - 构建**严格因果逐小时 METAR 匹配表**：仅使用报文时间（由 UTC 转北京时间 UTC+8）**≤ 当前整点**的最新 `FM-15` 常规报文，6 小时（360 分钟）内无可用报文则记为缺测（`metar_age_min` 为 NaN，共 3,539 小时 / 4.04%），不向仿真或预测泄露未来天气。
2. **气象风险分型与风三角物理模型**：
   - 使用东向/北向风矢量分量（保留风向信息）、阵风、向量风切变率、降水、气温、截断能见度、相对湿度等特征，在训练期（2016–2021）做 KMeans（K=8）气象分型。
   - 采用蟹形修正风三角模型计算航段地速与可行性，建立巡航/起降两阶段的四级（绿、黄、橙、红）气象风险分级规则，并设置报文新鲜度（`metar_age_min`）门控、冻雨/冻毛毛雨/冰粒等相态识别以及 `BECMG` 趋势项。
3. **多情景气象选址 MILP**：
   - 平台原生气象判据在武汉 2016–2025 十年的实证盲区：底座 `WIND_FIELD="wind_speed_10m"` 配 `weather_feasible`（`wind_speed_10m ≤ max_wind_mps` 且为正）在 12 m/s 机型阈值下，十年 ERA5 网格 10 m 风速最大值仅 11.56 m/s（触发 0 次 WEATHER_LIMIT），而同期 120 m 风速最高 16.82 m/s、10 m 阵风 ≥12 m/s 达 1,684 小时；2024 年 2 月冻雨期间 10 m 风仅约 5 m/s。
   - 构建需求簇 × 气象分型下的两阶段字典序 MILP（`static_calm` 静风基准、`mean_exp` 期望覆盖、`cvar_robust` CVaR 尾部风险模型），在验证期（2022–2023）对风险厌恶权重 λ 进行选择（预设期望损失相对最小值上浮不超过 +0.5% 的候选中取最小 CVaR），并做 K=4/6/8 站点数灵敏度与贪心/随机基线对比。
4. **动态离散事件仿真保障策略**：
   - 子类化底座 `_Engine` 得到 `DynamicMeteoEngine`，在 SimPy 离散事件流中按小时更新风场与风险，对比不同保障策略（如静态方案、小时级气象门控、动态选线/高度重选、基于 1 小时前区域天气升级预测 `prepos_model` 的预置/预部署 S3 等），并在飞行结束后依据统一的 `TAKEOFF`/`LANDED` 事件时间戳做公平的空中橙/红气象暴露审计。
5. **跨片区地理验证**：
   - 主片区：**武昌滨江—沙湖片区**（565 栋研究建筑、50 个候选屋顶点、635 个需求网格、300 个匹配屋顶接收点；15,000 个站点-接收点对，其中空路径对 650）。
   - 验证片区：**东湖—光谷核心片区**（1,078 栋研究建筑、50 个候选屋顶点、833 个需求网格、451 个匹配屋顶接收点；22,550 个点对，其中空路径对 1,774）。

---

## 2. 目录结构

```text
<仓库根目录>/
├── README.md                        # 本文件：项目说明、数据/许可、复现与诚实性声明
├── LICENSE                          # 代码 MIT 许可 + 数据各自许可声明
├── requirements.txt                 # 第三方依赖（宽下限约束，Python 3.14）
├── .gitignore
├── code/
│   ├── README.md                    # 代码与运行时目录约定补充说明
│   ├── met_ext/                     # 气象扩展层源码（13 个 .py，原样复制；不含底座 lowair）
│   ├── scripts/                     # 正式数据下载、解析、因果对齐、航线库预计算与选址脚本（6 个）
│   └── geo_pipeline/                # OSM 建筑/水体获取与清洗脚本（02、03、geo_overpass_common.py 及 README）
├── docs/
│   └── platform_interface.md        # 底座 lowair 与增量 met_ext 的接口契约文档
├── data/
│   ├── data_dictionary.md           # 全部主要 CSV/JSON 逐列含义、单位、时间基准与缺失约定
│   ├── era5/
│   │   ├── era5_2016_2025_hourly.csv
│   │   └── README_ERA5.md           # Open-Meteo/ERA5 来源、单位、CC BY 4.0、Copernicus 署名与文献
│   ├── metar/
│   │   ├── metar_sim_causal_2016_2025_hourly.csv
│   │   └── README_METAR.md          # NOAA 站号、因果匹配规则、逐列含义、公共领域说明
│   ├── geo/
│   │   ├── wuhan_main_case.json
│   │   ├── wuhan_validation_case.json
│   │   └── ODbL_LICENSE_NOTICE.md   # OSM 署名、ODbL 1.0 Share-Alike、合成高度与需求权重说明
│   ├── routes/
│   │   ├── route_library_summary.json
│   │   ├── route_option_statistics.csv
│   │   ├── route_option_statistics_summary.json
│   │   └── README_routes.md
│   └── weather_regimes/
│       ├── weather_regimes_train_table.csv
│       ├── lambda_validation_table.csv
│       └── README_weather_regimes.md
└── results_reference/               # 参考结果快照目录（含 .gitkeep；最终实验结果 CSV 在发布前补充到这里）
    ├── .gitkeep
    ├── README.md
    ├── prepos_metrics.json
    └── siting/                      # 选址阶段参考快照（lambda 验证表、完成标记 JSON、训练矩阵 npz）
```

此外，随仓库配套提供（不在 git 目录内）的 **Release 数据压缩包** `release_assets/meteo_lowair_data_bundle_v2.zip`：
- 包含 `data/` 下全部数据与说明文件（因此 `data/geo/ODbL_LICENSE_NOTICE.md` 也在压缩包内紧邻两个 OSM 衍生 JSON）；
- 额外包含 `route_libraries/route_lib_main.pkl`（约 10.54 MB）与 `route_libraries/route_lib_validation.pkl`（约 15.12 MB）两个航线几何缓存，供复核而不必重跑底座规划器；
- 另附压缩包内的 `README.md` 与 `LICENSE`。

---

## 3. 数据来源与许可

| 数据 | 来源与标识 | 许可/使用条款 | 署名与再分发义务 |
| --- | --- | --- | --- |
| **ERA5 逐小时再分析**（`data/era5/`） | Copernicus Climate Change Service (C3S) ERA5，经 **Open-Meteo Archive API**（`https://archive-api.open-meteo.com/v1/archive`）获取；返回网格 `30.5°N, 114.25°E` | **CC BY 4.0**（Creative Commons Attribution 4.0 International） | 必须署名 **Copernicus Climate Change Service (C3S)**（ERA5 提供方）并注明经 **Open-Meteo** API 获取；建议引用 Hersbach et al. (2020), *QJRMS*, 146(730):1999–2049, `https://doi.org/10.1002/qj.3803` |
| **METAR 报文衍生表**（`data/metar/`） | **NOAA NCEI Integrated Surface Database (ISD)**，`global-hourly` 数据集；站点 **`57494099999`**（USAF `574940`，WBAN `99999`，站名 `TIANHE, CH`，30.783758°N, 114.2081°E，高程 34.44 m） | NOAA 数据为美国政府公共领域作品（开放使用、可再分发） | 注明来源 “NOAA National Centers for Environmental Information (NCEI), Integrated Surface Database (ISD)” 并说明所做筛选与解析处理 |
| **OSM 地理衍生 JSON**（`data/geo/` 及航线几何衍生） | OpenStreetMap，经 **Overpass API**（`https://overpass-api.de/api/interpreter`）获取建筑 `way["building"]` 与水体 `natural=water` | **ODbL 1.0**（Open Database License，`https://opendatacommons.org/licenses/odbl/` 与 `https://opendatacommons.org/licenses/odbl/1.0/`） | 必须署名 **`© OpenStreetMap contributors`**；公开使用或再分发衍生数据库（或其适配衍生库）须履行 **相同方式共享（Share-Alike）** 义务并保留修改说明。代码的 MIT 许可**不覆盖**这些数据许可 |

详细许可文本见根目录 `LICENSE`、`data/era5/README_ERA5.md`、`data/metar/README_METAR.md` 与 `data/geo/ODbL_LICENSE_NOTICE.md`。

---

## 4. 如何下载原始数据

原始数据均可公开重新获取；脚本已统一使用环境变量 `METSIM_ROOT`（默认自动推断为仓库根目录）解析路径，不含本机绝对路径。

### 4.1 ERA5（Open-Meteo Archive API）
```bash
python code/scripts/fetch_era5_10y.py
```
- 分两段（2016–2020、2021–2025）请求 `models=era5`、12 个逐小时变量、`timezone=Asia/Shanghai`、`wind_speed_unit=ms`、`precipitation_unit=mm`。
- 默认输出到 `data/era5/era5_2016_2025_hourly.csv`，并在 `data/era5/raw/` 保存两段原始 JSON、`data/era5/manifest_2016_2025.json` 记录返回网格坐标与单位（可用 `METSIM_ERA5_OUT` 改输出目录）。若直接覆盖 `data/era5/` 下的发布副本，建议先备份做一致性对比。

### 4.2 NOAA METAR（NCEI ISD 原始 CSV → 解析 → 严格因果表）
原始 NOAA 分卷 CSV 单个约 10.3–13.5 MB、合计约 58 MB。因属可再生原始观测、且为保持 git 仓库精简，**不纳入 git `data/` 目录**（也不会把大体积原始 CSV 塞进版本库）。按顺序执行：

```bash
# 1) 下载 5 个两年段原始 ISD CSV 到 raw_downloads/noaa_isd/（已 gitignore；可用 METSIM_NOAA_RAW_DIR 指定其他目录）
python code/scripts/fetch_metar_10y.py

# 2) 生成非因果最近报文参考表 data/metar/metar_2016_2025_hourly.csv 与年度覆盖 JSON（±120 min 最近匹配，不可用于因果仿真）
python code/scripts/parse_metar_10y.py

# 3) 生成严格因果逐小时表 data/metar/metar_sim_causal_2016_2025_hourly.csv（报文时间 <= 当前整点、6 h 容差）
python code/scripts/build_causal_metar.py
```
下载请求参数：`dataset=global-hourly`、`stations=57494099999`、`format=csv`、`includeStationName=true`。

### 4.3 OpenStreetMap 建筑与水体（Overpass API）
详细说明见 `code/geo_pipeline/README.md`：
```bash
python code/geo_pipeline/geo_overpass_common.py   # 可选：预下载两份水体原始 JSON（water_probe_c1/c2）
python code/geo_pipeline/02_fetch_buildings.py    # 拉取建筑轮廓并缓存原始 JSON 到 geo_work/raw/
python code/geo_pipeline/03_build_dataset.py      # 离线清洗投影并输出 JSON/地图/统计到 geo_work/output/
```
- 默认写入 `geo_work/`（已 gitignore），不会直接覆盖 `data/geo/` 中的参考 JSON。
- 使用或再分发 OSM 衍生输出请遵守 **ODbL 1.0** 并署名 `© OpenStreetMap contributors`。

---

## 5. 如何复现

### 5.1 运行环境与依赖
- 论文实验环境：**Python 3.14**。
- 安装第三方包：
  ```bash
  pip install -r requirements.txt
  ```
  核心第三方包包括：`numpy`、`pandas`（≥2.2，因果脚本使用 `groupby.apply(..., include_groups=False)`）、`scipy`（`scipy.optimize.milp`）、`scikit-learn`（KMeans、StandardScaler、LogisticRegression、HistGradientBoostingClassifier）、`shapely`（≥2.0，STRtree 接口）、`pyproj`、`requests`、`matplotlib`；底座仿真与 schema 使用 `simpy` 与 `pydantic`（主要被外部底座 `lowair` 调用）。
- 依赖未写死精确版本号，均给出宽下限约束。

### 5.2 底座 `lowair` 的依赖边界（重要）
- **本仓库不提供课程实训底座 `lowair` 的源码**（原项目 `platform_src` 课程实训平台源码因课程实训约定不予公开再分发）。运行完整选址-航线规划、接收点匹配与动态离散事件仿真，需通过课程实训渠道获得 `lowair` 底座框架。
- 将 `lowair` 所在目录（即执行 `import lowair` 可成功的父目录，例如底座的 `src/`）设置到环境变量：
  - Linux/macOS：`export PYTHONPATH=/path/to/lowair_src`（或 `export LOWAIR_SRC=/path/to/lowair_src`）
  - Windows PowerShell：`$env:PYTHONPATH = "D:\path\to\lowair_src"`（或 `$env:LOWAIR_SRC = "D:\path\to\lowair_src"`）
- 底座接口契约（`lowair.schemas`、`lowair.simulation.engine._Engine`、`lowair.routing.*`、`lowair.receivers.service.match_receivers_with_report` 等）详见 `docs/platform_interface.md`。

### 5.3 无需底座 `lowair` 也能直接复核的部分
仅凭 `pip install -r requirements.txt`（无需 `lowair`）即可运行和核对：
- 气象数据加载与风险分级：`met_ext.weather_loader`、`met_ext.risk_rules`（除 `to_platform_aircraft` 外）、`met_ext.wind`；
- 气象分型与选址 MILP 模型本身：`met_ext.scenarios`、`met_ext.siting_models`；
- S3 天气升级预测模型：`met_ext.prepos_model`；
- 地理清洗流水线：`code/geo_pipeline/`（仅需 OSM 原始下载或离线缓存 JSON）。

下面给出一个最小自检脚本。把代码保存为仓库根目录下的 `self_check.py`，然后运行 `python -B self_check.py`（`-B` 禁止生成 `.pyc`/`__pycache__`）：

```python
from pathlib import Path
import sys
import pandas as pd

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "code"))
from met_ext.risk_rules import state_risk_arrays, FC30_REF
from met_ext.weather_loader import to_w_arrays

era = pd.read_csv(root / "data/era5/era5_2016_2025_hourly.csv", parse_dates=["time"])
met = pd.read_csv(root / "data/metar/metar_sim_causal_2016_2025_hourly.csv", parse_dates=["time"])
mcols = ["time", "metar_age_min", "vis_m", "t_c", "fzra_cur", "fzdz_cur", "pl_cur", "sn_cur",
         "ra_cur", "ts_cur", "fg_cur", "re_fzra", "cloud_min_agl_m", "cloud_bkn_agl_m", "trend_fzra_in_becmg"]
df = era.merge(met[mcols], on="time", how="left", validate="one_to_one").rename(columns={
    "wind_speed_10m": "u10", "wind_speed_80m": "u80", "wind_speed_120m": "u120",
    "wind_direction_10m": "wd10", "wind_direction_80m": "wd80", "wind_direction_120m": "wd120",
    "wind_gusts_10m": "gust10", "temperature_2m": "t2m", "precipitation": "precip",
})
w = to_w_arrays(df.iloc[:500])
out = state_risk_arrays(w, az_deg=90.0, z_cruise=120.0, h_top=138.0, env=FC30_REF)
print("merged hours:", len(df), "risk outputs:", list(out.keys()) if isinstance(out, dict) else type(out))
```

若希望直接调用未改动的 `weather_loader.load_merged_weather(root)` 或 `experiment_harness.load_case_context(root, role)`，请先执行下面这段纯本地目录映射代码（把 `data/` 下文件复制到原工作区约定的目录，不修改 `data/` 原文件；这些目标目录均已列入 `.gitignore`）：

```python
from pathlib import Path
import shutil

root = Path.cwd()  # 在仓库根目录运行
(root / "met_data" / "routes").mkdir(parents=True, exist_ok=True)
for sub, fn in [("era5", "era5_2016_2025_hourly.csv"), ("metar", "metar_sim_causal_2016_2025_hourly.csv")]:
    dst = root / "met_data" / fn
    if not dst.exists():
        shutil.copy2(root / "data" / sub / fn, dst)

geo_out = root / "work" / "B_wuhan_geo" / "output"
geo_out.mkdir(parents=True, exist_ok=True)
for fn in ["wuhan_main_case.json", "wuhan_validation_case.json"]:
    dst = geo_out / fn
    if not dst.exists():
        shutil.copy2(root / "data" / "geo" / fn, dst)
```

### 5.4 需要底座 `lowair` 的完整实验步骤
1. **获取航线库缓存**（二选一）：
   - 从 GitHub Release 附件 `meteo_lowair_data_bundle_v2.zip` 中把 `route_libraries/route_lib_main.pkl` 与 `route_lib_validation.pkl` 解压到仓库根目录 `route_libraries/`（选址脚本会自动复制进 `met_data/routes/`），或直接放进 `met_data/routes/`；或
   - 在已配置好 `lowair` 导入路径的前提下运行 `python code/scripts/precompute_wuhan_routes.py`（默认输出到本地 gitignored 的 `met_data/routes/`，输入地理 JSON 自动读取 `data/geo/`；可用 `METSIM_ROUTE_CACHE_DIR` 和 `METSIM_GEO_INPUT_DIR` 覆盖）。
2. **运行选址阶段**：
   `python code/scripts/run_siting_stage.py`
   - 脚本自动准备本地 `met_data/` 视图以兼容未改动的 `weather_loader`，从 `data/geo/wuhan_main_case.json` 读取主片区，拟合 K=8 气象分型（输出 `weather_regimes_train_table.csv`）、预计算训练情景可达/送达时间矩阵（`siting_scenario_matrices_train.npz`）并求解各选址 MILP（输出 `lambda_validation_table.csv`、`siting_models.pkl`、`siting_stage_done.json` 到本地 gitignored 的 `results/`）。
   - 路线预计算摘要记录的原机墙钟耗时约为：主片区 459 s、验证片区 742 s；选址阶段另有情景矩阵构建与多轮 MILP 求解。建议直接使用 Release 中的 `route_libraries/` 缓存跳过路线重算。
3. **动态策略对比实验**：
   - 使用 **`met_ext.experiment_harness`** 中的 `load_case_context`、`generate_poisson_tasks`、`compute_preposition_for_window`、`build_opt_tables_and_div`、`build_network_for_plan`、`run_one_policy`、`flatten_run_metrics` 等函数组装各气象保障策略并汇总指标。`exp_worker.py` 中定义的核心策略组合标签为 `CORE_RUNS = ['S0', 'S1_win', 'S1_day', 'S_wind10', 'S2', 'S3']`，选址方案标签如 `M_static, M_mean, M_robust, M_greedy` 等（详见该文件顶部常量）。
   - `load_case_context(base_dir, role)` 读取 `<base_dir>/work/B_wuhan_geo/output/wuhan_<role>_case.json` 与 `<base_dir>/met_data/routes/`；请先按 5.3 节建立本地 `work/` 与 `met_data/` 目录映射，并把 `route_lib_<role>.pkl` 放入 `met_data/routes/`。
   - 注意 `met_ext/exp_worker.py` 是多进程并行 worker（Windows `spawn` 兼容），其内部 `_setup_sys_paths` 按原工作区习惯搜索 `BASE/platform_src/src` 与 `BASE/met_deps`，并从 `results/` 读取 `prepos_model.pkl` 等中间产物；外部读者复现时建议优先直接调用 `experiment_harness` 与 `sim_engine.run_dynamic_simulation` 接口，或按其 `_setup_sys_paths` 的约定准备运行时目录。
   - `results_reference/` 提供已跑结果的参考快照供直接核对，无需先跑数小时仿真。

---

## 6. 诚实性与适用边界声明（阅读与引用前必读）

1. **合成建筑高度场（2.5D 教学高度场，非实测三维建筑）**：
   - 建筑轮廓来自 OSM，但**高度绝大多数是缺省假设值**：字段 `height_source` 的缺省取值为 **`fallback_assumed`**。
     - 主片区：**494 / 565 = 87.43%** 的建筑为 `fallback_assumed`（统一取本片区有依据高度中位数四舍五入整数 **21 m**）；仅 6 栋（1.06%）直接来自 OSM `height` 标签，65 栋（11.50%）由 `building:levels` 按 3.0/3.6 m 层高估算。
     - 验证片区：**1,060 / 1,078 = 98.33%** 为 `fallback_assumed`（缺省高度 **18 m**）；仅 1 栋（0.09%）来自 `height`，17 栋（1.58%）来自层数估算。
   - 地形采用平底局部基准 `z_ground_ref = 0 m`（无 DEM 起伏），因此本模型是**教学用 2.5D 高度场假设，不是实测三维建筑高度场，也不是实测三维风场边界**。飞行高度 50–300 m 指相对局部地面的真高 AGL，航线离某屋顶的净空需另算 `z_agl - z_roof` 并保留安全裕度。
2. **合成需求权重（非真实人口/医院订单）**：
   - `demand_cells.weight` 由 100 m 格内建筑面积 + 5% 均值底噪、乘固定种子 `U(0.8, 1.2)` 随机扰动（seed=42）并均值归一化得到（`meta.population_identity = synthetic_weight_from_buildings`）。
   - 为适配底座 `DemandCell` schema，传入平台的 `population_count`/`demand_weight` 只是把这些合成相对权重缩放至总和 100,000，**绝不代表真实人口普查值或真实医院/物流订单量**。航线暴露指标 `pop_proxy` 也只是该合成权重在 50 m 走廊内的面积加权和。
3. **厂商包线参考值与假设续航预算**：
   - `FC30_REF` 参考大疆 FlyCart 30 公开规格：巡航速度 15 m/s、最大抗风 12 m/s、货运安全指引 `<12 m/s`（代码取 11.9 m/s）、最大载荷 30 kg；但 **`endurance_s = 1500 s`（25 分钟）是仿真假设续航预算**（介于官方满载悬停 18 min 与长航程工况之间的教学设定），`reserve_ratio = 0.20`、爬升/下降率 3 m/s、装载 90 s / 交接 60 s / 周转 120 s 等也是模型参数设定。
   - `SMALL_REF`（小型末端对照机）的 15 m/s 巡航、10.8 m/s 抗风、2.2 kg 载荷参考教学小型机/公开宣传包线，其 **`endurance_s = 1200 s`（20 分钟）同样是仿真假设值**。动态仿真的能量裕度还受 `PairOptTable` 默认 `e_budget_wh`（2500 Wh）等设定影响，不应外推为实际适航审定续航。
   - `prepos_model` 属于离线回测模型：其文档字符串明确说明时刻 `h` 的特征使用 ERA5 当前小时风场作为“当前状态代理”（再分析资料在实时业务中并非零延迟可得），目标阈值在 2022–2023 验证集上按预设精确率约束（≥0.30）下最大化 F1 选出（定稿阈值 `threshold=0.17`，验证集选阈规则为：验证精确率 ≥0.30 且触发次数 ≥30 的候选中取 F1 最大者；2022–2023 验证精确率 33.3%、召回 20.8%，2024 独立测试 AUC 0.907，详见 `results_reference/prepos_metrics.json`），用于比较预置策略的机制效果，不是业务化数值预报产品的标定结果。
4. **风险分级阈值为论文建议初始值而非强制标准**：
   - `risk_rules.py` 中的四级气象分级阈值（如巡航持续风黄/橙/红 `6/8/10 m/s`、起飞持续风 `4.5/6/8 m/s`、起飞阵风 `8/10.5/13 m/s`、巡航能见度 `3000/1500/800 m`、降水、温度带、云底裕度与切变率等）是**论文提出的第 III 类（运行建议类）初始阈值，仅在 2016–2021 训练期分布与厂商包线联合标定后冻结**（2022–2023 验证、2024 测试与 2025 压力测试均不再调整），不是民航局法规或行业强制标准。约束层级按“第 I 类空域法规硬约束 / 第 II 类厂商包线 / 第 III 类运行建议阈值”表述，气象风险等级则统一用绿、黄、橙、红四级名称。
   - 代码把厂商安全指引（如最大/货运抗风限制、雪/雾运行限制 `snow_fog_prohibited`）和空域合法性规则作为模型内的硬覆盖/硬约束处理，以区分“气象风险等级”与“是否允许放飞”两个概念。
5. **平台底座与本文增量的关系**：
   - 空间网格与图搜索路径规划（`build_spatial_model`/`build_graph`/`plan_route`）、屋顶接收点匹配（`match_receivers_with_report`）、Pydantic 数据模型、SimPy 离散事件引擎 `_Engine` 及基础指标统计均来自课程实训底座 `lowair`；本文贡献在于**增量包 `met_ext`**（因果气象对齐、风三角与四级风险规则、气象分型、多情景/CVaR 选址 MILP、气象动态引擎扩展与暴露审计、预置预测模型）以及武汉 10 年气象数据与地理处理流水线。`met_ext` 未修改底座源文件。
6. **时间基准与数据快照一致性**：
   - 所有小时表的 `time` 均为**北京时间（UTC+8）**，代码依据见 `data/data_dictionary.md` 第 0 节。
   - `results_reference/` 收录选址、预置与最终仿真实验的汇总结果文件（具体清单见 `results_reference/README.md`），论文正文表格与图均由这些汇总文件生成；原始可再分发公开数据与航线缓存另打包在仓库 Release（标签 `v2.0.0`）的数据附件中。

---

## 7. 上传到 GitHub 与 Release 的建议方式

本暂存目录已经清理了个人姓名、学号、本机绝对路径和代理/凭据配置，并且**不包含 `.git` 目录**。你可以：
1. 把 `github_repo_staging/` **里面的所有内容**作为 GitHub 仓库根目录内容上传（上传前先把最终定稿结果 CSV 放入 `results_reference/` 并抽查 README）。
2. 把 `release_assets/meteo_lowair_data_bundle_v2.zip` 作为 **GitHub Release 的附件（Asset）** 上传（航线库 pkl 放进 Release 而非普通 git 历史，仓库更轻便），然后在论文和 README 中填写你自己的仓库链接与 Release 链接。本仓库文档不写死任何账号 URL，也不含任何私人邮箱。


## 定稿实验结果速览（与论文正文一致）

- **原生 10 m 风速判据失效实证**：2016—2025 年武汉网格 10 m 风速最大 11.56 m/s，对 12 m/s 阈值触发 0 次；同期 120 m 风最大 16.82 m/s，120 m ≥8 m/s 达 7,598 h。2024 年 100 个 CRN 窗口中原生静态快照（S1_win/S1_day）与 10 m 风门控（S_wind10）在门控本身上零动作。
- **闭环运行 vs 逐时固定航线门控（2024 年 100 窗，M_robust 选址）**：S3 准时交付率 69.04% 对 S2 65.21%（配对差 +3.83 个百分点，95% 区间 [3.11, 4.55]），橙红在空占比由 0.91% 降至 0.22%，跨 5 种选址布局与东湖—光谷跨片区迁移方向均成立。
- **CVaR 稳健选址**：在闭环运行下 M_robust 相对纯期望 M_mean 准时率 +1.09 点（[0.71, 1.46]）、相对静风 M_static +0.71 点（[0.34, 1.09]），而 M_mean 与 M_static 差异不显著；2×2 析因存在正向交互，点位优势需闭环运行兑现。
- **高度审批自由度是最大单一杠杆**：限 120 m 单高度层后闭环准时率由 69.04% 降至 56.80%（−12.24 个百分点）。
- **冻雨过程与断链压力**：两次 168 h 雨雪冰冻回放中 S1_day 以 94.80%/94.20% 完成率运行却承受 49.45%/61.48% 的红级在空暴露，S3 压到 0.16%/0.00%；2025 年断链测试中 S3 龄期门控将无新鲜观测在空占比从去龄期的 42.50% 压到 0.00%（盲飞保险）。

完整逐行结果、字段含义与样本清单见 `results_reference/experiments/` 及 `docs/results_dictionary.md`；包含完整航线库缓存（pkl）与模型文件的打包数据见仓库 Release 页面：
https://github.com/beisiniu/lowair-meteo-wuhan/releases/tag/v2.0.0
