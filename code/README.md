# 代码目录说明

- `met_ext/`：论文气象保障扩展层源码（原样复制自项目 `met_ext/*.py`，未改动底座逻辑；不含课程底座 `lowair` 本身）。
- `scripts/`：数据下载、METAR 解析与严格因果对齐、航线库预计算、选址阶段正式脚本。
  - 相比原项目脚本，暂存副本仅做了以下**可移植性清理**（不改变核心算法公式）：
    1. 所有硬编码 Windows 绝对路径替换为基于环境变量 `METSIM_ROOT` 的仓库根解析（默认取 `Path(__file__).resolve().parents[2]`，即 `code/scripts/<file>.py` 上溯两级到仓库根）。
    2. 删除原脚本末尾依赖未公开旧版（v1）本地交叉核对文件的断言块，以及 `fetch_metar_10y.py` 尾部对外部 v1 解析器的动态导入；现在 `fetch_metar_10y.py` 只负责下载原始 NOAA CSV，解析统一由 `parse_metar_10y.py`（非因果参考表）和 `build_causal_metar.py`（严格因果表）完成。
    3. 新增 `LOWAIR_SRC` 环境变量支持：若设置，`sys.path` 会加入该目录以定位外部 `lowair` 包；同时将本仓库 `code/` 加入 `sys.path` 以便 `import met_ext`。
    4. 输出默认写入公开仓库布局：`data/era5/`、`data/metar/`；原始 NOAA 大 CSV 默认写到 gitignored 的 `raw_downloads/noaa_isd/`（可用 `METSIM_NOAA_RAW_DIR` 覆盖）。
    5. `run_siting_stage.py` 首次运行会把 `data/era5/` 与 `data/metar/` 中两份输入 CSV 复制到本地 gitignored 的 `met_data/` 下，使**未改动的** `met_ext.weather_loader`（其内部固定读取 `<root>/met_data/...`）可直接工作；航线缓存优先读 `met_data/routes/`，若缺失且存在 `route_libraries/route_lib_*.pkl` 则自动复制过来。
- `geo_pipeline/`：OSM 建筑与水体数据获取、清洗与地理 JSON 构建脚本（详见 `geo_pipeline/README.md`）。

## 关于 `met_ext` 中目录约定的补充说明
为保持 `met_ext` 原样，`weather_loader.py` 与 `experiment_harness.py` 内保留原工作区的相对路径习惯：
- `load_merged_weather(base_dir)` 读取 `<base_dir>/met_data/era5_2016_2025_hourly.csv` 和 `<base_dir>/met_data/metar_sim_causal_2016_2025_hourly.csv`。
- `experiment_harness.load_case_context(base_dir, role)` 读取 `<base_dir>/work/B_wuhan_geo/output/wuhan_<role>_case.json`（并缓存到 `<base_dir>/work/_cache_bundle_<role>.pkl`）以及 `<base_dir>/met_data/routes/` 下的航线缓存。

若要在公开仓库根目录直接调用这些原样模块，可一次性准备如下本地运行时映射（脚本不会联网，也不会改动 `data/` 原始文件）：

```python
from pathlib import Path
import shutil

root = Path(".")  # 仓库根目录
geo_out = root / "work" / "B_wuhan_geo" / "output"
geo_out.mkdir(parents=True, exist_ok=True)
for name in ["wuhan_main_case.json", "wuhan_validation_case.json"]:
    dst = geo_out / name
    if not dst.exists():
        shutil.copy2(root / "data" / "geo" / name, dst)

(root / "met_data" / "routes").mkdir(parents=True, exist_ok=True)
for sub, fn in [("era5", "era5_2016_2025_hourly.csv"), ("metar", "metar_sim_causal_2016_2025_hourly.csv")]:
    dst = root / "met_data" / fn
    if not dst.exists():
        shutil.copy2(root / "data" / sub / fn, dst)
# 若已从 Release zip 获得 route_libraries/route_lib_*.pkl，也复制到 met_data/routes/
```

上述 `work/` 与 `met_data/` 均已列入 `.gitignore`。

## 补充模块说明（打包时同步的 `met_ext` 增量文件）
- `weather_loader.py` 还提供 **`interpolate_w_arrays(w, factor=6)`** 函数：将小时气象数组按小时中心约定插值到 10 分钟子区间（风向用 sin/cos 单位向量做圆周插值，天气相态标志按 ≥0.5 阈值插值，`metar_age_min` 缺测先映射为 9999 min 保持陈旧状态，云底高 NaN 通过最近有效掩码保留缺失语义）。动态子小时仿真（如 10 min 风场更新）可通过它扩展 `to_w_arrays` 的输出。
- `exp_worker.py`：多进程实验 worker（顶层仅用标准库，任务运行时才导入 `lowair` 与 `met_ext`）。它为原项目本地多进程跑批编写，内部 `_setup_sys_paths(base_str)` 会向 `sys.path` 插入 `BASE/met_deps`、`BASE/platform_src/src` 与 `BASE`，并在 `results/` 读取预计算的模型/方案缓存。在公开仓库环境中，若只研究代码逻辑可直接阅读其任务分发函数（`run_job` 等）；若要运行，请按原工作区目录映射准备 `work/`、`met_data/`、`results/` 并配置 `LOWAIR_SRC`/`PYTHONPATH` 替代原 `platform_src/src` 路径（或在外层包装 `init_worker`）。本仓库保持 `met_ext` 原样，不修改上述内部约定。
