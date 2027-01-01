# 数据字典（`data/` 与参考结果主要文件）

本字典覆盖随仓库发布的主要 CSV/JSON 每一列（字段）的含义、单位、时间基准与缺失值约定。

## 0. 时间基准核实结论：`time` 是北京时间（UTC+8），不是 UTC

**结论：`data/` 中 ERA5 与 METAR 两份逐小时表的 `time` 列均为北京时间（`Asia/Shanghai`，UTC+8）的无时区后缀本地时间字符串（`YYYY-MM-DD HH:MM:SS`）。** METAR 表中的 `dt_bj` 与 `report_time_bj` 同样是北京时间。

代码依据（逐行核对自项目脚本，原样引用关键代码）：

1. **ERA5（`code/scripts/fetch_era5_10y.py`）**：
   - 请求参数中明确写入本地时区：`'timezone': 'Asia/Shanghai'`（与 `'models': 'era5'`, `'wind_speed_unit': 'ms'`, `'precipitation_unit': 'mm'` 位于同一 `params_base` 字典中）。
   - 落表代码未做时区转换，直接保存 Open-Meteo 按 `Asia/Shanghai` 返回的本地 ISO 时间：
     `df = pd.DataFrame({'time': j['hourly']['time'], **{k: v for k, v in j['hourly'].items() if k != 'time'}})`
   - 因而 `time` 的取值是北京时间本地整点字符串，首行 `2016-01-01 00:00:00`，末行 `2025-12-31 23:00:00`。
2. **METAR（`code/scripts/parse_metar_10y.py` 与 `code/scripts/build_causal_metar.py`）**：
   - NOAA ISD 原始 `DATE` 为 UTC ISO 时间字符串。两个脚本均用同一行转换为北京时间并去除时区标签：
     `met['dt_bj'] = pd.to_datetime(met['DATE'], utc=True).dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)`
   - 逐小时目标时间轴用无时区整点生成：
     `hours_df = pd.DataFrame({'time': pd.date_range('2016-01-01 00:00', '2025-12-31 23:00', freq='h')})`
   - 严格因果表通过 `merge_asof` 将左表 `time` 与右表 `dt_bj` 直接对齐：
     `merged = pd.merge_asof(hours_df, pdf.sort_values('dt_bj'), left_on='time', right_on='dt_bj', direction='backward', tolerance=pd.Timedelta('6h'))`
   - 最后 `merged['time'] = merged['time'].dt.strftime('%Y-%m-%d %H:%M:%S')`。因此 `time` 与 `dt_bj` 处于同一个北京时间坐标轴上，可直接与 ERA5 的 `time` 一对一合并（`met_ext/weather_loader.py` 正是 `era.merge(m, on='time', how='left', validate='one_to_one')`）。
3. **使用注意**：用 `pd.read_csv(..., parse_dates=['time'])` 读入后得到的是无时区（naive）`Timestamp`，代表 **UTC+8 墙钟时间**，切勿当作 UTC 再手动换算；如需带时区时间戳，请使用 `pd.to_datetime(df['time']).dt.tz_localize('Asia/Shanghai')`。

## 1. 通用缺失值与编码约定
- CSV 均为 UTF-8 编码、首行表头、逗号分隔；缺失值在文件中写为空字段，`pandas.read_csv` 默认读为 `NaN`。
- **空字符串与 NaN**：`wx_tokens_all` 在无天气现象词元时写入空字符串，`pd.read_csv` 默认将空串解析为 `NaN`。
- **天气现象标志 0 vs NaN**：严格因果 METAR 表中，`fzra_cur` 等 0/1 指示列在未匹配小时为 **NaN**（缺测，不能当作“无此天气”），在已匹配小时为 0 或 1。`risk_rules.state_risk_arrays` 对缺失标志给 0 默认值但**同时结合 `vis_m`、`metar_age_min` 等新鲜度/缺测门控判断**，因此不应绕开门控直接把 NaN 当安全状态。
- **VRB 风向**：`wind_dir_deg` 为 NaN 但 `wind_spd_ms` 非空时表示 `VRB` 报文；`met_ext/wind.py` 的 `ground_speed_triangle` 对 `VRB` 按保守全侧风 `w_cross = U` 处理。

---

## 2. `data/era5/era5_2016_2025_hourly.csv`
- **规模**：87,672 行数据 × 13 列；时间 `2016-01-01 00:00:00` 至 `2025-12-31 23:00:00`（含闰年 2016、2020、2024 各多 24 h）；全部列 0 缺失。
- **坐标**：ERA5 网格点 `30.5°N, 114.25°E`（API 请求点 `30.59°N, 114.30°E`），返回网格高程 28.0 m。

| 列名 | 单位 | 含义 | 缺失行数 |
| --- | --- | --- | --- |
| `time` | 字符串 `YYYY-MM-DD HH:MM:SS` | 北京时间（UTC+8）整点时刻（无时区后缀） | 0 |
| `wind_speed_10m` | m/s | 10 m 风速标量（`weather_loader` 重命名为 `u10`） | 0 |
| `wind_speed_80m` | m/s | 80 m 风速标量（重命名为 `u80`） | 0 |
| `wind_speed_120m` | m/s | 120 m 风速标量（重命名为 `u120`） | 0 |
| `wind_direction_10m` | ° | 10 m 风向（来向，正北 0° 顺时针；重命名为 `wd10`） | 0 |
| `wind_direction_80m` | ° | 80 m 风向（来向；重命名为 `wd80`） | 0 |
| `wind_direction_120m` | ° | 120 m 风向（来向；重命名为 `wd120`） | 0 |
| `wind_gusts_10m` | m/s | 10 m 阵风风速（重命名为 `gust10`） | 0 |
| `temperature_2m` | °C | 2 m 气温（重命名为 `t2m`） | 0 |
| `relative_humidity_2m` | % | 2 m 相对湿度 | 0 |
| `precipitation` | mm | 前 1 小时总降水量（1 h 步长下数值等于 mm/h 平均强度；重命名为 `precip`） | 0 |
| `rain` | mm | 前 1 小时液态降雨量（重命名为 `rain`） | 0 |
| `snowfall` | cm | 前 1 小时降雪量（雪深当量 cm） | 0 |

---

## 3. `data/metar/metar_sim_causal_2016_2025_hourly.csv`
- **规模**：87,672 行数据 × 23 列；与 ERA5 表通过 `time` 一一对应。

- **来源与规则**：NOAA NCEI ISD 站 `57494099999`（USAF `574940` / WBAN `99999`，站名 `TIANHE, CH`）原始 CSV → 筛选 `REPORT_TYPE` 以 `FM-15` 开头的报文 → `DATE` 从 UTC 转 `Asia/Shanghai` 并去时区得 `dt_bj` → 按 `dt_bj` 排序去重 → `merge_asof` 向后匹配（`direction='backward'`, `tolerance='6h'`）保证仅使用报文时间 ≤ 当前整点且不超过 6 h 的报文。
- **解析函数约定**：天气现象仅在报文主段（`BECMG`、`TEMPO`、`NOSIG`、`PROB...` 或 `RMK` 之前）匹配，`trend_fzra_in_becmg` 单独从 `BECMG` 段提取。天气词元正则 `WX_RE` 定义见 `code/scripts/parse_metar_10y.py`。

| 列名 | 单位/类型 | 含义 | 缺失行数 |
| --- | --- | --- | --- |
| `time` | 字符串 `YYYY-MM-DD HH:MM:SS` | 当前仿真整点（北京时间 UTC+8，无时区后缀） | 0 |
| `dt_bj` | 北京时间字符串 | 匹配报文的报文/观测时间（NOAA `DATE` 按 UTC 解析后转 Asia/Shanghai 再去时区），非空时与 `report_time_bj` 相同 | 3539 |
| `trend_fzra_in_becmg` | 0/1 | `BECMG` 趋势段（截取到 `NOSIG`/`TEMPO`/`PROB`/`=`/`RMK` 之前）中含 `FZRA` 或 `FZDZ` 则为 1，否则 0 | 3539 |
| `vis_m` | m | 主导能见度；`CAVOK` 或 `9999` 记为 `10000.0`，否则为 4 位数字能见度整数米（仅解析报文主段） | 3539 |
| `t_c` | °C | METAR 地表气温（`M` 前缀表示负温）；`risk_rules` 优先使用它，缺失时回退 ERA5 `t2m` | 3539 |
| `td_c` | °C | 露点温度；报文缺露点或编码为 `//` 时为 NaN | 3539 |
| `wind_dir_deg` | °（来向） | 平均风向 0–360°；`VRB`（风向不定）记为 NaN（风速仍有效，风三角模型对 VRB 按保守全侧风处理） | 15520 |
| `wind_spd_ms` | m/s | 平均风速（`MPS`×1，`KT`×0.514444，`KMH`÷3.6） | 3539 |
| `gust_ms` | m/s | 阵风风速（风组 `G` 项，换算同风速）；无阵风项即为 NaN，属正常稀疏字段 | 87131 |
| `fzra_cur` | 0/1 | 当前冻雨 `FZRA` 指示 | 3539 |
| `fzdz_cur` | 0/1 | 当前冻毛毛雨 `FZDZ` 指示 | 3539 |
| `pl_cur` | 0/1 | 当前冰粒 `PL` 指示 | 3539 |
| `sn_cur` | 0/1 | 当前降雪 `SN` 指示 | 3539 |
| `ra_cur` | 0/1 | 当前降雨 `RA` 指示（代码规则：当前天气词元含 `RA` 且不含 `FZRA` 时为 1） | 3539 |
| `ts_cur` | 0/1 | 当前雷暴 `TS` 指示 | 3539 |
| `fg_cur` | 0/1 | 当前雾 `FG` 指示 | 3539 |
| `br_cur` | 0/1 | 当前轻雾指示（脚本按精确词元 `int("BR" in wx_tokens_all.split())` 重算，`-BR` 不计入） | 3539 |
| `re_fzra` | 0/1 | 最近/再冻结降水指示（`RE` 开头且含 `FZRA`/`FZDZ` 的词元，如 `REFZRA`） | 3539 |
| `cloud_min_agl_m` | m AGL | 所有云组（`FEW`/`SCT`/`BKN`/`OVC`）中最低云底真高（高度码×100 ft×0.3048 换算为相对地面米数） | 60186 |
| `cloud_bkn_agl_m` | m AGL | 最低 `BKN`/`OVC` 云底高（m AGL）；无 `BKN`/`OVC` 云组时为 NaN（表示该层无明显多云/阴云遮蔽，而非整份报文缺测） | 74960 |
| `wx_tokens_all` | 字符串 | 报文主天气段解析出的全部天气现象词元（空格连接）；无天气现象时为空串（pandas 默认 `read_csv` 读作 NaN） | 61016 |
| `metar_age_min` | min | 报文年龄 `(time - dt_bj)` 分钟数，范围 0–360；6 h 内无历史报文时为 **NaN** | 3539 |
| `report_time_bj` | 北京时间字符串 | 匹配报文时间字符串（与 `dt_bj` 相同） | 3539 |

### 本地运行脚本可额外生成的非因果参考表（不随 git `data/` 分发）
运行 `python code/scripts/parse_metar_10y.py` 会在 `data/metar/` 生成 `metar_2016_2025_hourly.csv` 与 `metar_10y_coverage_by_year.json`：
- `metar_2016_2025_hourly.csv`（21 列）：`time, report_time_bj, metar_age_min, vis_m, t_c, td_c, wind_dir_deg, wind_spd_ms, gust_ms, fzra_cur, fzdz_cur, pl_cur, sn_cur, ra_cur, ts_cur, fg_cur, br_cur, re_fzra, cloud_min_agl_m, cloud_bkn_agl_m, wx_tokens_all`。与因果表的区别是使用 `direction='nearest'`、`tolerance=120min`（允许当前整点后 120 min 内的报文），`metar_age_min` 取绝对时间差（0–120 min）。**严禁用于因果仿真。**
- `metar_10y_coverage_by_year.json`：逐年 JSON 记录列表，含 `year, hours, matched_within_120min, age_le30_h, age_le60_h, fzra_h, pl_h, ts_h, vis_lt1000_h`。

---

## 4. `data/weather_regimes/`

### 4.1 `weather_regimes_train_table.csv`（8 行 × 13 列）
由 `met_ext/scenarios.py` 在训练期（`time < 2022-01-01`，即 2016-01-01 至 2021-12-31，共 52,584 小时）上计算：
- 9 个聚类输入特征：`u_e120, v_n120`（由 120 m 风速与来向经 `wind_to_uv` 得到的吹向风东向/北向分量，`u_e = -U sin(wd), v_n = -U cos(wd)`）、`u10`（10 m 风速标量）、`gust10`（10 m 阵风）、`shear_hi_s`（80–120 m 风矢量切变率，`‖V_120 - V_80‖ / 40 m`，单位 `s^-1`）、`precip`（mm/h）、`t2m`（°C）、`vis_capped_km`（METAR `vis_m/1000` 截断到 `[0, 10]` km，NaN 用训练列中位数填补）、`rh2m`（%）。
- 以上特征经 `StandardScaler` 标准化后用 `KMeans(n_clusters=8, n_init=15, max_iter=300, random_state=42)` 聚类。`centers_raw` 为原始物理量纲下的簇内均值，下表即簇中心均值。

| 列名 | 单位 | 含义 |
| --- | --- | --- |
| `cluster_index` | 整数 0–7 | KMeans 原始簇标签编号（表行按 `u120_mag_ms` 从小到大排序，行号不等于 `cluster_index`） |
| `prob` | 比例（0–1） | 训练期样本属于该簇的频率（四舍五入到 4 位小数，行合计可能为 1.0000±0.0001） |
| `u_e120_ms` | m/s | 簇平均 120 m 吹向风速的东向分量（负值表示空气向西吹，即偏西风分量） |
| `v_n120_ms` | m/s | 簇平均 120 m 吹向风速的北向分量（负值表示空气向南吹，即偏南风分量） |
| `wd_from_mean_deg` | ° | 由簇平均向量反算的气象学来向角：`(degrees(atan2(-u_e, -v_n)) + 360) % 360`（四舍五入取整） |
| `u120_mag_ms` | m/s | 簇平均向量的模长 `hypot(u_e120, v_n120)`（≤ 簇内风速标量均值，因矢量抵消） |
| `u10_ms` | m/s | 10 m 风速标量 `wind_speed_10m` 的簇均值（不是东西向分量） |
| `gust10_ms` | m/s | 10 m 阵风 `wind_gusts_10m` 的簇均值 |
| `shear_hi_s` | s^-1 | 80–120 m 层向量风切变率的簇均值 |
| `precip_mmh` | mm/h | 小时降水量 `precipitation` 的簇均值（mm 数/1 h 步长） |
| `t2m_c` | °C | ERA5 2 m 气温的簇均值 |
| `vis_capped_km` | km | `clip(vis_m/1000, 0, 10)`（缺失经列中位数填补后）的簇均值，上限 10 km |
| `rh_pct` | % | 2 m 相对湿度的簇均值 |

### 4.2 `lambda_validation_table.csv`（5 行）
- 当前快照列名：`lambda`, `val_expected_loss`, `val_CVaR25_loss`, `n_sites`, `milp_status`, `mip_gap`。

对 CVaR 风险厌恶系数 λ 候选集合（`0.0, 0.5, 1.0, 2.0, 4.0`）分别求解 K=6 的 `cvar_robust` MILP，再用 **2022–2023 验证期各气象分型出现频率** `p_val` 评估选中站点集合的服务损失（`L_s = 1 - G_s`，`G_s` 为情景 `s` 下的加权服务覆盖率）：

| 列名 | 单位/类型 | 含义 |
| --- | --- | --- |
| `lambda` | 无量纲 | 复合目标 `E[G] - lambda * CVaR_alpha(L)` 中的风险厌恶权重（`lambda=0` 时以极小正数 `1e-9` 保持数值稳定） |
| `val_expected_loss` | 服务损失比例 0–1 | 按验证期分型频率加权的期望服务损失 `Σ_s p_val(s) * L_s`（越小越好） |
| `val_CVaR25_loss`（当前快照列名） | 服务损失比例 0–1 | 验证期服务损失的尾部条件均值估计（与 `val_CVaR20_loss` 一样都属于 CVaR 尾部损失列，对应 `run_siting_stage.py` 中的 `alpha = 0.25` 计算：按验证分型权重从最大损失往下累计概率至 `alpha`，再加权求和并除以 `alpha`）。本包当前 `data/weather_regimes/lambda_validation_table.csv` 实际列名为 `val_CVaR25_loss`；若复核早期生成文件看到 `val_CVaR20_loss` 表头，属同一位置的历史命名差异，请以文件实际表头为准 |
| `n_sites` | 个 | 选中开设站点数（本阶段 K=6，均为 6） |
| `milp_status` | 字符串 | SciPy `scipy.optimize.milp` 求解状态标签（如 `optimal`） |
| `mip_gap` | 比例 | MILP 求解相对最优间隙（0 表示已证明最优） |

---

## 5. `data/geo/`：`wuhan_main_case.json` 与 `wuhan_validation_case.json`

两个 JSON 顶层结构相同，仅有 `meta`（元数据与规则说明）和 `features`（地理要素）两个键。坐标同时给出经纬度（EPSG:4326 / WGS84）与局部米制投影坐标（`proj4 = "+proj=tmerc +lat_0=30.58 +lon_0=114.3 +datum=WGS84 +units=m +no_defs"`）。

### 5.1 `meta` 主要字段
| 键 | 含义 |
| --- | --- |
| `case_name`, `case_role` | 片区中文名与角色（`main`：武昌滨江—沙湖片区；`validation`：东湖—光谷核心片区） |
| `selection_reason` | 片区选择依据说明（下垫面对比、建筑规模区间 400–2500 栋等） |
| `bbox` / `bbox_wsen` / `initial_bbox_wsen` / `download_bbox_wsen` | 研究框（EPSG:4326；`bbox_wsen` 顺序为 `[west, south, east, north]`）；`download_bbox_wsen` 为 Overpass 下载外扩框 |
| `bbox_area_km2` | 研究框面积（km²） |
| `crs_geographic`, `crs_projected`, `proj4`, `origin_lonlat` | 地理/投影坐标系说明、proj4 字符串与投影参考中心经纬度 `[114.3, 30.58]` |
| `z_ground_ref` | 局部地面标高基准，统一假设为 `0.0` m（平底局部地形，无 DEM 起伏） |
| `terrain_and_altitude_assumption`, `height_rules` | 高度基准/AGL 定义及三类建筑高度来源换算规则全文 |
| `water_handling`, `study_feature_rule`, `simplify_tolerance_m` | 水体裁剪/合并规则、研究要素筛选规则与轮廓简化容差（米） |
| `population_identity`, `population_weight_explanation` | 明确标识 `synthetic_weight_from_buildings` 及合成权重生成说明 |
| `candidate_rules`, `demand_grid_rules` | 候选屋顶筛选规则、100 m 需求网格规则与权重公式 |
| `osm_attribution`, `osm_license` | `© OpenStreetMap contributors` 与 ODbL 1.0 许可声明 |
| `overpass_endpoint_used`, `overpass_queries_and_downloads`, `generated_at`, `random_seed` | Overpass 接口、原始查询/下载溯源记录、生成时间（UTC+8 ISO）与随机种子（42） |
| `features_schema` | 对 `features` 四类要素字段的机读字符串说明 |
| `stats` | 构建统计：`buildings_count_study`（主 565、验证 1078）、`height_source_counts` 与 `height_source_pct`、`fallback_height_m`（主 21、验证 18）、`height_m_stats`、水体面积与占比 `water_area_km2` / `water_fraction_pct`（主 35.22%、验证 15.71%）、`candidate_count`（50）、`demand_cell_count`（主 635、验证 833）等 |

### 5.2 `features` 四类要素逐字段说明
1. **`buildings`**（list of dict，主 565 个、验证 1,078 个）：
   - `id`：内部建筑编号（如 `B0001`）；`osm_way_id`：OSM way 原始整数 ID。
   - `ring_m`：建筑外轮廓闭合多边形米制坐标列表 `[[x_m, y_m], ...]`（首尾点相同；局部 `proj4` 米制坐标，几何已按容差简化）。
   - `area_m2`：建筑基底面积（m²）。
   - `height_m`：建筑高度（m，相对局部地面 `z_ground_ref=0`）；屋顶标高即取该值。
   - `height_source`：高度来源，取值 `osm_height_tag` / `levels_estimated` / `fallback_assumed`（含义与精确比例见 `ODbL_LICENSE_NOTICE.md`）。
   - `building_type`：OSM `building` 标签值（如 `apartments`, `residential`, `yes`, `commercial`, `university` 等）。
   - `centroid_lon`, `centroid_lat`：轮廓重心经纬度（°，EPSG:4326）。
2. **`water_polygons`**（list of rings）：水体合并裁剪后的外环多边形列表，每个元素为米制闭合点串 `[[x_m, y_m], ...]`（局部投影坐标；孔洞在几何差集中处理，`meta.stats` 另记录孔洞数与面积）。用于跨水长度占比计算与需求格剔除。
3. **`candidates`**（候选屋顶起降点，各 50 个）：
   - `id`：候选点 ID（供选址变量与航线配对引用）；`building_id`：所属建筑 `id`。
   - `lon`, `lat`：候选点经纬度（°）。
   - `x_m`, `y_m`：候选点局部平面坐标（m）。
   - `z_roof_m`：屋顶标高（m，相对局部地面基准 = 建筑 `height_m`，**不是 AGL 余度**）。
   - `area_m2`：屋顶面积参考值（m²）；`height_source`：所属建筑高度来源；`roof_clearance_m`：屋顶净空/退让参考参数（m）。
4. **`demand_cells`**（100 m 需求网格，主 635 个、验证 833 个）：
   - `id`：需求格编号（如 `D0001`）；`lon`, `lat`：格中心经纬度（°）。
   - `x_m`, `y_m`：格中心平面坐标（m）；格几何在平台接口中表示为中心 ±50 m 的正方形。
   - `weight`：合成需求权重（无量纲，均值归一化约为 1.0，非真实人口或订单；见 `ODbL_LICENSE_NOTICE.md`）。
   - `building_footprint_m2`：该 100 m 格内非水体建筑基底面积合计（m²）。

---

## 6. `data/routes/` 与航线缓存文件
- `route_library_summary.json`：顶层 `main`、`validation` 两个字典，每个含：
  - `case_name`（片区中文名）、`candidates_n`（候选点数量，50/50）、`receivers_n`（匹配接收点数量：主 300、验证 451）；
  - `demand_cells_total`（原始需求格总数：主 635、验证 833，对应 `len(bundle['cells_raw'])`）、`demand_cells_matched_receiver`（成功匹配屋顶接收点的需求格数：主 494、验证 625）、`matched_demand_weight_frac`（匹配需求格占全部原始需求权重之和的比例：主 0.98017、验证 0.9698）；
  - `bbox_metric`（局部米制包围盒 `[xmin, ymin, xmax, ymax]`）、`proj4`（投影字符串）；
  - `route_pairs_total`（候选×匹配接收点对数：主 15,000、验证 22,550）、`empty_route_pairs`（无可行航线对数：主 650、验证 1774）、`mean_route_options_per_pair`（平均每对选项数）、`route_precompute_wall_s`（预计算墙钟耗时 s）。
- `route_option_statistics.csv` 与 `route_option_statistics_summary.json`：长表列固定为 `case_role`（`main`/`validation`）、`record_type`（记录类别）、`variant`（变体名或 `ALL`）、`metric`（指标名，如 `horizontal_m_p50`、`climb_m_max`、`pairs_with_0_options` 等）、`value`（指标数值）、`unit`（单位）、`n_basis`（样本基数：航线选项条数或配对数）。完整 `metric` 清单与含义见 `routes/README_routes.md`。
- Release zip 中 `route_libraries/route_lib_*.pkl`：结构见 `routes/README_routes.md`（`lib` 字典键为 `(site_id, receiver_id)`，值含 `variant, z_c, poly_xy, horizontal_m, climb_m, descent_m, pop_proxy, over_water_frac` 的列表）。

---

## 7. 原始 NOAA ISD 下载 CSV（脚本拉取，不在 git `data/` 中）关键字段
运行 `fetch_metar_10y.py` 得到的原始分卷 CSV（如 `noaa_isd_2016_2017.csv`）除大量 ISD 附加段列外，解析流程只依赖以下列：
- `STATION`：站点编号（整数或字符串形式的本站号 `57494099999`）。
- `DATE`：报文观测日期时间（ISO 8601 UTC 字符串，如 `2016-01-01T00:00:00`），脚本用 `pd.to_datetime(..., utc=True)` 解析。
- `REPORT_TYPE`：ISD 报告类型代码（筛选 `.astype(str).str.startswith('FM-15')` 的常规 METAR）。
- `REM`：原始电码文本（`METAR ZHHH ...=` 或 `METAR ... RMK ...` 字符串），`parse_metar_robust` 与 `BECMG` 趋势段解析均针对此字段。
- `NAME`、`LATITUDE`、`LONGITUDE`、`ELEVATION`：站点名与经纬度/高程元数据（仅用于核实站点身份，不逐时参与匹配）。

## 8. `results_reference/` 参考结果文件补充说明
- `results_reference/siting/lambda_validation_table.csv`：与 `data/weather_regimes/lambda_validation_table.csv` 同源的选址 λ 参考快照。
- `results_reference/siting/siting_stage_done.json`：`run_siting_stage.py` 完成标记，键包括 `done`、`best_lambda`、`K6_sites`（模型标签 `M_static`/`M_mean`/`M_robust` 等到选中候选点 ID 列表的字典）、`union_sites_n`（各模型并集站点数）、`wall_s_siting_stage`（耗时秒）。
- `results_reference/siting/siting_scenario_matrices_train.npz`：NumPy 压缩矩阵包（`numpy.load` 读取）：`A`（各情景各需求簇从各站点出发的服务可达系数，0–1）、`T`（对应送达时间，秒，不可达处以 `2*SLA_S` 填充）、`A_calm`、`T_calm`（静风基准）、`w_dem`（需求簇归一化权重）、`p_train`（训练期各气象分型概率）。
- `results_reference/prepos_metrics.json`：结构见 `results_reference/README.md`。
