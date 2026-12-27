#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Celestrak TLE 拉取工具（零第三方依赖，仅用 Python 标准库）

接口: https://celestrak.org/NORAD/elements/gp.php

用法示例:
    # 拉 GEO 分组
    python celestrak_tle.py --group GEO -o geo.tle

    # 按星表号拉多颗
    python celestrak_tle.py --catnr 25544,48274 -o my_sats.tle

    # 按名称模糊查
    python celestrak_tle.py --name "BEIDOU" -o beidou.tle

    # 列出官方当前可用的分组（实时抓取）
    python celestrak_tle.py --list-groups

    # 拉完直接生成 AFSIM 场景
    python celestrak_tle.py --group GEO -o geo.tle --to-afsim tle_afsim_geo

退出码:
    0 成功（含"Celestrak 侧无更新、本地文件保持不变"）
    1 失败（网络错误 / 查询无效 / 无数据 / 校验全失败）
    2 参数错误
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GP_URL = "https://celestrak.org/NORAD/elements/gp.php"
GROUPS_URL = "https://celestrak.org/NORAD/elements/"
UA = "celestrak-tle-fetcher/1.0 (AFSIM TLE pipeline; python-urllib)"


# ---------------------------------------------------------------- TLE 解析

def tle_checksum(line):
    total = 0
    for ch in line[:68]:
        if ch.isdigit():
            total += int(ch)
        elif ch == '-':
            total += 1
    return total % 10


def epoch_of(l1):
    yr = int(l1[18:20])
    year = 2000 + yr if yr < 57 else 1900 + yr
    doy = float(l1[20:32])
    return datetime.datetime(year, 1, 1) + datetime.timedelta(days=doy - 1.0)


def parse_tle(text):
    """解析 3 行一组（名称 + line1 + line2）的 TLE 文本。

    返回 (records, bad)
      records: [(name, l1, l2)]
      bad:     [(原因, 原始内容)]  被剔除的条目
    """
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip()]
    records, bad = [], []
    i = 0
    while i < len(lines):
        # 找 line1 所在行
        if not re.match(r"^1 \d{5}", lines[i]):
            i += 1
            continue
        name = lines[i - 1].strip() if i > 0 else ""
        # 名称行本身不能是 TLE 行
        if re.match(r"^[12] \d{5}", name):
            name = ""
        l1 = lines[i]
        if i + 1 >= len(lines) or not re.match(r"^2 \d{5}", lines[i + 1]):
            bad.append(("line2 缺失", l1))
            i += 1
            continue
        l2 = lines[i + 1]
        if len(l1) < 69 or len(l2) < 69:
            bad.append(("列宽不足 69", l1))
            i += 2
            continue
        try:
            ok = (tle_checksum(l1) == int(l1[68])
                  and tle_checksum(l2) == int(l2[68]))
        except ValueError:
            ok = False
        if not ok:
            bad.append(("校验和错误", l1))
            i += 2
            continue
        records.append((name, l1, l2))
        i += 2
    return records, bad


def dedup(records):
    """按 NORAD 星表号去重，保留历元更新的那条。"""
    best = {}
    dropped = 0
    for rec in records:
        key = rec[1][2:7]
        if key in best:
            dropped += 1
            if epoch_of(rec[1]) > epoch_of(best[key][1]):
                best[key] = rec
        else:
            best[key] = rec
    return [best[k] for k in sorted(best)], dropped


# ---------------------------------------------------------------- 网络

class FetchResult(object):
    def __init__(self, kind, body, status, note=""):
        self.kind = kind      # ok / no_update / invalid / nodata / error
        self.body = body
        self.status = status
        self.note = note


def http_get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.getcode(), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        return e.code, body


def fetch_query(query, timeout=60, retries=3, backoff=5.0):
    url = GP_URL + "?" + query
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            status, body = http_get(url, timeout=timeout)
        except Exception as e:  # 网络层异常
            last_err = e
            if attempt < retries:
                print("    网络异常(%s)，%.0f s 后重试 %d/%d"
                      % (e, backoff * attempt, attempt + 1, retries))
                time.sleep(backoff * attempt)
                continue
            return FetchResult("error", "", 0, "网络异常: %s" % e)

        head = body.lstrip()[:200]
        # 先按 Celestrak 的显式标记分类，再回退到"实际能否解析出 TLE"
        if "has not updated since your last" in body:
            return FetchResult("no_update", body, status,
                               "Celestrak 侧数据未更新")
        if head.startswith("Invalid query"):
            return FetchResult("invalid", body, status, head.strip())
        if "No GP data found" in body:
            return FetchResult("nodata", body, status, "无匹配数据")
        if status == 403:
            return FetchResult("error", body, status,
                               "被拒绝(403)，可能是请求过于频繁: %s" % head.strip()[:120])
        if status == 200:
            recs, _ = parse_tle(body)
            if recs:
                return FetchResult("ok", body, status)
            if not body.strip():
                return FetchResult("nodata", body, status, "返回为空")
            return FetchResult("error", body, status,
                               "HTTP 200 但无法解析出 TLE: %s" % head.strip()[:120])
        return FetchResult("error", body, status,
                           "HTTP %d: %s" % (status, head.strip()[:120]))
    return FetchResult("error", "", 0, "网络异常: %s" % last_err)


def list_groups(timeout=60):
    status, body = http_get(GROUPS_URL, timeout=timeout)
    if status != 200:
        raise RuntimeError("抓取分组列表失败: HTTP %d" % status)
    out = []
    seen = set()
    for m in re.finditer(
            r'<td[^>]*>(.*?)<a[^>]*href="gp\.php\?GROUP=([A-Za-z0-9_\-]+)',
            body, re.S):
        disp = re.sub(r"<[^>]+>", "", m.group(1))
        disp = re.sub(r"\s+", " ", disp).strip()
        gid = m.group(2)
        if gid.lower() in seen:
            continue
        seen.add(gid.lower())
        out.append((disp, gid))
    return out


# ---------------------------------------------------------------- 输出

def write_tle(path, records):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for name, l1, l2 in records:
            if name:
                f.write(name + "\n")
            f.write(l1 + "\n")
            f.write(l2 + "\n")
    os.replace(tmp, path)


def backup(path):
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = "%s.%s.bak" % (path, ts)
    shutil.copy2(path, bak)
    return bak


def default_outname(args):
    parts = []
    if args.group:
        parts.append("-".join(g.lower() for g in args.group))
    if args.catnr:
        parts.append("catnr-" + "-".join(args.catnr))
    if args.name:
        parts.append("name-" + "-".join(re.sub(r"\W+", "", n).lower() for n in args.name))
    if args.query:
        parts.append("custom")
    return ("_".join(parts) or "celestrak") + ".tle"


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser(
        description="从 Celestrak 拉取最新 TLE 两行根数",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--group", help="分组名，逗号分隔可多个，如 GEO,STARLINK")
    ap.add_argument("--catnr", help="NORAD 星表号，逗号分隔可多个，如 25544,48274")
    ap.add_argument("--name", help="按名称模糊查询，逗号分隔可多个")
    ap.add_argument("--query", help="自定义 gp.php 查询串，如 'GROUP=geo&FORMAT=tle'")
    ap.add_argument("--list-groups", action="store_true",
                    help="抓取并列出 Celestrak 当前可用分组")
    ap.add_argument("-o", "--output", help="输出 TLE 文件路径")
    ap.add_argument("--merge", action="store_true",
                    help="与输出文件已有内容合并（按星表号去重，保留历元更新者）")
    ap.add_argument("--no-backup", action="store_true",
                    help="覆盖已有文件前不做备份（默认会备份）")
    ap.add_argument("--dry-run", action="store_true", help="只拉取和校验，不写文件")
    ap.add_argument("--to-afsim", metavar="DIR",
                    help="拉取后调用 gen_tle_to_afsim.py 生成 AFSIM 场景到 DIR")
    ap.add_argument("--min-interval", type=float, default=2.0,
                    help="多次请求之间的最小间隔秒数（默认 2，遵守 Celestrak 礼仪）")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--retries", type=int, default=3)
    args = ap.parse_args()

    if args.list_groups:
        try:
            groups = list_groups(timeout=args.timeout)
        except Exception as e:
            print("失败: %s" % e, file=sys.stderr)
            return 1
        if not groups:
            print("未能解析出分组（Celestrak 页面结构可能已变化）", file=sys.stderr)
            return 1
        print("Celestrak 当前可用分组（%d 个）：\n" % len(groups))
        for disp, gid in groups:
            print("  %-26s  --group %s" % (disp[:26], gid))
        return 0

    queries = []
    # 注意: gp.php 默认返回 CSV，必须显式指定 FORMAT=tle
    for g in (args.group.split(",") if args.group else []):
        queries.append(("GROUP=%s&FORMAT=tle" % urllib.parse.quote(g.strip()),
                        "分组 %s" % g.strip()))
    for c in (args.catnr.split(",") if args.catnr else []):
        queries.append(("CATNR=%s&FORMAT=tle" % urllib.parse.quote(c.strip()),
                        "星表号 %s" % c.strip()))
    for n in (args.name.split(",") if args.name else []):
        queries.append(("NAME=%s&FORMAT=tle" % urllib.parse.quote(n.strip()),
                        "名称 %s" % n.strip()))
    if args.query:
        q = args.query
        if "FORMAT=" not in q.upper():
            q = q + ("&" if q else "") + "FORMAT=tle"
        queries.append((q, "自定义查询"))

    if not queries:
        ap.print_help()
        return 2

    all_records, all_bad = [], []
    no_update = []
    failed = []
    first = True
    for q, label in queries:
        if not first and args.min_interval > 0:
            time.sleep(args.min_interval)
        first = False
        print("[请求] %s  ->  gp.php?%s" % (label, q))
        res = fetch_query(q, timeout=args.timeout, retries=args.retries)
        if res.kind == "ok":
            recs, bad = parse_tle(res.body)
            print("    成功，解析 %d 条，剔除 %d 条" % (len(recs), len(bad)))
            all_records += recs
            all_bad += bad
        elif res.kind == "no_update":
            m = re.search(r"download of GROUP=(\S+) at ([\d\-: ]+) UTC", res.body)
            print("    %s" % res.note)
            if m:
                print("    上次成功下载: %s @ %s UTC；数据每 2 小时更新一次"
                      % (m.group(1), m.group(2)))
            no_update.append(label)
        elif res.kind == "invalid":
            print("    查询无效: %s" % res.note, file=sys.stderr)
            failed.append(label)
        elif res.kind == "nodata":
            print("    %s" % res.note, file=sys.stderr)
            failed.append(label)
        else:
            print("    失败: %s" % res.note, file=sys.stderr)
            failed.append(label)

    # ---- 无更新且本地已有文件：保持不变 ----
    out = args.output or default_outname(args)
    if not all_records:
        if no_update and not failed:
            if os.path.exists(out):
                print("\nCelestrak 侧无更新，本地文件保持不变: %s" % out)
                return 0
            print("\nCelestrak 侧无更新，但本地没有 %s，无法落地数据。" % out,
                  file=sys.stderr)
            print("请等数据更新（每 2 小时一次）后重试。", file=sys.stderr)
            return 1
        print("\n没有取到任何有效 TLE。", file=sys.stderr)
        return 1

    # ---- 合并 / 去重 ----
    merged_dropped = 0
    if args.merge and os.path.exists(out):
        old, old_bad = parse_tle(open(out, encoding="utf-8", errors="replace").read())
        all_records += old
        all_bad += old_bad
        print("\n[合并] 已有 %s 中的 %d 条记录" % (out, len(old)))
    records, dup = dedup(all_records)
    merged_dropped = dup

    epochs = [epoch_of(r[1]) for r in records]
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    print("\n==== 汇总 ====")
    print("  有效记录        : %d" % len(records))
    print("  重复剔除        : %d" % merged_dropped)
    print("  格式/校验和剔除 : %d" % len(all_bad))
    for reason, raw in all_bad[:5]:
        print("      [%s] %s" % (reason, raw[:70]))
    if len(all_bad) > 5:
        print("      ... 共 %d 条" % len(all_bad))
    print("  历元范围 (UTC)  : %s ~ %s"
          % (min(epochs).isoformat(timespec="seconds"),
             max(epochs).isoformat(timespec="seconds")))
    age_new = (now - max(epochs)).total_seconds() / 3600.0
    age_old = (now - min(epochs)).total_seconds() / 3600.0
    print("  最新历元年龄    : %.1f 小时" % age_new)
    print("  最老历元年龄    : %.1f 小时" % age_old)
    if age_new > 72:
        print("  [警告] 最新历元已超过 3 天，数据可能偏旧")

    if failed:
        print("  失败的查询      : %s" % ", ".join(failed))
    if no_update:
        print("  无更新的查询    : %s" % ", ".join(no_update))

    if args.dry_run:
        print("\n[dry-run] 未写入文件")
        return 0 if not failed else 1

    # ---- 写文件（先备份）----
    bak = None
    if os.path.exists(out) and not args.no_backup:
        bak = backup(out)
        print("\n[备份] %s" % bak)
    write_tle(out, records)
    print("[写入] %s  (%d 颗卫星)" % (out, len(records)))

    # ---- 可选：生成 AFSIM 场景 ----
    if args.to_afsim:
        gen = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "gen_tle_to_afsim.py")
        if not os.path.exists(gen):
            print("[AFSIM] 找不到 %s，跳过" % gen, file=sys.stderr)
            return 1
        print("\n[AFSIM] 生成场景 -> %s" % args.to_afsim)
        rc = subprocess.call([sys.executable, gen, out, args.to_afsim])
        if rc != 0:
            print("[AFSIM] 生成失败，退出码 %d" % rc, file=sys.stderr)
            return 1
        print("[AFSIM] 提示: 在场景目录下运行  mission.exe mission.txt")

    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
