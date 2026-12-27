#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OMM / CSV  ->  TLE 两行根数 转换器

用途: Celestrak 部分分组（例如 last-30-days）只提供 CSV(OMM) 格式、不提供 TLE，
      因为其中的星表号超过 99999，经典 TLE 的 5 位星表号字段放不下。
      本模块把 OMM 字段合成为标准 69 列 TLE，星表号 > 99999 时使用 Alpha-5 编码。

Alpha-5: 100000~339999 用 A~Z（去掉 I、O）作首位 + 4 位数字，例如 101517 -> A1517。

CLI:
    python omm_to_tle.py <input.csv> <output.tle>
"""
import csv
import datetime
import re
import sys
from decimal import Decimal

ALPHA5 = "ABCDEFGHJKLMNPQRSTUVWXYZ"   # 24 个字母，去掉 I 和 O


def tle_checksum(line68):
    total = 0
    for ch in line68:
        if ch.isdigit():
            total += int(ch)
        elif ch == '-':
            total += 1
    return total % 10


def alpha5(n):
    """星表号 -> TLE 5 字符字段。<=99999 直接补零；100000~339999 用 Alpha-5。"""
    if n <= 99999:
        return "%05d" % n
    if n > 339999:
        raise ValueError("星表号 %d 超出 Alpha-5 可表示范围" % n)
    idx = n // 10000 - 10
    return ALPHA5[idx] + "%04d" % (n % 10000)


def tle_exp(val):
    """浮点数 -> TLE 的 指数形式 (符号, 5位尾数, 指数符号, 指数位)。

    表示的数值 = ±0.尾数 × 10^指数
    """
    if val == 0:
        # Celestrak 官方 TLE 对零值写作 " 00000+0"
        return " ", "00000", "+", "0"
    sign = "-" if val < 0 else " "
    v = abs(val)
    exp = 0
    while v >= 1.0:
        v /= 10.0
        exp += 1
    while v < 0.1:
        v *= 10.0
        exp -= 1
    mant = int(round(v * 100000))
    if mant >= 100000:
        mant //= 10
        exp += 1
    if abs(exp) > 9:
        raise ValueError("指数 %d 超出 TLE 单数字位范围 (值=%r)" % (exp, val))
    return sign, "%05d" % mant, ("-" if exp < 0 else "+"), "%d" % abs(exp)


def angle(v):
    """角度归一到 [0,360)，并避免四舍五入后出现 360.0000。"""
    v = float(v) % 360.0
    if round(v, 4) >= 360.0:
        v = 0.0
    return v


def intl_designator(object_id):
    """OMM 的 OBJECT_ID（如 2026-268A）-> TLE 8 列国际编号（如 26268A  ）。"""
    m = re.match(r"^(\d{4})-(\d{3})([A-Za-z]*)$", object_id.strip())
    if not m:
        return object_id.strip()[:8].ljust(8)
    return (m.group(1)[-2:] + m.group(2) + m.group(3)).upper()[:8].ljust(8)


def epoch_field(iso):
    """ISO 时间 -> TLE 14 列历元 YYDDD.DDDDDDDD。"""
    s = iso.strip().replace("Z", "")
    dt = datetime.datetime.fromisoformat(s)
    doy = (dt - datetime.datetime(dt.year, 1, 1)).days + 1
    frac = (dt.hour * 3600 + dt.minute * 60 + dt.second
            + dt.microsecond / 1e6) / 86400.0
    f = int(round(frac * 1e8))
    if f >= 100000000:          # 进位到下一天
        f -= 100000000
        doy += 1
        if doy > (366 if (dt.year % 4 == 0 and (dt.year % 100 or dt.year % 400 == 0))
                  else 365):
            doy = 1
            dt = datetime.datetime(dt.year + 1, 1, 1)
    return "%02d%03d.%08d" % (dt.year % 100, doy, f)


def build_tle(row):
    """OMM 字典 -> (name, line1, line2)。"""
    name = (row.get("OBJECT_NAME") or "").strip()
    cat = int(row["NORAD_CAT_ID"])
    catf = alpha5(cat)

    cls = (row.get("CLASSIFICATION_TYPE") or "U").strip()[:1] or "U"
    ides = intl_designator(row.get("OBJECT_ID") or "")
    ep = epoch_field(row["EPOCH"])

    ndot = float(row.get("MEAN_MOTION_DOT") or 0.0)
    nddot = float(row.get("MEAN_MOTION_DDOT") or 0.0)
    bstar = float(row.get("BSTAR") or 0.0)
    etype = (row.get("EPHEMERIS_TYPE") or "0").strip()[:1] or "0"
    elset = int(row.get("ELEMENT_SET_NO") or 0)

    # ---- line 1 ----
    s1 = "1 %s%s %s %s " % (catf, cls, ides, ep)
    s1 += ("-" if ndot < 0 else " ") + ".%08d" % int(round(abs(ndot) * 1e8))
    s1 += " "
    a, b, c, d = tle_exp(nddot)
    s1 += a + b + c + d
    s1 += " "
    a, b, c, d = tle_exp(bstar)
    s1 += a + b + c + d
    s1 += " " + etype + " " + "%4d" % elset
    assert len(s1) == 68, "line1 长度 %d != 68: %r" % (len(s1), s1)
    l1 = s1 + str(tle_checksum(s1))

    # ---- line 2 ----
    inc = float(row["INCLINATION"])
    raan = angle(row["RA_OF_ASC_NODE"])
    ecc = float(row["ECCENTRICITY"])
    argp = angle(row["ARG_OF_PERICENTER"])
    ma = angle(row["MEAN_ANOMALY"])
    n = float(row["MEAN_MOTION"])
    rev = int(row.get("REV_AT_EPOCH") or 0)

    # 偏心率：CSV 给 8 位小数，官方 TLE 的 7 位是**截断**而非四舍五入，
    # 用 Decimal 避免二进制浮点误差导致多截/少截一位。
    ecc_i = int(Decimal(str(row["ECCENTRICITY"]).strip()) * Decimal(10000000))
    if ecc_i > 9999999:
        raise ValueError("偏心率 %r 超出 TLE 7 位字段" % row["ECCENTRICITY"])

    s2 = "2 %s " % catf
    s2 += "%8.4f" % inc + " "
    s2 += "%8.4f" % raan + " "
    s2 += "%07d" % ecc_i + " "
    s2 += "%8.4f" % argp + " "
    s2 += "%8.4f" % ma + " "
    s2 += "%11.8f" % n
    s2 += "%5d" % rev
    assert len(s2) == 68, "line2 长度 %d != 68: %r" % (len(s2), s2)
    l2 = s2 + str(tle_checksum(s2))

    return name, l1, l2


def csv_to_tle(csv_path, tle_path):
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    out, bad = [], []
    for r in rows:
        try:
            out.append(build_tle(r))
        except Exception as e:
            bad.append((r.get("OBJECT_NAME"), r.get("NORAD_CAT_ID"), str(e)))
    with open(tle_path, "w", encoding="utf-8", newline="\n") as f:
        for name, l1, l2 in out:
            if name:
                f.write(name + "\n")
            f.write(l1 + "\n")
            f.write(l2 + "\n")
    return out, bad


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python omm_to_tle.py <input.csv> <output.tle>", file=sys.stderr)
        sys.exit(2)
    recs, bad = csv_to_tle(sys.argv[1], sys.argv[2])
    print("转换 %d 条，失败 %d 条 -> %s" % (len(recs), len(bad), sys.argv[2]))
    for b in bad[:10]:
        print("  失败: %s (%s) %s" % b, file=sys.stderr)
    sys.exit(0 if recs else 1)
