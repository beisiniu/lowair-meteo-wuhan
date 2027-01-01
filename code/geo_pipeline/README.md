# OSM 地理数据获取与清洗流水线说明（`code/geo_pipeline/`）

## 用途
本目录脚本用于从 **OpenStreetMap（Overpass API）** 获取武汉两个研究片区（主片区：武昌滨江—沙湖；验证片区：东湖—光谷核心）的建筑轮廓与水体几何，清洗、投影并生成论文所用的 2.5D 地理输入文件：
- `wuhan_main_case.json`
- `wuhan_validation_case.json`
以及候选点、100 m 需求网格、合成需求权重、建筑高度来源标记与统计图。

## 文件清单
- `02_fetch_buildings.py`（原项目 `work/B_wuhan_geo/02_fetch_buildings.py`）：
  - 用途：按两个最终研究框（`BBOX_C1 = (114.295, 30.555, 114.325, 30.585)`、`BBOX_C2 = (114.378, 30.510, 114.408, 30.540)`，顺序为西、南、东、北）向 Overpass 查询 `way["building"]` 建筑轮廓（`out body; >; out skel qt;`），缓存原始响应 JSON（`buildings_c1.json`、`buildings_c2.json`），解析闭合多边形、预估算建筑高度（`parse_height_tag`、`parse_levels`、层高规则 `floor_height_for_type`）并输出初步建筑/水体统计。
  - 运行前会自动调用 `geo_overpass_common.ensure_water_probes()` 补齐水体原始响应（`water_probe_c1.json`、`water_probe_c2.json`）。
- `03_build_dataset.py`（原项目 `work/B_wuhan_geo/03_build_dataset.py`）：
  - 用途：**完全离线**（仅 `json.loads` 读取已缓存原始 JSON，不访问网络），将建筑与水体经纬度经 `pyproj` 投影到局部横轴墨卡托坐标系（`PROJ4` 见下）；过滤重心落在研究框外的建筑；合并去重水体并裁剪至研究框；按统一规则计算最终 `height_source`（`osm_height_tag` / `levels_estimated` / `fallback_assumed`，缺省值取本片区有依据高度中位数取整）；对轮廓做约 2 m 简化；筛选屋顶面积/尺寸合格的候选起降点；生成避开水体的 100 m 需求网格及合成权重；写出正式 JSON、统计汇总与 matplotlib 片区地图 PNG。
- `geo_overpass_common.py`（为公开仓库编写的自包含辅助模块）：
  - 原项目的 `02`/`03` 通过 `import_module("01_probe_water")` 复用其中的 Overpass 请求、限流与水体多边形拼接/投影函数，并共用其 `RAW_DIR`、`OUT_DIR` 等目录常量。原 `01_probe_water.py` 属于一次性水体探测脚本（且带有本地代理回退配置），按公开仓库“不包含一次性探测脚本”的要求未予复制。
  - `geo_overpass_common.py` 提供与 `02`/`03` 完全兼容的接口：`RAW_DIR`、`OUT_DIR`、`TO_M`、`TO_LL`、`PROJ4`、`ORIGIN_LONLAT`、`MAX_TOTAL_HTTP`、`load_log`、`save_log`、`now_iso`、`post_overpass`、`parse_water_features`、`project_geom`、`ensure_water_probes`。它**不使用任何代理设置**（`session.trust_env = False`），内置 ≥5 s 礼貌请求间隔与可配置的 HTTP 请求预算，并保留了原有的线段缝合 `_stitch_segments`、水体 way/relation 解析 `parse_water_features` 与投影 `project_geom` 函数。

## 运行方法与路径配置
依赖：`numpy`、`shapely>=2.0`、`pyproj`、`requests`、`matplotlib`（无需 `lowair`）。

默认所有中间文件和重新生成的结果写到本地工作目录 `geo_work/`（已列入 `.gitignore`），**不会覆盖** `data/geo/` 中随仓库发布的参考 JSON：

```bash
# 在仓库根目录执行（Python 3.14）
python code/geo_pipeline/geo_overpass_common.py   # 可选：预下载两份水体原始 JSON
python code/geo_pipeline/02_fetch_buildings.py    # 下载建筑并生成 raw/buildings_c1,c2.json
python code/geo_pipeline/03_build_dataset.py      # 离线清洗并输出到 geo_work/output/
```

可用环境变量调整路径（均支持默认值，无需硬编码本机盘符）：
- `METSIM_ROOT`：仓库根目录（默认自动推断为 `code/geo_pipeline/` 上溯两级）。
- `METSIM_GEO_WORK_DIR`：地理流水线工作根目录（默认 `<仓库根>/geo_work`）。
- `METSIM_GEO_RAW_DIR`：原始 Overpass JSON 与请求日志目录（默认 `<METSIM_GEO_WORK_DIR>/raw`）。
- `METSIM_GEO_OUT_DIR`：生成的正式 JSON、统计与地图输出目录（默认 `<METSIM_GEO_WORK_DIR>/output`）。若希望重新生成后直接写入 `data/geo/`，可将该变量设为 `<仓库根>/data/geo`（注意这会覆盖发布副本，建议先备份对比）。
- `METSIM_OVERPASS_MAX_HTTP`：Overpass HTTP 请求次数预算上限（默认 32；一次完整下载水体+建筑通常约 4–8 次请求）。

## 注意事项
- Overpass 为公共服务，请遵守其使用政策，不要在短时间内高并发重跑；脚本已做镜像顺序回退与 ≥5 s 间隔限流。
- 建筑高度、需求权重均为教学模型设定，务必阅读 `data/geo/ODbL_LICENSE_NOTICE.md` 中的 `height_source` 统计（`fallback_assumed` 占 87.43% 与 98.33%）与合成需求权重声明。
- 使用或再分发输出 JSON（含重新生成的版本）时须标注 `© OpenStreetMap contributors` 并遵循 ODbL 1.0（相同方式共享）。
- `03_build_dataset.py` 绘图默认尝试 `Microsoft YaHei` / `SimHei` 中文字体；在没有这些字体的 Linux/macOS 环境上可能提示中文字体缺失警告，但不影响 JSON 数据生成（JSON 几何与统计不依赖 matplotlib）。
