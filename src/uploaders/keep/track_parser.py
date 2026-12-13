#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
track_parser.py — 把 .gpx / .tcx / .fit / .zip 统一解析成可回放的时间序列

用法（库）：
    from track_parser import load_track
    tr = load_track("route.gpx")
    tr.summary()

用法（CLI）：
    python track_parser.py route.gpx            # 打印摘要
    python track_parser.py route.gpx --json out.json
    python track_parser.py routes.zip           # zip 内自动找第一个轨迹文件
    python track_parser.py --demo demo.gpx      # 生成一条测试用轨迹
"""

from __future__ import annotations

import io
import json
import math
import os
import zipfile
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from xml.etree import ElementTree as ET

# ----------------------------------------------------------------------------
# 数据模型
# ----------------------------------------------------------------------------
@dataclass
class TrackPoint:
    t: float                 # Unix 秒（UTC）
    lat: float
    lon: float
    ele: Optional[float] = None
    hr: Optional[int] = None
    cad: Optional[int] = None
    dist: Optional[float] = None      # 累计米（文件自带则用，否则自算）


@dataclass
class Track:
    points: List[TrackPoint] = field(default_factory=list)
    sport: str = "running"
    name: str = ""
    source_format: str = ""

    # ---- 派生量 -------------------------------------------------------
    @property
    def start_ts(self) -> float:
        return self.points[0].t if self.points else 0.0

    @property
    def duration(self) -> float:
        return (self.points[-1].t - self.points[0].t) if len(self.points) > 1 else 0.0

    @property
    def distance(self) -> float:
        """累计距离（米），优先用文件自带 dist"""
        if not self.points:
            return 0.0
        if self.points[-1].dist:
            return self.points[-1].dist
        total = 0.0
        for a, b in zip(self.points, self.points[1:]):
            total += haversine(a.lat, a.lon, b.lat, b.lon)
        return total

    @property
    def avg_pace_sec_per_km(self) -> float:
        d = self.distance / 1000.0
        return self.duration / d if d > 0 else 0.0

    def summary(self) -> dict:
        return {
            "format": self.source_format,
            "sport": self.sport,
            "points": len(self.points),
            "start": datetime.fromtimestamp(self.start_ts, timezone.utc).isoformat(),
            "duration_s": round(self.duration, 1),
            "distance_m": round(self.distance, 1),
            "avg_pace": fmt_pace(self.avg_pace_sec_per_km),
            "has_hr": any(p.hr for p in self.points),
            "has_cad": any(p.cad for p in self.points),
            "has_ele": any(p.ele is not None for p in self.points),
        }

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"summary": self.summary(),
                       "points": [asdict(p) for p in self.points]},
                      f, ensure_ascii=False, indent=1)


def fmt_pace(sec_per_km: float) -> str:
    if not sec_per_km or sec_per_km <= 0:
        return "--"
    m, s = divmod(int(round(sec_per_km)), 60)
    return f"{m}'{s:02d}\""


def haversine(lat1, lon1, lat2, lon2) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


# ----------------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------------
def _iso_to_ts(s: str) -> float:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # 兼容 2024-05-01T08:00:00.000+08:00 / 无时区
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        dt = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _tag(e: ET.Element) -> str:
    return e.tag.split("}")[-1]


def _find_all(root: ET.Element, name: str):
    return [e for e in root.iter() if _tag(e) == name]


def _child_text(e: ET.Element, name: str) -> Optional[str]:
    for c in e:
        if _tag(c) == name:
            return (c.text or "").strip()
    return None


# ----------------------------------------------------------------------------
# GPX
# ----------------------------------------------------------------------------
def parse_gpx(path_or_bytes) -> Track:
    data = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    root = ET.fromstring(data)
    trk = Track(source_format="gpx", name="")
    # 轨迹名
    for e in root.iter():
        if _tag(e) == "trk":
            nm = _child_text(e, "name")
            if nm:
                trk.name = nm
            break
    # 运动类型（部分导出带 <type>，Garmin 用 activity 命名）
    for e in root.iter():
        if _tag(e) == "type" and (e.text or "").strip():
            trk.sport = normalize_sport(e.text)
            break

    pts: List[TrackPoint] = []
    for trkpt in _find_all(root, "trkpt"):
        lat = float(trkpt.get("lat")); lon = float(trkpt.get("lon"))
        tp = TrackPoint(t=0.0, lat=lat, lon=lon)
        for c in trkpt:
            n = _tag(c); v = (c.text or "").strip()
            if n == "time" and v:
                tp.t = _iso_to_ts(v)
            elif n == "ele" and v:
                tp.ele = float(v)
            elif n in ("hr", "heartrate"):
                tp.hr = int(float(v))
        # Garmin 扩展：gpxtpx:TrackPointExtension/hr, cad
        for e in trkpt.iter():
            n = _tag(e); v = (e.text or "").strip()
            if n == "hr" and v and not tp.hr:
                tp.hr = int(float(v))
            elif n in ("cad", "cadence") and v:
                tp.cad = int(float(v))
        pts.append(tp)

    # 无 <trkpt> 时退化为 <rtept>
    if not pts:
        for rtept in _find_all(root, "rtept"):
            tp = TrackPoint(t=0.0, lat=float(rtept.get("lat")), lon=float(rtept.get("lon")))
            for c in rtept:
                if _tag(c) == "time" and (c.text or "").strip():
                    tp.t = _iso_to_ts(c.text)
            pts.append(tp)

    trk.points = _fill_missing_time(_fill_distance(pts))
    return trk


# ----------------------------------------------------------------------------
# TCX
# ----------------------------------------------------------------------------
def parse_tcx(path_or_bytes) -> Track:
    data = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    root = ET.fromstring(data)
    trk = Track(source_format="tcx")
    for e in root.iter():
        if _tag(e) == "Activity" and e.get("Sport"):
            trk.sport = normalize_sport(e.get("Sport"))
            break

    pts: List[TrackPoint] = []
    for tp_el in _find_all(root, "Trackpoint"):
        tp = TrackPoint(t=0.0, lat=float("nan"), lon=float("nan"))
        for c in tp_el:
            n = _tag(c); v = (c.text or "").strip()
            if n == "Time" and v:
                tp.t = _iso_to_ts(v)
            elif n == "Position":
                lat = _child_text(c, "LatitudeDegrees")
                lon = _child_text(c, "LongitudeDegrees")
                if lat and lon:
                    tp.lat, tp.lon = float(lat), float(lon)
            elif n == "AltitudeMeters" and v:
                tp.ele = float(v)
            elif n == "DistanceMeters" and v:
                tp.dist = float(v)
            elif n == "HeartRateBpm" and v:
                tp.hr = int(float(_child_text(c, "Value") or v))
            elif n == "Cadence" and v:
                tp.cad = int(float(v))
        if not math.isnan(tp.lat):
            pts.append(tp)

    trk.points = _fill_missing_time(_fill_distance(pts))
    return trk


# ----------------------------------------------------------------------------
# FIT
# ----------------------------------------------------------------------------
def parse_fit(path_or_bytes) -> Track:
    import fitdecode
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    trk = Track(source_format="fit")
    pts: List[TrackPoint] = []
    with fitdecode.FitReader(src) as fit:
        for frame in fit:
            if not isinstance(frame, fitdecode.FitDataMessage):
                continue
            if frame.name == "session":
                s = frame.get_value("sport", fallback=None)
                if s:
                    trk.sport = normalize_sport(str(s))
            if frame.name != "record":
                continue
            lat = frame.get_value("position_lat", fallback=None)
            lon = frame.get_value("position_long", fallback=None)
            ts = frame.get_value("timestamp", fallback=None)
            if lat is None or lon is None or ts is None:
                continue
            tp = TrackPoint(
                t=ts.timestamp() if hasattr(ts, "timestamp") else float(ts),
                lat=lat * (180.0 / 2 ** 31),      # semicircles -> degrees
                lon=lon * (180.0 / 2 ** 31),
                ele=(frame.get_value("enhanced_altitude", fallback=None)
                     or frame.get_value("altitude", fallback=None)),
                hr=frame.get_value("heart_rate", fallback=None),
                cad=frame.get_value("cadence", fallback=None),
                dist=frame.get_value("distance", fallback=None),
            )
            pts.append(tp)
    trk.points = _fill_missing_time(_fill_distance(pts))
    return trk


# ----------------------------------------------------------------------------
# 通用
# ----------------------------------------------------------------------------
def normalize_sport(s: str) -> str:
    s = (s or "").lower()
    if any(k in s for k in ("run", "jog", "跑步")):
        return "running"
    if any(k in s for k in ("hik", "walk", "徒步", "行走")):
        return "hiking"
    if any(k in s for k in ("cycl", "bike", "biking", "骑行")):
        return "cycling"
    return s or "running"


def _fill_distance(pts: List[TrackPoint]) -> List[TrackPoint]:
    """补累计距离；已有 dist 的沿用文件值"""
    acc = 0.0
    have = all(p.dist is not None for p in pts if p.dist)
    for i, p in enumerate(pts):
        if p.dist is not None and p.dist > 0:
            acc = p.dist
            continue
        if i == 0:
            p.dist = 0.0
        else:
            acc += haversine(pts[i - 1].lat, pts[i - 1].lon, p.lat, p.lon)
            p.dist = acc
    return pts


def climb_stats(points: List[TrackPoint]) -> Tuple[float, float]:
    """累计爬升 / 下降（米），复刻 Keep 文件导入的算法：逐点正/负增量直接累加，不做平滑。

    实测依据：2026-11-19_2.02km.fit 被 Keep「文件导入」后服务端给出
    accumulativeUpliftedHeight=39.0，而该文件 96 个点的正向增量原始和为 39.4
    （任何带阈值/平滑的算法都只有 8~12），说明导入器就是裸加正向差再取整。
    """
    eles = [float(p.ele) for p in points if p.ele is not None]
    if len(eles) < 2:
        return 0.0, 0.0
    gain = loss = 0.0
    for a, b in zip(eles, eles[1:]):
        d = b - a
        if d > 0:
            gain += d
        else:
            loss -= d
    return round(gain, 1), round(loss, 1)


def _fill_missing_time(pts: List[TrackPoint]) -> List[TrackPoint]:
    """文件没有时间戳时，按 6'00"/km 估算一条时间轴"""
    if not pts:
        return pts
    if all(p.t > 0 for p in pts):
        return pts
    t = pts[0].t or datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    for p in pts:
        p.t = t
        t += 6.0 * 60 / 1000 * 50          # 每点 50m、6'00"/km -> 18s? 用距离更准
    # 用距离重算
    t = pts[0].t
    for i, p in enumerate(pts):
        if i == 0:
            continue
        d = p.dist - pts[i - 1].dist
        p.t = t + d / (1000 / 360.0)       # 6'00"/km = 10 km/h = 2.78 m/s
        t = p.t
    return pts


def load_track(path: str) -> Track:
    """自动识别 gpx / tcx / fit / zip"""
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.lower().endswith((".gpx", ".tcx", ".fit")):
                    return load_track_bytes(z.read(n), n)
        raise ValueError("zip 内没有 gpx/tcx/fit")
    with open(path, "rb") as f:
        return load_track_bytes(f.read(), path)


def load_track_bytes(data: bytes, name: str = "") -> Track:
    low = name.lower()
    if low.endswith(".fit") or (len(data) > 12 and data[8:12] == b".FIT"):
        return parse_fit(data)
    if low.endswith(".tcx"):
        return parse_tcx(data)
    if low.endswith(".gpx"):
        return parse_gpx(data)

    # 扩展名缺失时按内容嗅探
    head = data[:4096]
    if b"<TrainingCenterDatabase" in head:
        return parse_tcx(data)
    if b"<gpx" in head or b"<trkpt" in head:
        return parse_gpx(data)
    if head.lstrip().startswith(b"<"):
        try:
            return parse_gpx(data)
        except Exception:
            return parse_tcx(data)
    return parse_fit(data)


# ----------------------------------------------------------------------------
# demo 轨迹生成（无真实文件时自测用）
# ----------------------------------------------------------------------------
def make_demo_gpx(path: str, km: float = 2.0, pace: float = 312.0,
                  start: Optional[datetime] = None, lat0: float = 39.9042,
                  lon0: float = 116.4074) -> None:
    """生成一条约 km 公里、指定配速的环形轨迹（每 5 秒一个点）"""
    start = start or datetime(2026, 11, 30, 7, 0, 0, tzinfo=timezone.utc)
    speed = 1000.0 / pace                     # m/s
    dt = 5.0
    total = km * 1000.0
    n = int(total / (speed * dt))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="demo" xmlns="http://www.topografix.com/GPX/1/1">',
             "<trk><name>demo</name><type>running</type><trkseg>"]
    d = 0.0
    for i in range(n + 1):
        ang = (d / 1000.0) / 3.0            # 半径 3km 的圆弧
        lat = lat0 + (3.0 / 111.32) * math.sin(ang)
        lon = lon0 + (3.0 / (111.32 * math.cos(math.radians(lat0)))) * math.cos(ang)
        ts = start.timestamp() + i * dt
        ele = 45 + 8 * math.sin(ang * 3)
        hr = 145 + int(8 * math.sin(i / 40.0))
        lines.append(
            f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}">'
            f'<ele>{ele:.1f}</ele><time>{datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")}</time>'
            f'<extensions><gpxtpx:TrackPointExtension xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
            f'<gpxtpx:hr>{hr}</gpxtpx:hr><gpxtpx:cad>{170 + (i % 5)}</gpxtpx:cad>'
            f"</gpxtpx:TrackPointExtension></extensions></trkpt>")
        d += speed * dt
    lines += ["</trkseg></trk></gpx>"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", help="gpx/tcx/fit/zip 路径")
    ap.add_argument("--json", help="导出解析结果到 json")
    ap.add_argument("--demo", help="生成 demo gpx 到该路径")
    ap.add_argument("--km", type=float, default=2.0)
    ap.add_argument("--pace", type=float, default=312.0, help="秒/公里")
    a = ap.parse_args()

    if a.demo:
        make_demo_gpx(a.demo, a.km, a.pace)
        print("demo written:", a.demo)

    if a.file:
        tr = load_track(a.file)
        print(json.dumps(tr.summary(), ensure_ascii=False, indent=2))
        print("first 3 points:", [asdict(p) for p in tr.points[:3]])
        if a.json:
            tr.to_json(a.json)
            print("json ->", a.json)
