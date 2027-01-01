# ERA5 逐小时再分析数据说明（武汉，2016–2025）

## 文件与规模
- 文件：`era5_2016_2025_hourly.csv`（UTF-8，无 BOM）
- 数据行数：**87,672 行**（另加 1 行表头，共 87,673 行文本）；列数：**13 列**
- 时间范围：`2016-01-01 00:00:00` 至 `2025-12-31 23:00:00`，逐小时连续无缺时
  - 跨度 = 10×365×24 + 3×24 = 87,600 + 72 = 87,672 小时（闰年 2016、2020、2024 各多 24 h）
- 缺失值：全部 13 列均为 **0 个缺失值**（已用 pandas 逐列核验）

## 来源与空间坐标
- 数据源：**ERA5 全球大气再分析**，通过 **Open-Meteo Archive API**（`https://archive-api.open-meteo.com/v1/archive`）获取，`models=era5`。
- 请求点位：`latitude=30.59, longitude=114.30`（武汉城区附近）；Open-Meteo/ERA5 网格匹配后返回网格坐标为 **`30.5°N, 114.25°E`**（ERA5 0.25° 规则网格），返回高程 `elevation = 28.0 m`。
- 下载脚本：仓库 `code/scripts/fetch_era5_10y.py`（分 2016–2020、2021–2025 两段请求合并，并保存原始 JSON 与 manifest 供溯源）。两段返回小时数分别为 43,848（2016–2020）和 43,824（2021–2025），合计 87,672。

## 时间基准（北京时间 UTC+8，已核对代码）
- 下载脚本 `code/scripts/fetch_era5_10y.py` 在请求参数中明确设置 `'timezone': 'Asia/Shanghai'`，随后直接用 `pd.DataFrame({'time': j['hourly']['time'], ...})` 保存 API 返回的 `time` 字符串。
- 因此 `time` 列是 **北京时间（Asia/Shanghai，UTC+8）的本地 ISO 时间字符串**（无时区后缀），**不是 UTC**。用 `pandas.read_csv(..., parse_dates=['time'])` 读入后为无时区（naive）时间戳，其墙钟含义为 UTC+8。
- 与气象观测对比时，METAR 表也统一换算到了同一北京时间基准（见 `../metar/README_METAR.md`）。

## 变量与单位表
下载时显式指定 `wind_speed_unit=ms`（m/s）、`precipitation_unit=mm`（mm）。

| 列名 | 单位 | 含义 |
| --- | --- | --- |
| `time` | ISO 8601 本地时间字符串 | 北京时间（UTC+8）整点时刻，`YYYY-MM-DD HH:MM:SS` |
| `wind_speed_10m` | m/s | 10 m 高度风速标量（在 `met_ext.weather_loader` 中重命名为 `u10`） |
| `wind_speed_80m` | m/s | 80 m 高度风速标量（重命名为 `u80`） |
| `wind_speed_120m` | m/s | 120 m 高度风速标量（重命名为 `u120`） |
| `wind_direction_10m` | °（度，0–360） | 10 m 风向，气象学“风的来向”（正北 0°，顺时针） |
| `wind_direction_80m` | °（度） | 80 m 风向（来向） |
| `wind_direction_120m` | °（度） | 120 m 风向（来向） |
| `wind_gusts_10m` | m/s | 10 m 阵风风速（重命名为 `gust10`） |
| `temperature_2m` | °C | 2 m 气温（重命名为 `t2m`） |
| `relative_humidity_2m` | % | 2 m 相对湿度 |
| `precipitation` | mm | 前一小时降水量（mm；在 1 h 步长下数值上等于 mm/h 强度均值，重命名为 `precip`） |
| `rain` | mm | 前一小时液态降雨量（mm，重命名为 `rain`） |
| `snowfall` | cm | 前一小时降雪量（cm，雪深当量，Open-Meteo 默认单位 cm） |

## 许可与署名要求
- **许可**：ERA5 数据按 **Creative Commons Attribution 4.0 International（CC BY 4.0）** 许可再分发（Open-Meteo 对其再分发的 ERA5 数据采用 CC BY 4.0 条款；本仓库按 CC BY 4.0 标注并提供署名）。CC BY 4.0 全文见 `https://creativecommons.org/licenses/by/4.0/`。
- **署名要求（重要）**：使用或再分发时必须保留对 **Copernicus Climate Change Service（哥白尼气候变化服务，C3S）** 的署名（ERA5 数据的制作/提供方），并注明数据经 **Open-Meteo** API 获取以及本仓库所做的整理（单位选择、CSV 合并）。
- **建议署名文本**：
  > ERA5 hourly reanalysis data provided by the Copernicus Climate Change Service (C3S), accessed via the Open-Meteo Archive API, redistributed under CC BY 4.0. Converted/merged to CSV without changing values.
- 注意：ERA5 及哥白尼计划的署名不代表 C3S、ECMWF 或 Open-Meteo 对本研究结果或结论的认可。

## 引用文献
若使用本数据，请引用 ERA5 标准文献：

Hersbach, H., Bell, B., Berrisford, P., Hirahara, S., Horányi, A., Muñoz-Sabater, J., et al. (2020). The ERA5 global reanalysis. *Quarterly Journal of the Royal Meteorological Society*, 146(730), 1999–2049. https://doi.org/10.1002/qj.3803

同时建议引用 Open-Meteo API（`https://open-meteo.com/`）。
