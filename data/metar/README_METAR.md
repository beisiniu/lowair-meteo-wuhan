# NOAA METAR 严格因果逐小时匹配表说明（武汉天河站，2016–2025）

## 文件与规模
- 文件：`metar_sim_causal_2016_2025_hourly.csv`（UTF-8）
- 数据行数：**87,672 行**（加表头共 87,673 行）；列数：**23 列**
- 时间范围：`2016-01-01 00:00:00` 至 `2025-12-31 23:00:00`，与 ERA5 表逐小时对齐（`time` 一对一）。
- 匹配缺失小时数（6 h 内无任何可用历史报文）：**3,539 小时，占 4.04%**；这些行 `metar_age_min` 为 **NaN**（空字段），同时所有匹配得到的报文观测字段也为 NaN。非缺失行 `metar_age_min` 范围为 **0–360 min**。

## 数据来源与真实站点标识
- 来源：**NOAA National Centers for Environmental Information (NCEI)**，**Integrated Surface Database (ISD)**，数据集 API 名 `global-hourly`。
- 下载端点：`https://www.ncei.noaa.gov/access/services/data/v1`（参数 `dataset=global-hourly&stations=57494099999&format=csv&includeStationName=true`）。
- **站点标识（核实自 `scripts/fetch_metar_10y.py` 及原始 CSV 字段）**：
  - ISD 完整站号（`STATION` 列）：**`57494099999`**
  - **USAF 站号：`574940`**；**WBAN 站号：`99999`**
  - NOAA CSV 站名（`NAME`）：`TIANHE, CH`（武汉天河机场站）
  - NOAA CSV 元数据经纬度与高程：`LATITUDE = 30.783758`（°N）、`LONGITUDE = 114.2081`（°E）、`ELEVATION = 34.44`（m）
- 原始 NOAA CSV 分卷说明：下载脚本按两年一段拉取 5 个 CSV（`noaa_isd_2016_2017.csv` … `noaa_isd_2024_2025.csv`），单个约 10.3–13.5 MB，合计约 58 MB。为保持 git 仓库精简且避免重复存储原始观测，**原始 NOAA CSV 不放入本仓库 `data/` 目录**，统一由 `code/scripts/fetch_metar_10y.py` 下载到仓库本地 `raw_downloads/noaa_isd/`（可用环境变量 `METSIM_NOAA_RAW_DIR` 修改）。

## 严格因果匹配规则（代码核实）
对应脚本 `code/scripts/build_causal_metar.py`（底层报文解析复用 `code/scripts/parse_metar_10y.py` 中的 `parse_metar_robust`）：

1. 读取 5 个原始 ISD CSV，筛选 `REPORT_TYPE` 以 **`FM-15`** 开头的常规 METAR 报文行（排除 SPECI 特选报等非 FM-15 行；解析函数本身也能从 `REM` 备注文本中识别 `METAR `/`SPECI ` 子串）。
2. **时区换算**：NOAA `DATE` 字段为 UTC 时间。代码执行：
   `met['dt_bj'] = pd.to_datetime(met['DATE'], utc=True).dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)`
   即先按 UTC 解析，再转换为 **北京时间 Asia/Shanghai（UTC+8）**，最后去掉时区标签存为 naive 本地时间 `dt_bj`。按 `dt_bj` 升序排序并对同一 `dt_bj` 去重（`drop_duplicates` 保留首条）。
3. 构造北京时间整点网格 `time`（2016-01-01 00:00 至 2025-12-31 23:00，freq=`h`）。
4. 使用 `pandas.merge_asof(hours_df, pdf.sort_values('dt_bj'), left_on='time', right_on='dt_bj', direction='backward', tolerance=pd.Timedelta('6h'))`：
   - `direction='backward'` 保证只匹配 **报文时间 `dt_bj` ≤ 当前整点 `time`** 的报文（绝不使用未来报文）；
   - `tolerance=6h` 保证报文距当前整点不超过 6 小时（360 min）；
   - 若 6 h 内没有历史报文（例如数据集起始的 2016-01-01 00:00–07:00 共 8 小时），匹配结果为 NaN，`metar_age_min` 也为 **NaN**。
5. `metar_age_min = (time - dt_bj)` 的分钟数（非负，代表报文“年龄”），`report_time_bj` 为匹配报文的北京时间字符串。经核验，本表中 `dt_bj` 与 `report_time_bj` 在所有非空行完全一致。

## 列含义（全部 23 列，顺序与 CSV 表头一致）
所有列的详细缺失统计亦见 `../data_dictionary.md`。约定：对**已匹配**报文，天气现象 0/1 标志中的 `0` 表示报文主天气组未出现该现象；对**未匹配**小时，这些标志列为 NaN 而非 0。

| 列名 | 单位/类型 | 含义 | 缺失情况与约定 |
| --- | --- | --- | --- |
| `time` | 北京时间字符串 | 当前仿真整点时刻（UTC+8，无时区后缀），`YYYY-MM-DD HH:MM:SS` | 0 缺失 |
| `dt_bj` | 北京时间字符串 | 匹配报文的观测/报文时间（NOAA `DATE` 由 UTC 转 UTC+8），与 `report_time_bj` 相同 | 未匹配时 NaN（3,539 行） |
| `trend_fzra_in_becmg` | 0/1 | 趋势组冻结降水标志：在原始备注 `REM` 的 `BECMG` 到 `NOSIG`/`TEMPO`/`PROB`/`=`/`RMK` 之间的片段中出现 `FZRA` 或 `FZDZ` 则为 1，否则 0 | 未匹配时 NaN |
| `vis_m` | m | 主导能见度：`CAVOK` 或 `9999` 记为 `10000.0`，4 位数字能见度转为整数米；仅在报文主段（`BECMG`/`TEMPO`/`NOSIG`/`PROB`/`RMK` 之前）解析 | 未匹配时 NaN |
| `t_c` | °C | 气温（METAR 温度组 `Mxx` 负温解析），优先用于地表温度（缺失时由 `risk_rules` 回退 ERA5 `t2m`） | 未匹配时 NaN |
| `td_c` | °C | 露点温度（`/xx` 项，`//` 或缺失则为 NaN） | 未匹配或报文缺露点时 NaN |
| `wind_dir_deg` | °（来向） | 风向，0–360°；`VRB`（风向不定）编码为 NaN（风速仍保留） | 未匹配或为 `VRB` 时 NaN（15,520 行，其中 11,981 行为已匹配但 `VRB`） |
| `wind_spd_ms` | m/s | 平均风速：原始 `MPS`×1、`KT`×0.514444、`KMH`÷3.6（代码亦兼容 `Pxx` 超风速编码） | 未匹配时 NaN |
| `gust_ms` | m/s | 阵风风速（风组 `Gxx` 解析，换算同上） | 报文无阵风项或未匹配时 NaN（87,131 行，正常稀疏字段） |
| `fzra_cur` | 0/1 | 当前冻雨 `FZRA`（含强度/修饰符组合的 `WX_RE` 词元包含 `FZRA`） | 未匹配时 NaN |
| `fzdz_cur` | 0/1 | 当前冻毛毛雨 `FZDZ` | 未匹配时 NaN |
| `pl_cur` | 0/1 | 当前冰粒 `PL`（匹配到的当前天气词元中含 `PL`） | 未匹配时 NaN |
| `sn_cur` | 0/1 | 当前降雪 `SN` | 未匹配时 NaN |
| `ra_cur` | 0/1 | 当前普通降雨 `RA`（代码规则：当前天气词元含 `RA` 且不含 `FZRA` 时记为 1） | 未匹配时 NaN |
| `ts_cur` | 0/1 | 当前雷暴 `TS` | 未匹配时 NaN |
| `fg_cur` | 0/1 | 当前雾 `FG`（由 `WX_RE` 匹配且核心现象含 `FG` 的词元判定） | 未匹配时 NaN |
| `br_cur` | 0/1 | 当前轻雾 `BR`：脚本最后用精确词元判断 `int('BR' in wx_tokens_all.split())`（注意 `-BR` 等带符号词元不计入该精确 `BR` 重算） | 未匹配时 NaN |
| `re_fzra` | 0/1 | 最近/再冻结降水标志：以 `RE` 开头且匹配天气词法并含 `FZRA` 或 `FZDZ`（如 `REFZRA`） | 未匹配时 NaN |
| `cloud_min_agl_m` | m AGL | 所有云组（`FEW`/`SCT`/`BKN`/`OVC`，编码三位数×100 ft×0.3048 换算为米）中的**最低云底真高**（相对地面 AGL） | 无云组/`CAVOK`/`NSC` 或未匹配时 NaN（60,186 行） |
| `cloud_bkn_agl_m` | m AGL | 仅 `BKN`/`OVC` 云组中的**最低多云/阴天云底高**（m AGL），用于云底余度风险判据 | 无 `BKN`/`OVC` 或未匹配时 NaN（74,960 行） |
| `wx_tokens_all` | 字符串 | 主天气段解析出的全部天气现象词元（空格连接，保留 `WX_RE` 词法） | 无天气现象词元时为空字符串（pandas 默认 `read_csv` 将空串读为 NaN，共 61,016 行） |
| `metar_age_min` | min | 报文年龄 `(time - dt_bj)` 分钟数（0–360）；仿真新鲜度门控核心变量 | 6 h 内无报文时 NaN（3,539 行；`met_ext.weather_loader` 会把 NaN 替换为 `9999.0`） |
| `report_time_bj` | 北京时间字符串 | 匹配报文时间字符串（本文件中与 `dt_bj` 一致） | 未匹配时 NaN |

## 附：非因果参考表（不在本目录默认分发，由脚本生成）
`code/scripts/parse_metar_10y.py` 会额外生成 `metar_2016_2025_hourly.csv`（及年度覆盖率 JSON `metar_10y_coverage_by_year.json`）。该参考表使用 `merge_asof(..., direction='nearest', tolerance=120min)` 匹配**时间上最近**的报文，可能使用当前整点之后发布的报文，因此**只能用于非因果描述统计/交叉核对，严禁用于因果仿真与在线决策**。列包含 `wind_dir_deg, wind_spd_ms` 与上述气象列（不含 `trend_fzra_in_becmg`，`metar_age_min` 取绝对差值，另有 `report_time_bj`）。

## 许可与使用
- NOAA NCEI ISD 数据属于美国政府作品（public domain），可自由使用、复制与再分发，无版权限制；建议遵守 NOAA 数据引用规范，注明来源为 **NOAA National Centers for Environmental Information (NCEI), Integrated Surface Database (ISD)**，并说明本仓库做了 FM-15 筛选、UTC→北京时间换算、自研文本解析及严格因果整点对齐等处理。
- NOAA 及 NCEI 不对本仓库基于原始报文解析得到的衍生指标背书。
