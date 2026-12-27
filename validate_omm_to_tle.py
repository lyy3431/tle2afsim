#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时验证脚本：OMM->TLE 合成结果 与 Celestrak 官方 TLE 逐字段比对。"""
import importlib.util
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ot = _load("omm_to_tle")
ct = _load("celestrak_tle")

GROUP = sys.argv[1] if len(sys.argv) > 1 else "stations"
UA = {"User-Agent": "tle-validator/1.0"}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read().decode("utf-8", "replace")


csv_text = get("https://celestrak.org/NORAD/elements/gp.php?GROUP=%s&FORMAT=csv" % GROUP)
tle_text = get("https://celestrak.org/NORAD/elements/gp.php?GROUP=%s&FORMAT=tle" % GROUP)

import csv as _csv
import io
rows = list(_csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff"))))
real, _bad = ct.parse_tle(tle_text)
real_by_cat = {l1[2:7].strip(): (nm, l1, l2) for nm, l1, l2 in real}

print("分组 %s: CSV %d 行, 官方 TLE %d 条" % (GROUP, len(rows), len(real)))

L1_FIELDS = [
    ("星表号", 2, 7), ("密级", 7, 8), ("国际编号", 9, 17), ("历元", 18, 32),
    ("ndot符号", 33, 34), ("ndot", 34, 43),
    ("nddot符号", 44, 45), ("nddot尾数", 45, 50), ("nddot指数符号", 50, 51),
    ("nddot指数", 51, 52),
    ("bstar符号", 53, 54), ("bstar尾数", 54, 59), ("bstar指数符号", 59, 60),
    ("bstar指数", 60, 61), ("星历类型", 62, 63), ("根数序号", 64, 68),
]
L2_FIELDS = [
    ("星表号", 2, 7), ("倾角", 8, 16), ("升交点赤经", 17, 25),
    ("偏心率", 26, 33), ("近地点幅角", 34, 42), ("平近点角", 43, 51),
    ("平均运动", 52, 63), ("历元圈数", 63, 68),
]

diffcount = {}
identical = 0
compared = 0
samples = []

for r in rows:
    name, l1, l2 = ot.build_tle(r)
    cat = l1[2:7].strip()
    if cat not in real_by_cat:
        print("  !! CSV 中的 %s (%s) 在官方 TLE 里找不到" % (name, cat))
        continue
    _, rl1, rl2 = real_by_cat[cat]
    compared += 1
    if l1 == rl1 and l2 == rl2:
        identical += 1
        continue
    for tag, mine, theirs, fields in (("L1", l1, rl1, L1_FIELDS),
                                      ("L2", l2, rl2, L2_FIELDS)):
        for fname, a, b in fields:
            if mine[a:b] != theirs[a:b]:
                key = "%s.%s" % (tag, fname)
                diffcount[key] = diffcount.get(key, 0) + 1
                if len(samples) < 12:
                    samples.append((name, cat, key,
                                    mine[a:b], theirs[a:b]))

print("比对 %d 条，完全一致 %d 条" % (compared, identical))
if diffcount:
    print("\n存在差异的字段统计:")
    for k, v in sorted(diffcount.items(), key=lambda x: -x[1]):
        print("  %-22s %d 条" % (k, v))
    print("\n样例 (合成值 vs 官方值):")
    for s in samples:
        print("  %-24s %-6s %-18s %-14r vs %r" % s)
else:
    print("所有字段完全一致")

sys.exit(0 if not diffcount else 1)
