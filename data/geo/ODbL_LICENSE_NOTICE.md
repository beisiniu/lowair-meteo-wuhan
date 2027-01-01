# OpenStreetMap 数据许可与署名声明（ODbL 1.0）及衍生字段诚实性说明

## 1. 版权归属与许可
本目录中的 `wuhan_main_case.json` 与 `wuhan_validation_case.json` 含有从 **OpenStreetMap (OSM)** 提取的建筑轮廓（`building` ways）、水体多边形（`natural=water` ways/relations）、道路/空间约束筛选所衍生的 2.5D 几何与空间统计结果，属于 OpenStreetMap 的**衍生数据库（Derivative Database）**。

- **版权署名**：**© OpenStreetMap contributors**
- **许可协议**：**Open Database License (ODbL) 1.0**
  - 协议正文：`https://opendatacommons.org/licenses/odbl/1.0/`
  - 协议总览：`https://opendatacommons.org/licenses/odbl/`
  - ODbL 条款中署名与版权说明见 OpenStreetMap 版权页：`https://www.openstreetmap.org/copyright`
- **必须履行的义务**：
  1. **署名（Attribution）**：在公开展示、分析产品或再分发中显著注明 `© OpenStreetMap contributors` 并指明数据依 ODbL 1.0 提供。
  2. **相同方式共享（Share-Alike）**：若向公众公开使用本衍生数据库，或分发由其衍生的适配数据库（Adapted Database），必须依据 **ODbL 1.0**（或 ODbL 允许的兼容许可）提供该衍生数据库，不得施加与 ODbL 冲突的限制。
  3. **修改说明与出处保留**：若对数据作出修改或与其他数据组合，应清楚说明；不得移除 JSON `meta` 中原有的 `osm_attribution`、`osm_license`、`overpass_queries_and_downloads` 等出处元数据。
  4. 本仓库根目录 `LICENSE` 中的 MIT 许可**仅适用于代码**，不改变上述 OSM 衍生数据的 ODbL 1.0 义务。基于本目录 OSM 几何计算的航线几何缓存（Release 数据包中的 `route_libraries/*.pkl`）若构成 ODbL 意义上的衍生数据库，同样应遵守 ODbL 1.0 的署名与相同方式共享要求。

## 2. 地理范围与坐标系
- 数据来源接口：Overpass API（`https://overpass-api.de/api/interpreter`），Overpass 查询记录保存在各 JSON 的 `meta.overpass_queries_and_downloads` 与 `meta.overpass_endpoint_used`。
- 主片区（`case_role = main`）：**武昌滨江—沙湖片区**；研究范围框 `bbox_wsen = [114.295, 30.555, 114.325, 30.585]`（EPSG:4326，西、南、东、北）。跨“长江—武昌滨江建成区—沙湖/内沙湖”下垫面。
- 验证片区（`case_role = validation`）：**东湖—光谷核心片区**；研究范围框 `bbox_wsen = [114.378, 30.51, 114.408, 30.54]`（EPSG:4326），用于跨片区参数迁移与空间异质性验证。
- 平面投影：局部横轴墨卡托投影 `proj4 = "+proj=tmerc +lat_0=30.58 +lon_0=114.3 +datum=WGS84 +units=m +no_defs"`；`x_m, y_m` 及 `ring_m` 均为该投影下的米制平面坐标（中心经线 114.3°E、基准纬线 30.58°N 附近为平面原点）。

## 3. `height_source` 的真实含义与统计（重要诚实性声明）
**本数据的高度场是“基于 OSM 轮廓与少量高度/层数标签加透明缺省规则的 2.5D 教学高度场”，不是实测三维建筑高度场，也不能称为实测三维风场边界。** 研究区内统一采用平底局部地形假设：地面标高基准 `z_ground_ref = 0 m`（无 DEM 地形起伏），屋顶标高 `z_roof_m = height_m`（相对局部地面基准）。

每个建筑的 `height_source` 取值含义（规则全文亦见 JSON `meta.height_rules`）：

| `height_source` 取值 | 含义 | 主片区栋数（占比） | 验证片区栋数（占比） |
| --- | --- | --- | --- |
| `osm_height_tag` | OSM 建筑存在合法 `height` 数值标签（如 `'25 m'`、`'30'`，合法范围 2–600 m），直接取标签米数 | 6 / 565（1.06%） | 1 / 1078（0.09%） |
| `levels_estimated` | 无合法 `height` 但有合法 `building:levels`：按教学层高换算（住宅类 3.0 m/层；商业、办公、零售、公共类 3.6 m/层） | 65 / 565（11.50%） | 17 / 1078（1.58%） |
| **`fallback_assumed`** | 既无 `height` 又无 `building:levels`：**统一取本片区有高度/层数依据建筑高度中位数的四舍五入整数值**（主片区 **21 m**，验证片区 **18 m**） | **494 / 565（87.43%）** | **1,060 / 1,078（98.33%）** |
| 合计 | — | **565（100%）** | **1,078（100%）** |

- **绝大多数建筑（87.43% 与 98.33%）的高度是缺省假设值 `fallback_assumed`**，仅少数建筑来自 OSM 显式 `height` 或 `building:levels` 标签。
- 候选起降屋顶 `candidates` 也继承所属建筑的 `height_source`（`z_roof_m` 为相对局部地面基准的屋顶标高；论文飞行高度 50–300 m 指相对局部地面的真高 AGL，屋顶净高需另减 `z_roof_m` 并加安全裕度）。

## 4. `demand_cells` 权重不是真实人口或订单
- `features.demand_cells` 的 `weight` 是**建筑面积衍生的合成相对权重**（`meta.population_identity = "synthetic_weight_from_buildings"`），**绝不是真实人口普查数据、医院分布或真实物流订单量**。
- 生成规则（`meta.demand_grid_rules`）：在局部米制坐标系对齐 100 m 网格（网格中心位于研究框内且不在水体合并多边形内），
  `raw_w = (cell_building_footprint_m2 + 0.05 * mean_cell_building_footprint) * U(0.8, 1.2)`（固定随机种子 `np.random.default_rng(42)`），随后做均值归一化 `weight = raw_w / mean(raw_w)`，使所有网格权重均值约为 1.0（主片区 635 格，权重和 ≈635；验证片区 833 格，权重和 ≈833）。
- 统计结果中 50 m 走廊 `pop_proxy` 等暴露代理指标均由上述合成权重推导，仅用于相对比较不同方案，不能解释为真实人口暴露人数。
