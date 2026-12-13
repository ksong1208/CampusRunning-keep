#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sportlog_builder.py — 把 Track 转成 Keep /pd/v5/sportlog 的请求体

两种模式：
  1) --template real_sportlog.json（推荐）
     用 hook 抓到的一条真实上传体做模板，只替换时间/距离/轨迹/配速等动态字段，
     其余结构（schema / extendInfo / vendor 子字段 / 未知字段）原样保留
     → 服务端看到的记录结构与 App 自己生成的一致，来源标记天然是 KEEP_APP。

  2) 无模板（裸构造）
     按字符串池里出现的字段名拼一个最小体，能传但更容易被 isDoubtful 标记。

用法：
    python sportlog_builder.py demo.gpx --template real.json --out body.json
    python sportlog_builder.py demo.gpx --out body.json --start-now
"""

from __future__ import annotations

import json
import math
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .track_parser import Track, TrackPoint, load_track

# 运动类型 -> Keep 里的 sportType 取值（running/cycling/hiking 为字符串池实证）
SPORT_ALIAS = {
    "running": "running",
    "hiking": "hiking",
    "cycling": "cycling",
}


def _kcal(distance_m: float, duration_s: float, weight_kg: float = 65.0) -> int:
    """跑步能耗估算：约 1.036 kcal / (kg·km)"""
    km = distance_m / 1000.0
    if km <= 0:
        return 0
    return int(round(1.036 * weight_kg * km))


def _segments(points: List[TrackPoint], bucket_sec: int = 5) -> List[Dict[str, Any]]:
    """
    采样段：Keep 上传体的 segments 用来画配速曲线/心率曲线。
    这里按固定时间桶聚合，字段名沿用字符串池里的 startTime/speed/distance/heartRate。
    """
    if not points:
        return []
    segs = []
    t0 = points[0].t
    cur = []
    bucket = bucket_sec
    for p in points:
        cur.append(p)
        if p.t - t0 >= bucket:
            segs.append(_one_segment(cur, t0))
            t0 = p.t
            cur = []
    if cur:
        segs.append(_one_segment(cur, t0))
    return segs


def _one_segment(pts: List[TrackPoint], t0: float) -> Dict[str, Any]:
    d = (pts[-1].dist or 0) - (pts[0].dist or 0)
    dt = max(1e-3, pts[-1].t - pts[0].t)
    hr = [p.hr for p in pts if p.hr]
    return {
        "startTime": int(pts[0].t * 1000),
        "duration": int(round(dt)),
        "distance": int(round(d)),
        "speed": round(d / dt, 2),                    # m/s
        "pace": int(round(dt / (d / 1000.0))) if d > 0 else 0,
        "heartRate": int(sum(hr) / len(hr)) if hr else 0,
    }


def build_payload(track: Track,
                  start_ts: Optional[float] = None,
                  template: Optional[Dict[str, Any]] = None,
                  user_weight: float = 65.0,
                  device_model: str = "SM-PIXEL",
                  manufacturer: str = "samsung") -> Dict[str, Any]:
    pts = track.points
    if not pts:
        raise ValueError("轨迹为空")

    if start_ts is None:
        start_ts = pts[0].t
    shift = start_ts - pts[0].t
    pts = [TrackPoint(t=p.t + shift, lat=p.lat, lon=p.lon, ele=p.ele,
                      hr=p.hr, cad=p.cad, dist=p.dist) for p in pts]

    dur = int(round(pts[-1].t - pts[0].t))
    dist = float(pts[-1].dist or 0)
    pace = int(round(dur / (dist / 1000.0))) if dist > 0 else 0
    speed = round(dist / dur, 2) if dur else 0.0
    hrs = [p.hr for p in pts if p.hr]
    cads = [p.cad for p in pts if p.cad]

    dynamic = {
        "sportType": SPORT_ALIAS.get(track.sport, "running"),
        "startTime": int(pts[0].t * 1000),
        "endTime": int(pts[-1].t * 1000),
        "duration": dur,
        "distance": int(round(dist)),
        "calorie": _kcal(dist, dur, user_weight),
        "averagePace": pace,
        "averageSpeed": speed,
        "doneDate": datetime.fromtimestamp(pts[0].t, timezone.utc)
                              .astimezone().strftime("%Y-%m-%d"),
        "timeZone": "Asia/Shanghai",
        "deviceType": "android",
        "uploadTime": int(time.time() * 1000),
        "segments": _segments(pts),
        "vendor": {
            "source": "keep",
            "manufacturer": manufacturer,
            "deviceModel": device_model,
            "genre": "phone",
            "vendorRecordId": str(uuid.uuid4()),
        },
    }
    if hrs:
        dynamic["averageHeartRate"] = int(sum(hrs) / len(hrs))
        dynamic["maxHeartRate"] = int(max(hrs))
        dynamic["heartRates"] = [p.hr for p in pts if p.hr]
    if cads:
        dynamic["averageCadence"] = int(sum(cads) / len(cads))
        dynamic["steps"] = int(sum(cads) / 60.0 * dur)

    if template is None:
        return dynamic

    # ---- 用模板 + 动态字段覆盖（保留模板的未知字段） ----
    body = deepcopy(template)
    for k, v in dynamic.items():
        if k == "vendor" and isinstance(body.get("vendor"), dict):
            body["vendor"].update(v)
        else:
            body[k] = v
    return body


def attach_track(body: Dict[str, Any], track: Track, max_points: int = 500) -> Dict[str, Any]:
    """
    把轨迹点塞进上传体。Keep 里轨迹字段名有多种可能（trace/points/trackPoints），
    这里按最常见的三种同时写，服务端只认其中一个，多余字段会被忽略。

    注意：/pd/v5/sportlog 实测**不需要**轨迹点，传了也会被忽略（服务端自己用
    encryptGeoPoints / region 存位置）。真正必须的是 finalize_v5() 里那套字段。
    """
    pts = track.points
    step = max(1, len(pts) // max_points)
    sampled = pts[::step]
    arr = [[round(p.lat, 6), round(p.lon, 6), int(p.t * 1000),
            round(p.ele or 0, 1)] for p in sampled]
    body.setdefault("trace", arr)
    body.setdefault("trackPoints", arr)
    body.setdefault("points", arr)
    return body


# 运动类型映射：Keep 服务端认 activityType / dataType / workoutName 三件套
SPORT_V5 = {
    "run":     ("run",      "outdoorRunning", "户外跑步"),
    "running": ("run",      "outdoorRunning", "户外跑步"),
    "walk":    ("walk",     "outdoorWalking", "户外行走"),
    "walking": ("walk",     "outdoorWalking", "户外行走"),
    "ride":    ("ride",     "outdoorCycling", "户外骑行"),
    "cycling": ("ride",     "outdoorCycling", "户外骑行"),
    "indoor_run": ("run",   "indoorRunning",  "室内跑步"),
}


def finalize_v5(body: Dict[str, Any], track: Track, user_id: str = "") -> Dict[str, Any]:
    """把 build_payload 的结果改成 /pd/v5/sportlog 真正接受的形状。

    实测（2026-11-30，9.1.140）：
      - 字段叫 sportType 时代码 404405「未知的training type」
      - 换成 activityType + dataType + workoutName + status=20 + total* 系列 → ok:true
      - distance 字段服务端不认，要用 totalDistance（float，米）
      - averageSpeed 单位是 km/h（不是 m/s）
      - 轨迹点（trace/points/trackPoints）不需要，传了也被忽略
      - device / deviceModel 由**请求头**决定（x-model / x-manufacturer），body 里的 vendor 被忽略
    """
    b = dict(body)
    for k in ("sportType", "points", "trackPoints", "trace", "deviceType"):
        b.pop(k, None)

    dur = int(b.get("duration") or 0)
    dist = float(b.get("distance") or 0)
    act, dtype, wname = SPORT_V5.get(
        str(getattr(track, "sport", "running")).lower(), SPORT_V5["running"])

    rid = str(uuid.uuid4()).replace("-", "")[:24]

    # 步频 / 步数 / 步幅口径统一：
    #   FIT、TCX 的 record.cadence（以及 gpx 的 cad）是**单脚步频** 75~95，
    #   而 Keep 的 averageCadence 是**总步频**（双脚合计 150~190）。
    #   直接透传会让 Keep 显示「步频 81、步幅 1.68 m」这种明显不成立的数据
    #   （步幅 = 距离 ÷ 步数，步数少一半 → 步幅大一倍）。
    cad = float(b.get("averageCadence") or 0)
    if 0 < cad < 110:          # 明显是单脚步频，换算成双脚
        cad *= 2.0
    if cad <= 0 and dur > 0 and dist > 0:
        from .geo_encrypt import cadence_for
        cad = float(cadence_for(dur / (dist / 1000.0)))   # 按配速补一个自洽值
    if cad > 0:
        b["averageCadence"] = int(round(cad))

    # 步数一律用「总步频 × 时长」重算，保证 steps = cadence × duration / 60，
    # 这样 Keep 用 totalDistance / totalSteps 反推的步幅才落在 0.6~1.2 m 的合理区间。
    if dur > 0 and cad > 0:
        steps = int(round(cad * dur / 60.0))
    else:
        steps = int(b.get("totalSteps") or b.get("steps") or 0)

    # 累计爬升 / 下降：FIT/GPX/TCX 里的 altitude 必须自己算完再上报。
    # 服务端**不会**从 geoPoints 的 altitude 反推（实测已带海拔的轨迹上传后
    # accumulativeUpliftedHeight 仍是 0.0），只能把值写在这三个字段里。
    try:
        from .track_parser import climb_stats
        gain, loss = climb_stats(track.points)
    except Exception:
        gain, loss = 0.0, 0.0

    b.update({
        "activityType": act,
        "dataType": dtype,
        "subtype": "normal",
        "workoutName": wname,
        "status": 20,
        "secondDuration": dur,
        "totalDistance": dist,
        "totalDuration": dur,
        "totalCalories": int(b.get("calorie") or 0),
        "totalSteps": steps,
        "averageSpeed": round(dist / dur * 3.6, 2) if dur else 0.0,
        "accumulativeUpliftedHeight": float(int(round(gain))),
        "accumulativeClimbingDistance": 0.0,
        "baselineAltitude": 0.0,
        "flags": [421, 90],
        "schema": f"keep://runninglogs/{user_id}_{rid}_rn" if user_id else f"keep://runninglogs/{rid}_rn",
    })
    # 注意：duration / distance / calorie / steps 必须保留 —— 删掉会 404408「训练记录时长为零」
    b["steps"] = steps
    # 下降没有独立字段，Keep 只展示「累计爬升」；loss 不外发，留日志核对用
    track.climb_loss = loss  # type: ignore[attr-defined]
    return b


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("track")
    ap.add_argument("--template", help="hook 到的真实 sportlog 请求体 json")
    ap.add_argument("--out", default="sportlog_body.json")
    ap.add_argument("--start-now", action="store_true", help="把开始时间改成现在（结束=现在）")
    ap.add_argument("--start", help="指定开始时间 ISO8601，例如 2026-11-30T07:00:00+08:00")
    ap.add_argument("--weight", type=float, default=65.0)
    ap.add_argument("--device-model", default="SM-PIXEL")
    ap.add_argument("--manufacturer", default="samsung")
    a = ap.parse_args()

    tr = load_track(a.track)
    tpl = None
    if a.template:
        tpl = json.load(open(a.template, encoding="utf-8"))
        if isinstance(tpl, dict) and "data" in tpl and isinstance(tpl["data"], dict):
            tpl = tpl["data"]
    start = None
    if a.start:
        start = datetime.fromisoformat(a.start).timestamp()
    elif a.start_now:
        start = time.time() - tr.duration

    body = build_payload(tr, start_ts=start, template=tpl,
                         user_weight=a.weight, device_model=a.device_model,
                         manufacturer=a.manufacturer)
    body = attach_track(body, tr, max_points=500)

    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        "out": a.out,
        "sportType": body.get("sportType"),
        "duration_s": body.get("duration"),
        "distance_m": body.get("distance"),
        "avg_pace": body.get("averagePace"),
        "vendor_source": body.get("vendor", {}).get("source"),
        "keys": len(body),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
