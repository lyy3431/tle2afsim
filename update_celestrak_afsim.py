#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键更新：Celestrak 全部分组 TLE  ->  AFSIM 场景  ->  mission.exe 验证

复用:
    celestrak_tle.py      下载 / 校验 / 去重
    gen_tle_to_afsim.py   TLE -> AFSIM 场景

用法:
    python update_celestrak_afsim.py                       # 全部分组
    python update_celestrak_afsim.py --groups geo,qianfan  # 只做指定分组
    python update_celestrak_afsim.py --list                # 只列出将处理的分组
    python update_celestrak_afsim.py --skip-download       # 复用已有 TLE，只重做场景和验证

产物:
    <tle-dir>/<group>.tle          每个分组一个 TLE
    <afsim-dir>/<group>/           每个分组一个可运行场景
    <report-dir>/report.json / report.md

说明:
    - 旧 TLE 与旧场景直接覆盖，不做备份（按需求约定）。
    - Celestrak 对同一分组有"数据未更新则拒绝重复下载"的保护（每 2 小时更新一次）。
      命中时若本地已有 TLE，则复用本地文件并在报告里标注；本地没有则跳过该分组。
    - 大星座（> 2000 颗）自动缩短仿真时长、加大更新间隔、限制位置打印条数，
      避免单个场景跑几十分钟或产生数 GB 的 .aer 文件。
"""
import argparse
import csv
import datetime
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(modname):
    path = os.path.join(HERE, modname + ".py")
    if not os.path.exists(path):
        raise SystemExit("缺少依赖脚本: %s" % path)
    spec = importlib.util.spec_from_file_location(modname, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ct = _load("celestrak_tle")
ot = _load("omm_to_tle")

GEN = os.path.join(HERE, "gen_tle_to_afsim.py")
DEFAULT_MISSION = r"D:\psoft\afsim29\afsim-2.9.0\bin\mission.exe"

# 大星座阈值与参数
BIG_THRESHOLD = 2000
SMALL = dict(end_time="1 hr", update_interval="10 sec",
             verify_interval="1800 s", verify_max=0)
BIG = dict(end_time="10 min", update_interval="30 sec",
           verify_interval="300 s", verify_max=50)


def fetch_csv_as_tle(gid, timeout=90):
    """Celestrak 不提供 TLE 的分组（如 last-30-days，星表号 > 99999）回退用 CSV(OMM) 合成。

    返回 ((records, bad), None) 或 (None, 原因)
    """
    url = ct.GP_URL + "?GROUP=%s&FORMAT=csv" % gid
    try:
        status, body = ct.http_get(url, timeout=timeout)
    except Exception as e:
        return None, "CSV 下载异常: %s" % e
    if "has not updated since your last" in body:
        return None, "Celestrak 侧 CSV 无更新"
    if status != 200:
        return None, "CSV HTTP %d: %s" % (status, body.strip()[:120])
    if "No GP data found" in body or body.lstrip().startswith("Invalid query"):
        return None, body.strip()[:120]

    rows = list(csv.DictReader(io.StringIO(body.lstrip("\ufeff"))))
    if not rows:
        return None, "CSV 为空"
    recs, bad = [], []
    for r in rows:
        try:
            recs.append(ot.build_tle(r))
        except Exception as e:
            bad.append((r.get("OBJECT_NAME"), r.get("NORAD_CAT_ID"), str(e)))
    if not recs:
        return None, "CSV 合成 TLE 全部失败"
    return (recs, bad), None


def safe_dir(path):
    """只删除本脚本自己生成的场景目录。"""
    marker = os.path.join(path, "platforms", "sats.txt")
    if not os.path.exists(marker):
        return False
    try:
        with open(marker, encoding="utf-8", errors="replace") as f:
            head = f.read(200)
    except Exception:
        return False
    return "gen_tle_to_afsim.py" in head


def run_mission(exe, scenario_dir, timeout):
    log = os.path.join(scenario_dir, "mission_console.txt")
    t0 = time.time()
    try:
        with open(log, "w", encoding="utf-8", errors="replace") as f:
            p = subprocess.run([exe, "mission.txt"], cwd=scenario_dir,
                               stdout=f, stderr=subprocess.STDOUT,
                               timeout=timeout)
        rc = p.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        rc, timed_out = -1, True
    except FileNotFoundError:
        return dict(ok=False, rc=-2, errors=0, elapsed=0.0,
                    note="找不到 mission.exe")
    elapsed = time.time() - t0

    text = open(log, encoding="utf-8", errors="replace").read()
    errors = len(re.findall(r"\*\*\*\*\* (?:ERROR|FATAL)", text))
    completed = "Simulation complete" in text
    poschk = text.count("POSCHK|")

    if timed_out:
        note = "超时(%d s)" % timeout
    elif rc != 0:
        note = "退出码 %d" % rc
    elif errors:
        note = "有 %d 处 ERROR/FATAL" % errors
    elif not completed:
        note = "未出现 Simulation complete"
    else:
        note = ""

    return dict(ok=(rc == 0 and errors == 0 and completed and not timed_out),
                rc=rc, errors=errors, elapsed=round(elapsed, 1),
                completed=completed, poschk=poschk, note=note)


def main():
    ap = argparse.ArgumentParser(description="Celestrak 全分组 TLE -> AFSIM 场景 -> mission 验证")
    ap.add_argument("--tle-dir", default="tle")
    ap.add_argument("--afsim-dir", default="afsim")
    ap.add_argument("--report-dir", default="report")
    ap.add_argument("--groups", help="只处理这些分组，逗号分隔")
    ap.add_argument("--list", action="store_true", help="只列出将处理的分组")
    ap.add_argument("--skip-download", action="store_true",
                    help="不下载，直接用 tle-dir 里已有的 TLE")
    ap.add_argument("--mission-exe", default=DEFAULT_MISSION)
    ap.add_argument("--mission-timeout", type=int, default=1800,
                    help="单个场景 mission.exe 超时秒数")
    ap.add_argument("--min-interval", type=float, default=2.0,
                    help="下载请求间隔秒数")
    ap.add_argument("--keep-aer", action="store_true",
                    help="保留 .aer 事件文件（大星座会产生数 GB，默认关闭）")
    ap.add_argument("--no-verify", action="store_true",
                    help="跳过 mission.exe 验证（只更新数据）")
    args = ap.parse_args()

    if not os.path.exists(args.mission_exe) and not args.no_verify:
        raise SystemExit("找不到 mission.exe: %s" % args.mission_exe)

    # ---- 分组清单 ----
    if args.groups:
        groups = [g.strip() for g in args.groups.split(",") if g.strip()]
        src = "命令行指定"
    else:
        print("[分组] 抓取 Celestrak 官方分组列表 ...")
        gl = ct.list_groups()
        groups = [gid for _, gid in gl]
        src = "Celestrak 官方列表"
    print("[分组] %s，共 %d 个: %s\n" % (src, len(groups), ", ".join(groups)))

    if args.list:
        return 0

    os.makedirs(args.tle_dir, exist_ok=True)
    os.makedirs(args.afsim_dir, exist_ok=True)
    os.makedirs(args.report_dir, exist_ok=True)

    results = []
    t_start = time.time()

    for idx, gid in enumerate(groups, 1):
        print("=" * 72)
        print("[%d/%d] 分组 %s" % (idx, len(groups), gid))
        rec = dict(group=gid, source="", sats=0, tle="", scenario="",
                   gen_ok=False, mission_ok=False, note="")

        tle_path = os.path.join(args.tle_dir, gid + ".tle")

        # ---------- 1. 下载 ----------
        if args.skip_download:
            if not os.path.exists(tle_path):
                rec["note"] = "本地无 TLE，跳过"
                print("  本地无 %s，跳过" % tle_path)
                results.append(rec)
                continue
            rec["source"] = "本地已有"
            text = open(tle_path, encoding="utf-8", errors="replace").read()
            records, bad = ct.parse_tle(text)
        else:
            if idx > 1 and args.min_interval > 0:
                time.sleep(args.min_interval)
            q = "GROUP=%s&FORMAT=tle" % gid
            res = ct.fetch_query(q, timeout=90, retries=3)
            if res.kind == "ok":
                records, bad = ct.parse_tle(res.body)
                records, _ = ct.dedup(records)
                ct.write_tle(tle_path, records)
                rec["source"] = "Celestrak 最新"
                print("  下载成功: %d 颗（剔除 %d 条）" % (len(records), len(bad)))
            elif res.kind == "nodata":
                # Celestrak 对该分组不提供 TLE（常见于星表号 > 99999），回退 CSV(OMM) 合成
                print("  该分组无 TLE 数据，尝试 CSV(OMM) 回退 ...")
                got, why = fetch_csv_as_tle(gid, timeout=90)
                if got is None:
                    rec["note"] = "无 TLE 且 CSV 回退失败: %s" % why
                    print("  %s" % rec["note"])
                    results.append(rec)
                    continue
                records, bad = got
                records, _ = ct.dedup(records)
                ct.write_tle(tle_path, records)
                rec["source"] = "CSV(OMM) 合成"
                print("  CSV 合成成功: %d 颗（剔除 %d 条）" % (len(records), len(bad)))
            elif res.kind == "no_update":
                if os.path.exists(tle_path):
                    text = open(tle_path, encoding="utf-8", errors="replace").read()
                    records, bad = ct.parse_tle(text)
                    rec["source"] = "本地（Celestrak 无更新）"
                    print("  Celestrak 无更新，复用本地 %s（%d 颗）" % (tle_path, len(records)))
                else:
                    rec["note"] = "Celestrak 无更新且本地无 TLE，跳过"
                    print("  %s" % rec["note"])
                    results.append(rec)
                    continue
            else:
                rec["note"] = "下载失败: %s" % res.note
                print("  %s" % rec["note"])
                results.append(rec)
                continue

        if not records:
            rec["note"] = "无有效 TLE，跳过"
            print("  %s" % rec["note"])
            results.append(rec)
            continue

        rec["sats"] = len(records)
        rec["tle"] = tle_path

        # ---------- 2. 生成场景 ----------
        scen = os.path.join(args.afsim_dir, gid)
        if os.path.isdir(scen) and not safe_dir(scen):
            rec["note"] = "目标目录存在但不是本脚本生成的，拒绝覆盖: %s" % scen
            print("  %s" % rec["note"])
            results.append(rec)
            continue
        if os.path.isdir(scen):
            # 不删除目录，直接覆盖写入同名文件（避免触发批量删除保护）
            print("  覆盖已有场景文件")

        prm = BIG if len(records) > BIG_THRESHOLD else SMALL
        cmd = [sys.executable, GEN, tle_path, scen,
               "--end-time", prm["end_time"],
               "--update-interval", prm["update_interval"],
               "--verify-interval", prm["verify_interval"],
               "--verify-max", str(prm["verify_max"])]
        if not args.keep_aer:
            cmd.append("--no-event-pipe")
        g = subprocess.run(cmd, capture_output=True, text=True)
        if g.returncode != 0:
            rec["note"] = "场景生成失败: %s" % (g.stderr or g.stdout).strip()[-200:]
            print("  %s" % rec["note"])
            results.append(rec)
            continue
        rec["gen_ok"] = True
        rec["scenario"] = scen
        print("  场景生成完成（%d 颗，end_time=%s）" % (len(records), prm["end_time"]))

        # ---------- 3. mission.exe 验证 ----------
        if args.no_verify:
            rec["note"] = "按要求跳过验证"
            results.append(rec)
            continue

        m = run_mission(args.mission_exe, scen, args.mission_timeout)
        rec["mission_ok"] = m["ok"]
        rec["mission"] = m
        print("  mission.exe: %s  退出码=%s  ERROR/FATAL=%s  耗时=%.1fs  POSCHK=%s %s"
              % ("通过" if m["ok"] else "失败", m.get("rc"), m.get("errors"),
                 m.get("elapsed", 0.0), m.get("poschk", "-"), m.get("note", "")))
        if not m["ok"]:
            rec["note"] = m.get("note", "")
        results.append(rec)

    # ---------- 报告 ----------
    total = len(results)
    ok = [r for r in results if r.get("mission_ok")]
    skipped = [r for r in results if not r.get("mission_ok") and not r.get("gen_ok")]
    failed = [r for r in results if r.get("gen_ok") and not r.get("mission_ok")]

    report = dict(
        generated_at=datetime.datetime.now().isoformat(timespec="seconds"),
        groups=total,
        verified=len(ok),
        failed=len(failed),
        skipped=len(skipped),
        total_sats=sum(r.get("sats", 0) for r in results),
        elapsed_sec=round(time.time() - t_start, 1),
        results=results,
    )
    with open(os.path.join(args.report_dir, "report.json"), "w",
              encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    lines = ["# Celestrak -> AFSIM 全分组更新报告", "",
             "- 生成时间: %s" % report["generated_at"],
             "- 分组总数: %d" % total,
             "- mission 验证通过: **%d**" % len(ok),
             "- 验证失败: %d" % len(failed),
             "- 跳过: %d" % len(skipped),
             "- 卫星总数: %d" % report["total_sats"],
             "- 总耗时: %.1f s" % report["elapsed_sec"], "",
             "| 分组 | 卫星数 | 数据来源 | 场景生成 | mission 验证 | 备注 |",
             "|---|---:|---|---|---|---|"]
    for r in results:
        lines.append("| %s | %d | %s | %s | %s | %s |" % (
            r["group"], r.get("sats", 0), r.get("source", "-"),
            "成功" if r.get("gen_ok") else "-",
            "通过" if r.get("mission_ok") else ("失败" if r.get("gen_ok") else "-"),
            r.get("note", "")))
    with open(os.path.join(args.report_dir, "report.md"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    print("\n" + "=" * 72)
    print("汇总: 分组 %d  |  验证通过 %d  |  失败 %d  |  跳过 %d  |  卫星 %d  |  耗时 %.1fs"
          % (total, len(ok), len(failed), len(skipped),
             report["total_sats"], report["elapsed_sec"]))
    if failed:
        print("验证失败的分组: %s" % ", ".join(r["group"] for r in failed))
    if skipped:
        print("跳过的分组: %s" % ", ".join(r["group"] for r in skipped))
    print("报告: %s" % os.path.join(args.report_dir, "report.md"))

    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
