# -*- coding: utf-8 -*-
"""
geo_encrypt.py  —— 复刻 Keep 的轨迹加密格式（encryptGeoPoints）

真实记录的 encryptGeoPoints 解开后是：
    base64( AES-128-CBC( gzip( JSON 点数组 ) ) )
    key = 56fe59;82g:d873c      iv = 2346892432920300      padding = PKCS7

点结构（32 个字段，字段名不可少，否则详情页/地图可能取不到值）：
    latitude longitude altitude pressure accuracyRadius
    timestamp(单位 0.1 秒)  unixTimestamp(毫秒)  isPause  crossKmMark
    currentTotalDistance currentPace locationType
    currentTotalCalories currentTotalSteps speed currentTotalDuration
    flags isStepPoint verticalAccuracy processLabel bearing
    ctuh ctud ctdh ctdd sr sa hs gctd gctt ss stepPoint pause

反推出这个格式后，服务端就会照我们给的轨迹画地图，而不是画默认的空轨迹。
"""
from __future__ import annotations

import base64
import gzip
import json
import math
from typing import Any, Dict, List, Optional, Sequence

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

# Keep 轨迹加密常量（AES-128-CBC / PKCS7，与 App 内一致）
KEY_HASH = "34dc37960e8b651a"                       # CrypLib.getCrypKey("Pl*Rxe76fx'fWWqR")
KEY = "".join(chr(ord(c) + 2) for c in KEY_HASH)     # -> 56fe59;82g:d873c
IV = "2346892432920300"

# ---------------------------------------------------------------- 坐标系
#
# 关键：Keep 的地图（高德底图）用 GCJ-02，手机 App 采集到的点本身就是 GCJ-02。
# FIT/GPX/TCX 里的经纬度是 GPS 原始 WGS-84。Keep 客户端做「文件导入」时会把
# WGS-84 转成 GCJ-02 再入库；而我们走 /pd/v5/sportlog 直传，geoPoints 里放什么
# 服务端就存什么，不做转换 —— 直接把 WGS-84 塞进去，地图就整体偏西南约 600~700m。
#
# 实测依据（2026-11-19_2.02km.fit）：
#   FIT 首点           30.428194, 114.257891   (WGS-84)
#   wgs84_to_gcj02 后  30.425682, 114.263291
#   Keep「文件导入」记录 crossKmPoints[0]  30.425682, 114.263291  ← 完全一致
#
_A = 6378245.0
_EE = 0.00669342162296594323


def _tf_lat(x: float, y: float) -> float:
    r = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    r += (160.0 * math.sin(y / 12.0 * math.pi) + 320 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return r


def _tf_lon(x: float, y: float) -> float:
    r = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    r += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return r


def out_of_china(lat: float, lon: float) -> bool:
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def wgs84_to_gcj02(lat: float, lon: float) -> tuple:
    """GPS 原始坐标 -> 国内地图坐标（高德/腾讯/Keep 底图）"""
    if out_of_china(lat, lon):
        return lat, lon
    dlat = _tf_lat(lon - 105.0, lat - 35.0)
    dlon = _tf_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlon = (dlon * 180.0) / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return lat + dlat, lon + dlon


def gcj02_to_wgs84(lat: float, lon: float) -> tuple:
    """反解，只用于校验/回读，精度约 1m"""
    if out_of_china(lat, lon):
        return lat, lon
    mlat, mlon = wgs84_to_gcj02(lat, lon)
    return lat * 2 - mlat, lon * 2 - mlon


COORD_MODES = ("wgs84_to_gcj02", "none", "gcj02_to_wgs84")


def to_map_coord(lat: float, lon: float, mode: str = "wgs84_to_gcj02") -> tuple:
    if mode == "wgs84_to_gcj02":
        return wgs84_to_gcj02(lat, lon)
    if mode == "gcj02_to_wgs84":
        return gcj02_to_wgs84(lat, lon)
    return lat, lon


# ---------------------------------------------------------------- 加解密

def encrypt_geopoints(points: Sequence[Dict[str, Any]]) -> str:
    """点数组 -> base64(AES(gzip(json)))"""
    raw = json.dumps(points, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    comp = gzip.compress(raw, compresslevel=6, mtime=0)
    cipher = AES.new(KEY.encode(), AES.MODE_CBC, IV.encode())
    return base64.b64encode(cipher.encrypt(pad(comp, 16))).decode()


def decrypt_geopoints(blob: str) -> List[Dict[str, Any]]:
    """base64(AES(gzip(json))) -> 点数组（校验/调试用）"""
    raw = base64.b64decode(blob + "=" * (-len(blob) % 4))
    plain = AES.new(KEY.encode(), AES.MODE_CBC, IV.encode()).decrypt(raw)
    import zlib
    d = zlib.decompressobj(31)          # 31 = gzip，容忍尾部 PKCS7 冗余
    return json.loads(d.decompress(plain).decode("utf-8"))

# ---------------------------------------------------------------- 工具

def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def cadence_for(pace_sec_per_km: float) -> int:
    """按配速推一个自洽的步频（速度 = 步频 × 步幅，慢跑必然低频小步幅）"""
    pace = pace_sec_per_km or 0
    if pace <= 240: return 186
    if pace <= 270: return 182
    if pace <= 300: return 178
    if pace <= 330: return 174
    if pace <= 360: return 170
    if pace <= 390: return 166
    if pace <= 420: return 162
    if pace <= 480: return 158
    if pace <= 540: return 152
    return 146


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0

# ---------------------------------------------------------------- 城市反查

# 离线城市表（够覆盖常见跑步城市；命中不了就退回省会/省级默认值）
_CITIES = [
    ("武汉市", "湖北省", "027", 30.5928, 114.3055),
    ("北京市", "北京市", "010", 39.9042, 116.4074),
    ("上海市", "上海市", "021", 31.2304, 121.4737),
    ("广州市", "广东省", "020", 23.1291, 113.2644),
    ("深圳市", "广东省", "0755", 22.5431, 114.0579),
    ("杭州市", "浙江省", "0571", 30.2741, 120.1551),
    ("南京市", "江苏省", "025", 32.0603, 118.7969),
    ("成都市", "四川省", "028", 30.5728, 104.0668),
    ("重庆市", "重庆市", "023", 29.5630, 106.5516),
    ("西安市", "陕西省", "029", 34.3416, 108.9398),
    ("长沙市", "湖南省", "0731", 28.2282, 112.9388),
    ("郑州市", "河南省", "0371", 34.7466, 113.6254),
    ("天津市", "天津市", "022", 39.3434, 117.3616),
    ("苏州市", "江苏省", "0512", 31.2989, 120.5853),
    ("青岛市", "山东省", "0532", 36.0671, 120.3826),
    ("济南市", "山东省", "0531", 36.6512, 117.1201),
    ("合肥市", "安徽省", "0551", 31.8206, 117.2272),
    ("福州市", "福建省", "0591", 26.0745, 119.2965),
    ("厦门市", "福建省", "0592", 24.4798, 118.0894),
    ("南昌市", "江西省", "0791", 28.6820, 115.8579),
    ("昆明市", "云南省", "0871", 25.0389, 102.7183),
    ("贵阳市", "贵州省", "0851", 26.6470, 106.6302),
    ("南宁市", "广西壮族自治区", "0771", 22.8170, 108.3665),
    ("石家庄市", "河北省", "0311", 38.0428, 114.5149),
    ("太原市", "山西省", "0351", 37.8706, 112.5489),
    ("沈阳市", "辽宁省", "024", 41.8057, 123.4315),
    ("大连市", "辽宁省", "0411", 38.9140, 121.6147),
    ("长春市", "吉林省", "0431", 43.8171, 125.3235),
    ("哈尔滨市", "黑龙江省", "0451", 45.8038, 126.5350),
    ("呼和浩特市", "内蒙古自治区", "0471", 40.8424, 111.7490),
    ("银川市", "宁夏回族自治区", "0951", 38.4872, 106.2309),
    ("兰州市", "甘肃省", "0931", 36.0611, 103.8343),
    ("西宁市", "青海省", "0971", 36.6171, 101.7782),
    ("乌鲁木齐市", "新疆维吾尔自治区", "0991", 43.8256, 87.6168),
    ("拉萨市", "西藏自治区", "0891", 29.6520, 91.1721),
    ("海口市", "海南省", "0898", 20.0444, 110.1999),
    ("无锡市", "江苏省", "0510", 31.4912, 120.3119),
    ("宁波市", "浙江省", "0574", 29.8683, 121.5440),
    ("温州市", "浙江省", "0577", 27.9938, 120.6994),
    ("东莞市", "广东省", "0769", 23.0207, 113.7518),
    ("佛山市", "广东省", "0757", 23.0219, 113.1214),
    ("珠海市", "广东省", "0756", 22.2710, 113.5767),
    ("泉州市", "福建省", "0595", 24.8741, 118.6757),
    ("常州市", "江苏省", "0519", 31.8107, 119.9740),
    ("徐州市", "江苏省", "0516", 34.2058, 117.2840),
    ("烟台市", "山东省", "0535", 37.4638, 121.4479),
    ("洛阳市", "河南省", "0379", 34.6197, 112.4540),
    ("襄阳市", "湖北省", "0710", 32.0090, 112.1224),
    ("宜昌市", "湖北省", "0717", 30.6919, 111.2865),
]

# 湖北省内区县（这批数据在武汉洪山区，做到区级更自然）
_WUHAN_DISTRICTS = [
    ("洪山区", "420111", 30.4700, 114.3300),
    ("武昌区", "420106", 30.5539, 114.3162),
    ("江汉区", "420103", 30.6014, 114.2707),
    ("江岸区", "420102", 30.6000, 114.3090),
    ("硚口区", "420104", 30.5695, 114.2117),
    ("汉阳区", "420105", 30.5541, 114.2189),
    ("青山区", "420107", 30.6396, 114.3855),
    ("东西湖区", "420112", 30.6200, 114.1370),
    ("蔡甸区", "420114", 30.5820, 114.0290),
    ("江夏区", "420115", 30.3000, 114.3100),
    ("黄陂区", "420116", 30.8810, 114.3750),
    ("新洲区", "420117", 30.8410, 114.8010),
    ("汉南区", "420113", 30.3090, 114.0840),
]


def resolve_region(lat: float, lon: float, start_lat: float, start_lon: float) -> Dict[str, Any]:
    """按最近城市粗判省市（不联网）。误差只在个别边界处，不影响地图。"""
    best = min(_CITIES, key=lambda c: haversine(lat, lon, c[3], c[4]))
    city, prov, code = best[0], best[1], best[2]
    district, dcode = "", ""
    if city == "武汉市":
        d = min(_WUHAN_DISTRICTS, key=lambda x: haversine(lat, lon, x[2], x[3]))
        if haversine(lat, lon, d[2], d[3]) < 25000:
            district, dcode = d[0], d[1]
    return {
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "country": "中国",
        "nationCode": "156",
        "province": prov,
        "city": city,
        "cityCode": code,
        "district": district,
        "districtCode": dcode,
        "startLatitude": round(start_lat, 6),
        "startLongitude": round(start_lon, 6),
    }

# ---------------------------------------------------------------- 点数生成

def _blank_point() -> Dict[str, Any]:
    return {
        "latitude": 0.0, "longitude": 0.0, "altitude": 0.0,
        "pressure": 0.0, "accuracyRadius": 0.0,
        "timestamp": 0, "unixTimestamp": 0,
        "isPause": False, "crossKmMark": 0,
        "currentTotalDistance": 0.0, "currentPace": 0, "locationType": 1,
        "currentTotalCalories": 0.0, "currentTotalSteps": 0,
        "speed": 0.0, "currentTotalDuration": 0.0,
        "flags": None, "isStepPoint": False, "verticalAccuracy": 0.0,
        "processLabel": 0, "bearing": 0.0,
        "ctuh": None, "ctud": None, "ctdh": None, "ctdd": None,
        "sr": None, "sa": None, "hs": None, "gctd": None, "gctt": None, "ss": None,
        "stepPoint": False, "pause": False,
    }


def build_points(track, weight_kg: float = 65.0,
                 max_gap_s: float = 12.0, target_gap_s: float = 9.0,
                 coord: str = "wgs84_to_gcj02",
                 cadence: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Track -> 加密轨迹点数组。
    - 保持原始点的时间与距离累计（配速才不会被拉偏）
    - 首尾各补一个 pause 点，和真实记录一致（末点 isPause=true）
    - 超过 max_gap_s 的空档线性插值补齐，避免地图出现断线
    - coord: 经纬度写入前做的坐标系处理，默认 wgs84_to_gcj02（国内地图必需）
             **距离/配速仍按原始坐标算**，只改写入的经纬度，不影响里程
    - cadence: 总步频（双脚，步/分）。传入时用它与请求体的 averageCadence 对齐，
             保证 currentTotalSteps 与 steps 自洽；不传则按配速分档估算
    """
    pts = list(track.points)
    if not pts:
        return []
    t0 = pts[0].t
    duration = max(1.0, (pts[-1].t - t0) or track.duration)

    # 1) 插值补洞
    filled = [pts[0]]
    for prev, cur in zip(pts, pts[1:]):
        gap = cur.t - prev.t
        if gap > max_gap_s:
            n = int(gap // target_gap_s)
            for k in range(1, n):
                r = k / n
                lat = prev.lat + (cur.lat - prev.lat) * r
                lon = prev.lon + (cur.lon - prev.lon) * r
                ele = (prev.ele or 0) + ((cur.ele or 0) - (prev.ele or 0)) * r
                from track_parser import TrackPoint
                filled.append(TrackPoint(t=prev.t + gap * r, lat=lat, lon=lon,
                                         ele=ele, hr=None, dist=None))
        filled.append(cur)

    # 2) 逐点累计
    CADENCE = int(cadence) if cadence and cadence > 0 else cadence_for(track.avg_pace_sec_per_km)
    cum = 0.0
    out: List[Dict[str, Any]] = []
    kcal_per_m = 1.036 * weight_kg / 1000.0

    for i, p in enumerate(filled):
        if i:
            q = filled[i - 1]
            cum += haversine(q.lat, q.lon, p.lat, p.lon)
        elapsed = p.t - t0
        pace = int(elapsed / (cum / 1000.0)) if cum > 5 and elapsed > 0 else 0
        m_lat, m_lon = to_map_coord(p.lat, p.lon, coord)
        pt = _blank_point()
        pt.update({
            "latitude": round(m_lat, 6),
            "longitude": round(m_lon, 6),
            "altitude": round(float(p.ele or 0), 1),
            "timestamp": int(round(elapsed * 10)),          # 0.1 秒
            "unixTimestamp": int((t0 + elapsed) * 1000),
            "currentTotalDistance": round(cum, 1),
            "currentPace": pace if 150 <= pace <= 900 else 0,
            "currentTotalSteps": int(round(elapsed * CADENCE / 60.0)),
            "currentTotalCalories": round(cum * kcal_per_m, 1),
            "currentTotalDuration": round(elapsed, 1),
            "speed": round(cum / elapsed * 3.6, 1) if elapsed > 0 else 0.0,
            "bearing": round(bearing(filled[i - 1].lat, filled[i - 1].lon, p.lat, p.lon), 1) if i else 0.0,
        })
        out.append(pt)

    # 3) 首点标 pause（真实记录首点 isPause=false，末点 true）
    if out:
        out[-1]["isPause"] = True
        out[-1]["pause"] = True
        # 末点补一个终点标记点，保证地图收线
        last = dict(out[-1])
        last["isPause"] = True
        last["pause"] = True
        out.append(last)
    return out


def build_cross_km(points: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """每跨 1 km 打一个点，详情页的分段配速用它"""
    out: List[Dict[str, Any]] = []
    total = (points[-1]["currentTotalDistance"] if points else 0) or 0
    n = int(total // 1000)
    if n <= 0:
        return out
    idx = 0
    for km in range(1, n + 1):
        target = km * 1000.0
        while idx + 1 < len(points) and points[idx]["currentTotalDistance"] < target:
            idx += 1
        p = points[min(idx, len(points) - 1)]
        d = p["currentTotalDistance"] or 0
        t = p["currentTotalDuration"] or 0
        out.append({
            "id": None,
            "kmPace": int(t / (d / 1000.0)) if d > 0 else 0,
            "kmNO": km,
            "latitude": p["latitude"], "longitude": p["longitude"],
            "altitude": p["altitude"],
            "timestamp": p["timestamp"],
            "totalDistance": round(d, 1),
            "totalDuration": round(t, 1),
            "totalSteps": float(p["currentTotalSteps"]),
            "averagePointsNum": 0.0,
            "averageAccuracyRadius": 0.0,
            "totalCalories": int(p["currentTotalCalories"]),
            "averageHeartRate": 0,
            "stepFrequency": 0,
        })
    return out

# ---------------------------------------------------------------- 一键增强

def attach_geo(body: Dict[str, Any], track, weight_kg: float = 65.0,
               with_region: bool = True, coord: str = "wgs84_to_gcj02",
               cadence: Optional[int] = None) -> Dict[str, Any]:
    """
    给 /pd/v5/sportlog 的 body 补上轨迹，让详情页有地图、有分段配速。
    需要在 finalize_v5 之后调用（那时才有 total* 字段）。
    coord 默认把 WGS-84 转成 GCJ-02，否则地图整体偏移 600~700m。
    """
    # 步频优先用请求体里已归一的 averageCadence，保证轨迹累计步数与 steps 一致
    cad = cadence or body.get("averageCadence")
    pts = build_points(track, weight_kg=weight_kg, coord=coord, cadence=cad)
    if not pts:
        return body

    # ★ 关键：轨迹要放在 geoPoints，且值是「已经加密的密文」。
    #   服务端会解开它 → 重算 distance/pace/calorie/region/maxCurrentPace →
    #   再用自己的方式重新压缩加密写进 encryptGeoPoints。
    #   放进 encryptGeoPoints 会被丢弃；geoPoints 传明文会被再加密一次导致 App 解不开。
    body["geoPoints"] = encrypt_geopoints(pts)
    body["crossKmPoints"] = build_cross_km(pts)

    # 总距离以轨迹为准：服务端会用轨迹重算，若 body 里的总数与轨迹差太多会被判不一致
    cum = float(pts[-1]["currentTotalDistance"] or 0)
    if cum > 0:
        body["totalDistance"] = round(cum, 1)
        body["distance"] = round(cum, 1)
        dur = int(body.get("totalDuration") or body.get("duration") or 0)
        if dur:
            body["averageSpeed"] = round(cum / dur * 3.6, 2)

    # 下面这些服务端会从轨迹重算，传了也会被覆盖，所以只在缺失时补默认值
    body.pop("encryptGeoPoints", None)
    return body


if __name__ == "__main__":
    import sys, json as _json
    from track_parser import load_track

    path = sys.argv[1] if len(sys.argv) > 1 else "user_data/fit/2026-11-30_2.71km.fit"
    tr = load_track(path)
    pts = build_points(tr)
    blob = encrypt_geopoints(pts)
    back = decrypt_geopoints(blob)

    print(f"轨迹 {path}")
    print(f"  原始点 {len(tr.points)} → 加密点 {len(pts)}   blob {len(blob)} 字符")
    print(f"  往返校验: {'OK' if back == pts else 'FAIL'}  ({len(back)} 点)")
    print(f"  首点 {_json.dumps({k: pts[0][k] for k in ('timestamp','unixTimestamp','latitude','currentTotalDistance','currentPace','speed')}, ensure_ascii=False)}")
    print(f"  末点 {_json.dumps({k: pts[-1][k] for k in ('timestamp','currentTotalDistance','currentPace','isPause')}, ensure_ascii=False)}")
    ck = build_cross_km(pts)
    print(f"  公里点 {len(ck)} 个: {[c['kmPace'] for c in ck]}")
    print(f"  region {_json.dumps(resolve_region(pts[len(pts)//2]['latitude'], pts[len(pts)//2]['longitude'], pts[0]['latitude'], pts[0]['longitude']), ensure_ascii=False)}")
