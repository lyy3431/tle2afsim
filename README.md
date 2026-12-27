# tle2afsim

把 **NORAD TLE 两行根数**转换成 **AFSIM** 可直接运行的卫星平台模型（`WSF_NORAD_SPACE_MOVER` / SGP4），并附带从 [Celestrak](https://celestrak.org/NORAD/elements/) 一键拉取全部分组、生成场景、用 `mission.exe` 验证的完整流水线。

零第三方依赖，只用 Python 标准库。

---

## 这个项目解决什么问题

AFSIM 里接 TLE 不能用 `WSF_SPACE_MOVER`（那是给经典轨道根数用的），必须用 **`WSF_NORAD_SPACE_MOVER`**，它走 SGP4/SDP4 传播，轨道数据以 `orbit ... end_orbit` 块内嵌 TLE 三行的形式给出，列格式必须严格 69 字符。手写几百颗星的平台定义不现实，官方文档提到的 `modify_tle_list.pl` 在部分发行版里也没随包。

本项目就是干这件事的：**TLE 文件 → 47 个可运行场景 → mission.exe 验证通过**。

---

## 快速开始

### 1. 拉一个分组并直接生成场景

```bash
python celestrak_tle.py --group GEO -o geo.tle --to-afsim afsim_geo
cd afsim_geo
"D:\psoft\afsim29\afsim-2.9.0\bin\mission.exe" mission.txt
```

### 2. 全量更新（拉取全部分组 + 生成场景 + mission 验证）

```bash
python update_celestrak_afsim.py
```

跑完会输出 `report/report.md`（逐分组明细表）和 `report/report.json`。

### 3. 用自己的 TLE 文件

```bash
python gen_tle_to_afsim.py my_sats.tle out_dir
cd out_dir && mission.exe mission.txt
```

---

## 脚本说明

| 脚本 | 作用 |
|---|---|
| `celestrak_tle.py` | 从 Celestrak 拉取最新 TLE。支持按分组 / 星表号 / 名称 / 自定义查询，可合并去重、备份、dry-run，可直接串联生成 AFSIM 场景 |
| `gen_tle_to_afsim.py` | TLE → AFSIM 卫星平台模型生成器（核心） |
| `update_celestrak_afsim.py` | 总控：全分组拉取 → 场景生成 → `mission.exe` 验证 → 出报告 |
| `omm_to_tle.py` | OMM(CSV) → 标准 69 列 TLE 合成器。星表号超过 5 位时自动用 Alpha-5 编码 |
| `check_afsim_vs_tle.py` | 交叉验证：拿 AFSIM 输出的经纬高和 TLE 根数独立比对 |
| `validate_omm_to_tle.py` | 验证 `omm_to_tle.py` 合成结果与 Celestrak 官方 TLE 是否逐字节一致 |

---

## 生成的场景长什么样

```
afsim/<group>/
├── mission.txt                  mission.exe 入口
├── platforms/
│   ├── sat_tle_base.txt         平台类型骨架 TLE_SAT
│   └── sats.txt                 每颗星一个 platform 实例（内嵌 TLE）
├── verify.txt                   位置输出校验块
├── mission_console.txt          mission.exe 控制台输出
└── output/mission.log           仿真日志
```

`platforms/sats.txt` 里每颗星形如：

```
platform SAT_08747_LES_9 TLE_SAT
   add mover WSF_NORAD_SPACE_MOVER
      update_interval 10 sec
      orbital_state
         orbit
0 LES 9
1 08747U 76023B   09006.26707867 -.00000061  00000-0  10000-3 0  2032
2 08747  10.7594 153.0585 0022401 318.0834 347.9083  1.00268499 65797
         end_orbit
      end_orbital_state
   end_mover
end_platform
```

运行方式：

```bash
cd afsim/<group>
mission.exe mission.txt
```

`mission.txt` 里已经写好 `start_date` / `start_time`（贴近该批 TLE 的历元），这是必须的 —— 否则 NORAD mover 算不出星历。

---

## 详细用法

### `celestrak_tle.py`

```bash
python celestrak_tle.py --list-groups                      # 实时抓官方页面，列出当前可用分组
python celestrak_tle.py --group GEO -o geo.tle             # 按分组拉
python celestrak_tle.py --catnr 25544,48274 -o my.tle      # 按 NORAD 星表号拉多颗
python celestrak_tle.py --name "BEIDOU" -o beidou.tle      # 按名称模糊查
python celestrak_tle.py --group GEO -o geo.tle --merge     # 与本地已有文件合并去重
python celestrak_tle.py --group GEO -o geo.tle --dry-run   # 只拉取和校验，不写文件
python celestrak_tle.py --query 'GROUP=geo&FORMAT=tle' -o geo.tle   # 自定义查询串
```

| 参数 | 说明 |
|---|---|
| `--group` / `--catnr` / `--name` | 均可逗号分隔传多个 |
| `-o, --output` | 输出 TLE 路径 |
| `--merge` | 与输出文件已有内容合并，按星表号去重、保留历元更新者 |
| `--no-backup` | 覆盖前不备份（默认会生成带时间戳的 `.bak`） |
| `--dry-run` | 只拉取和校验，不写文件 |
| `--to-afsim DIR` | 拉完直接调用 `gen_tle_to_afsim.py` 生成场景 |
| `--min-interval` | 请求间隔秒数，默认 2（遵守 Celestrak 礼仪） |
| `--timeout` / `--retries` | 单次请求超时与重试次数 |

写入采用「临时文件 + 原子替换」，覆盖已有文件前默认自动备份。

### `gen_tle_to_afsim.py`

```bash
python gen_tle_to_afsim.py <tle文件> <输出目录> [选项]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--limit N` | 全部 | 只生成前 N 颗（调试用） |
| `--side` | `blue` | 阵营 |
| `--update-interval` | `10 sec` | mover 更新间隔 |
| `--end-time` | `1 hr` | 仿真时长 |
| `--verify-interval` | `1800 s` | 位置校验打印间隔 |
| `--verify-max` | `0` | 每次采样最多打印多少个平台位置（0=全部；大星座建议设小值） |
| `--no-event-pipe` | 关 | 不生成 `.aer` 事件文件（大星座可省下数 GB 磁盘） |
| `--start-epoch` | 自动 | 强制指定仿真起始时刻，格式 `'jan 06 2009;06:24:35.00'` |

生成时会做校验：TLE 三行一组、每行 69 列、校验和正确，不合格的记录会被剔除并报告数量。平台名统一生成为 `SAT_<NORAD号>_<名称>`（名称里的空格括号会规整掉）。

### `update_celestrak_afsim.py`

```bash
python update_celestrak_afsim.py                       # 全量
python update_celestrak_afsim.py --groups geo,qianfan  # 只做指定分组
python update_celestrak_afsim.py --skip-download       # 不下载，用 tle/ 里已有的 TLE 只重做场景和验证
python update_celestrak_afsim.py --list                # 只列出将处理的分组
python update_celestrak_afsim.py --no-verify           # 跳过 mission.exe 验证
python update_celestrak_afsim.py --keep-aer            # 保留 .aer（大星座会产生数 GB）
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--tle-dir` | `tle` | TLE 输出目录 |
| `--afsim-dir` | `afsim` | 场景输出目录 |
| `--report-dir` | `report` | 报告目录 |
| `--mission-exe` | `D:\psoft\afsim29\afsim-2.9.0\bin\mission.exe` | **需按你的安装路径改** |
| `--mission-timeout` | `1800` | 单个场景超时秒数 |
| `--min-interval` | `2.0` | 下载请求间隔秒数 |

**大星座自动降配**：卫星数 ≥ 2000 的分组（如 `active`、`starlink`）自动改用 10 分钟仿真、30 秒更新间隔、位置打印限 50 条、不生成 `.aer`。原因是 378 颗星的 `.aer` 就有 53 MB，上万颗会到数 GB。想看动画就单独加 `--keep-aer` 重做该分组。

### `omm_to_tle.py`

```bash
python omm_to_tle.py input.csv output.tle
```

Celestrak 有少数分组（目前是 `last-30-days`）的星表号全部大于 99999，经典 TLE 的星表号字段只有 5 位，所以官方对这些分组**不提供 TLE**（`FORMAT=tle` 返回 404，但 `FORMAT=csv` 有数据）。这个脚本把 OMM 字段合成标准 69 列 TLE，超 5 位时用 **Alpha-5 编码**（101517 → `A1517`）。

`update_celestrak_afsim.py` 已内置这个回退：只在完全没有官方 TLE 时才用 CSV 合成。

### `check_afsim_vs_tle.py`

```bash
python check_afsim_vs_tle.py afsim/<group>/platforms/sats.txt \
                            afsim/<group>/mission.txt \
                            afsim/<group>/mission_console.txt
```

两条判据：

- **判据 A（主判据，与传播模型无关，任何轨道都成立）**：纬度不得超轨道倾角、高度须落在 `a(1±e) − Re` ± 50 km 内。
- **判据 B（参考）**：与纯开普勒外推的位置差。GEO 这类高轨对得上（≤0.19°）；LEO 因为 TLE 给的是 SGP4 平根数、直接当开普勒根数外推会有明显相位漂移，属于方法误差，脚本检测到低轨时会明确说明。

要定量比对 LEO 需要补一个完整 SGP4 实现。

### `validate_omm_to_tle.py`

```bash
python validate_omm_to_tle.py stations
python validate_omm_to_tle.py beidou
```

拉取该分组的 CSV 和官方 TLE，逐条逐字段比对合成结果。

---

## 验证结果

2026-12-27 全量运行（Celestrak 当时官方全部 47 个分组）：

| 项目 | 数值 |
|---|---|
| 分组 | 47 / 47 |
| 卫星总数 | 33811 |
| mission 验证通过 | **47**，失败 0，跳过 0 |
| 总耗时 | 682.5 s |

明细见 [`report/report.md`](report/report.md)。

`omm_to_tle.py` 的合成结果在 `stations` / `beidou` / `cubesat` / `galileo` 四个分组共 164 条上，与 Celestrak 官方 TLE **逐字节完全一致**。

AFSIM 对 Alpha-5 星表号的兼容性也实测确认：同一颗星分别用普通编号和 Alpha-5 编号建平台，`mission.exe` 无报错，两者位置完全一致。

---

## 目录结构

```
.
├── celestrak_tle.py            Celestrak TLE 拉取工具
├── gen_tle_to_afsim.py         TLE → AFSIM 场景生成器
├── update_celestrak_afsim.py   全分组一键更新总控
├── omm_to_tle.py               OMM(CSV) → TLE 合成器
├── check_afsim_vs_tle.py       AFSIM 输出 vs TLE 交叉验证
├── validate_omm_to_tle.py      合成器正确性验证
├── tle/                        47 个分组的 TLE 文件
├── afsim/                      47 个可直接运行的 AFSIM 场景
├── report/                     更新报告（md + json）
└── tle_afsim_geo/              示例：378 颗 GEO 星场景（savi 的 geo.tle）
```

---

## 环境要求

- **Python 3.8+**，无第三方依赖
- **AFSIM 2.9**（其他版本应可用，`WSF_NORAD_SPACE_MOVER` 是 wsf_space 扩展里的标准 mover），需要 `wsf_space` 扩展可用
- 网络能访问 `celestrak.org`（走系统环境变量代理即可）

---

## 几个容易踩的坑

1. **必须显式加 `FORMAT=tle`**。`gp.php` 默认返回 CSV，不加这个参数拿到的是逗号分隔文本。
2. **旧的静态路径已失效**：`https://celestrak.org/NORAD/elements/<group>.txt` 现在返回 404，只能走 `gp.php`。
3. **Celestrak 的三种异常返回长得不一样**，混在一起会误判：
   - 无效分组 → HTTP **200** + `Invalid query: ...`
   - 无匹配 → HTTP **404** + `No GP data found`
   - 数据未更新 → HTTP **403** + `GP data has not updated since your last successful download...`（按 IP 记录，约 2 小时更新一次）

   第三种最容易踩：重复拉同一分组会被拒。这时 `celestrak_tle.py` 会**保留本地文件不动、退出码 0**，不会把好数据覆盖掉。
4. **分组名要按官方的写**。凭印象容易错，比如正确的是 `glo-ops`（不是 GLONASS-OPS）、`iridium-NEXT`（不是 IRIDIUM）、`stations`（不是 ISS）。中国星座是 `qianfan`（千帆）、`hulianwang`（国网）。所以 `--list-groups` 做成了实时抓官方页面，不硬编码。
5. **合成 TLE 时偏心率是截断不是四舍五入**。CSV 给 8 位小数，官方 TLE 的 7 位是直接截断；零值的 nddot 指数符号官方写 `+`。
6. **场景里必须写 `start_date` / `start_time`**，否则 NORAD mover 算不出星历。
7. **全局 `execute` 块里 `log.Writeln()` 会报 "Cannot call a method on type-less object"**，得用内置 `writeln()`。
8. **平台名不能带空格和括号**，所以统一生成 `SAT_<NORAD号>_<名称>`。

---

## 关于 TLE 历元

SGP4 外推只在 TLE 历元附近有物理意义。`gen_tle_to_afsim.py` 会自动把仿真起点设在**该批 TLE 的历元范围附近**，而不是当前时间。

如果你手上有一份很老的 TLE（比如 `tle_afsim_geo/` 那份历元是 2009 年 1 月），拿它跑「当前时间」的仿真结果没有意义 —— 需要重新从 Celestrak 拉最新数据。

---

## 扩展

当前只生成轨道运动模型（mover），没有加传感器和信号特征。要接载荷的话，在 `platform_type TLE_SAT` 里加 `sensor` / `radar_signature` 即可，可以参考 AFSIM 自带的 `demos/demo3-tianjizhencha/platforms/GF3.txt`。

---

## 数据来源

TLE 数据来自 [CelesTrak](https://celestrak.org/NORAD/elements/)，由 Dr. T.S. Kelso 维护。请遵守其使用礼仪：默认请求间隔 2 秒，不要高频抓取。
