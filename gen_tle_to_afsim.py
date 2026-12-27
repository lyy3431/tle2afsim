#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TLE 两行根数 -> AFSIM 卫星平台模型生成器

用法:
    python gen_tle_to_afsim.py <tle文件> <输出目录> [--limit N] [--side blue] [--update-interval 10 sec]

生成:
    <输出目录>/platforms/sat_tle_base.txt   平台类型骨架
    <输出目录>/platforms/sats.txt           每颗卫星一个 platform 实例（内嵌 TLE）
    <输出目录>/mission.txt                  mission.exe 入口场景文件
"""
import argparse
import datetime
import os
import re
import sys

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun",
          "jul", "aug", "sep", "oct", "nov", "dec"]


def tle_checksum(line):
    """NORAD TLE 校验和：前 68 列数字求和，'-' 记 1，对 10 取模。"""
    total = 0
    for ch in line[:68]:
        if ch.isdigit():
            total += int(ch)
        elif ch == '-':
            total += 1
    return total % 10


def read_tle(path):
    """读取 3 行一组（名称 + line1 + line2）的 TLE 文件。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = [ln.rstrip("\r\n") for ln in f]
    lines = [ln for ln in raw if ln.strip()]

    sats = []
    i = 0
    while i + 2 < len(lines) + 0:
        name, l1, l2 = lines[i], lines[i + 1], lines[i + 2]
        # 允许出现 2 行一组（无名称行）的情况
        if not l1.startswith("1 ") and l2.startswith("1 "):
            name, l1, l2 = "", l2, lines[i + 3] if i + 3 < len(lines) else ""
        if not (l1.startswith("1 ") and l2.startswith("2 ")):
            i += 1
            continue
        sats.append((name.strip(), l1, l2))
        i += 3
    return sats


def epoch_from_line1(l1):
    """从 TLE 第一行解析历元 -> datetime(UTC)。"""
    yr = int(l1[18:20])
    year = 2000 + yr if yr < 57 else 1900 + yr
    doy = float(l1[20:32])
    return datetime.datetime(year, 1, 1) + datetime.timedelta(days=doy - 1.0)


def sanitize(name, catnum):
    """生成合法的 AFSIM 平台名：SAT_<星表号>_<名称slug>。"""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()
    slug = slug[:24] if slug else "NONAME"
    return "SAT_%s_%s" % (catnum, slug)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tle")
    ap.add_argument("outdir")
    ap.add_argument("--limit", type=int, default=0, help="只生成前 N 颗（调试用）")
    ap.add_argument("--side", default="blue")
    ap.add_argument("--update-interval", default="10 sec")
    ap.add_argument("--end-time", default="2 hrs")
    ap.add_argument("--verify-interval", default="3600 s")
    ap.add_argument("--verify-max", type=int, default=0,
                    help="每次采样最多打印多少个平台的位置（0=全部；大星座建议设小值）")
    ap.add_argument("--no-event-pipe", action="store_true",
                    help="不生成 .aer 事件文件（大星座可省下数 GB 磁盘）")
    ap.add_argument("--start-epoch", default="", help="强制指定仿真起始时刻，格式 'jan 06 2009' + 'HH:MM:SS.00' 用 ; 分隔")
    args = ap.parse_args()

    sats = read_tle(args.tle)
    if args.limit > 0:
        sats = sats[:args.limit]
    if not sats:
        print("未解析到任何 TLE", file=sys.stderr)
        return 1

    # ---- 校验 + 收集信息 ----
    records = []
    seen = {}
    bad = 0
    for name, l1, l2 in sats:
        ok = (len(l1) >= 69 and len(l2) >= 69
              and tle_checksum(l1) == int(l1[68])
              and tle_checksum(l2) == int(l2[68]))
        if not ok:
            bad += 1
            print("  [跳过] 格式/校验和错误: %r" % name, file=sys.stderr)
            continue
        catnum = l1[2:7].strip()
        ep = epoch_from_line1(l1)
        pname = sanitize(name, catnum)
        if pname in seen:  # 重名加序号
            seen[pname] += 1
            pname = "%s_%d" % (pname, seen[pname])
        else:
            seen[pname] = 1
        records.append(dict(name=name, l1=l1, l2=l2, cat=catnum,
                            epoch=ep, pname=pname))

    if not records:
        print("没有通过校验的 TLE", file=sys.stderr)
        return 1

    pdir = os.path.join(args.outdir, "platforms")
    os.makedirs(pdir, exist_ok=True)

    # ---- 仿真起始时刻：默认取第一颗星的 TLE 历元 ----
    if args.start_epoch:
        dpart, tpart = args.start_epoch.split(";")
        start_date, start_time = dpart.strip(), tpart.strip()
        start_dt = None
    else:
        start_dt = records[0]["epoch"]
        start_date = "%s %02d %d" % (MONTHS[start_dt.month - 1], start_dt.day, start_dt.year)
        start_time = start_dt.strftime("%H:%M:%S.") + "%02d" % (start_dt.microsecond // 10000)

    # ---- 平台类型骨架 ----
    base = os.path.join(pdir, "sat_tle_base.txt")
    with open(base, "w", encoding="utf-8", newline="\n") as f:
        f.write("# 由 gen_tle_to_afsim.py 自动生成，请勿手工修改\n")
        f.write("# TLE 卫星平台类型骨架\n\n")
        f.write("platform_type TLE_SAT WSF_PLATFORM\n")
        f.write("   icon satellite\n")
        f.write("   spatial_domain space\n")
        f.write("   side %s\n" % args.side)
        f.write("   category satellite\n")
        f.write("   category tle\n")
        f.write("end_platform_type\n")

    # ---- 每颗卫星一个 platform 实例 ----
    sats_file = os.path.join(pdir, "sats.txt")
    with open(sats_file, "w", encoding="utf-8", newline="\n") as f:
        f.write("# 由 gen_tle_to_afsim.py 自动生成，请勿手工修改\n")
        f.write("# 共 %d 颗卫星\n" % len(records))
        f.write("# TLE 历元范围: %s ~ %s (UTC)\n\n"
                % (min(r["epoch"] for r in records).isoformat(timespec="seconds"),
                   max(r["epoch"] for r in records).isoformat(timespec="seconds")))
        for r in records:
            f.write("# %s  (NORAD %s, epoch %s)\n"
                    % (r["name"] or "(unnamed)", r["cat"],
                       r["epoch"].isoformat(timespec="seconds")))
            f.write("platform %s TLE_SAT\n" % r["pname"])
            f.write("   add mover WSF_NORAD_SPACE_MOVER\n")
            f.write("      update_interval %s\n" % args.update_interval)
            f.write("      orbital_state\n")
            f.write("         orbit\n")
            if r["name"]:
                f.write("0 %s\n" % r["name"][:24])
            f.write("%s\n" % r["l1"])
            f.write("%s\n" % r["l2"])
            f.write("         end_orbit\n")
            f.write("      end_orbital_state\n")
            f.write("   end_mover\n")
            f.write("end_platform\n\n")

    # ---- 位置输出校验块 ----
    verify = os.path.join(args.outdir, "verify.txt")
    vmax = args.verify_max if args.verify_max > 0 else 100000000
    with open(verify, "w", encoding="utf-8", newline="\n") as f:
        f.write("# 由 gen_tle_to_afsim.py 自动生成：把各平台经纬高打到日志，用于核对轨道\n")
        f.write("# 每次采样最多打印 %d 个平台\n\n" % vmax)
        f.write("execute at_interval_of %s\n" % args.verify_interval)
        f.write("   int n = WsfSimulation.PlatformCount();\n")
        f.write("   int printed = 0;\n")
        f.write("   for (int i = 1; i <= n; i = i + 1)\n")
        f.write("   {\n")
        f.write("      WsfPlatform p = WsfSimulation.FindPlatform(i);\n")
        f.write("      if (p.IsValid())\n")
        f.write("      {\n")
        f.write("         if (printed < %d)\n" % vmax)
        f.write("         {\n")
        f.write('            writeln("POSCHK|", p.Name(), "|",\n')
        f.write('                    Format.Fixed(TIME_NOW, 3), "|",\n')
        f.write('                    Format.Fixed(p.Latitude(), 6), "|",\n')
        f.write('                    Format.Fixed(p.Longitude(), 6), "|",\n')
        f.write('                    Format.Fixed(p.Altitude(), 3));\n')
        f.write("            printed = printed + 1;\n")
        f.write("         }\n")
        f.write("      }\n")
        f.write("   }\n")
        f.write("end_execute\n")

    # ---- 入口场景文件 ----
    mission = os.path.join(args.outdir, "mission.txt")
    with open(mission, "w", encoding="utf-8", newline="\n") as f:
        f.write("# 由 gen_tle_to_afsim.py 自动生成\n")
        f.write("# 运行: mission.exe mission.txt\n\n")
        f.write("file_path .\n")
        f.write("log_file output/mission.log\n")
        if not args.no_event_pipe:
            f.write("event_pipe file output/mission.aer end_event_pipe\n")
        f.write("\n")
        f.write("include_once platforms/sat_tle_base.txt\n")
        f.write("include_once platforms/sats.txt\n")
        f.write("include_once verify.txt\n\n")
        f.write("# 仿真起始历元（TLE 历元附近，SGP4 外推才有意义）\n")
        f.write("start_date %s\n" % start_date)
        f.write("start_time %s\n" % start_time)
        f.write("end_time %s\n" % args.end_time)

    os.makedirs(os.path.join(args.outdir, "output"), exist_ok=True)

    print("解析 TLE 组数      : %d" % len(sats))
    print("校验失败跳过       : %d" % bad)
    print("生成平台实例       : %d" % len(records))
    print("仿真起始时刻 (UTC) : %s %s" % (start_date, start_time))
    print("输出目录           : %s" % os.path.abspath(args.outdir))
    print("  mission.txt")
    print("  platforms/sat_tle_base.txt")
    print("  platforms/sats.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
