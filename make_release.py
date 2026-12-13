#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_release.py —— 把 dist/CampusRunningGenerator 打成可分发的 zip

排除运行期产物（output/、desktop.log、config/keep 里的登录态），
附带一份使用说明，输出到 release/CampusRunning-<版本>-win-x64.zip。

用法：python make_release.py
"""
from __future__ import annotations

import os
import re
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "dist", "CampusRunningGenerator")
OUT_DIR = os.path.join(HERE, "release")

DROP_DIRS = {"output", "__pycache__", "keep"}
DROP_FILES = {"desktop.log", "device_id.txt", "uploaded.csv", "real_headers.json"}
DROP_SUFFIX = (".log",)


def version() -> str:
    s = open(os.path.join(HERE, "src", "__init__.py"), encoding="utf-8").read()
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', s, re.MULTILINE)
    return m.group(1) if m else "0.0.0"


README = """校园跑步数据生成器 {ver} · Windows x64
==================================================

一、启动
  1. 整个文件夹解压后再运行，不要只拷 exe
  2. 双击 CampusRunningGen.exe        → 桌面窗口（pywebview）
     CampusRunningGenCLI.exe          → 命令行版
  3. 首次启动会弹「Windows 已保护你的电脑」：更多信息 → 仍要运行
     （程序未做数字签名，属正常提示）

二、生成记录
  界面里选轨迹、填日期与公里数 → 生成并查看结果。
  默认输出 FIT（Keep 的「运动数据文件导入」对 FIT 支持步频/步数，TCX 不支持）。

三、直接上传到 Keep（新增）
  生成结果预览右上角有「上传到 Keep」，不用再下载文件手动导入：
    1. 点「读取登录态」
       程序通过 adb 从已 root 的模拟器直接读 Keep 私有目录里的长效 JWT，
       约 5 秒，不抓包、不装证书、不设代理
       · MuMu：设置 → 其他 → 打开 ROOT 权限 + ADB 调试，重启模拟器
       · Keep 需已登录，并完整打开过一次
    2. 显示 ✓ 与到期日后，点「开始上传」
    3. 弹窗逐条打印结果；同一日期重复会跳过

  命令行同样支持：
    CampusRunningGenCLI.exe upload --grab-auth --check    只读登录态并校验
    CampusRunningGenCLI.exe upload --dir output           上传目录里全部轨迹
    CampusRunningGenCLI.exe upload --files a.fit b.fit --no-map

  上传后的记录在 Keep 里显示为 App 自动生成，带地图、配速、步频与累计爬升。

四、注意事项
  · 同一天只能有一条记录，否则 Keep 判「运动时间重叠，本次记录判定为无效」
  · 坐标系：本程序导出 WGS-84，Keep 地图用 GCJ-02，上传时会自动转换
  · 登录态存在 config\\keep\\real_headers.json，换电脑需重新读取
  · 没有 root 时：自己抓一次 Keep 请求，把完整 Authorization 连同其它请求头
    写进 config\\keep\\real_headers.json 也能用

五、目录说明
  CampusRunningGen.exe      桌面版（推荐）
  CampusRunningGenCLI.exe   命令行版
  _internal\\                运行时与资源，必须与 exe 同目录
  platform-tools\\adb.exe    读取登录态用
  config\\                   轨迹库、模板、默认设置（首次运行自动生成）
  output\\                   生成结果默认目录

六、系统要求
  · 仅 Windows x64，需 Win10 / Win11（Win8.1 需先装 KB2999226 与 VC++ 2015-2022 运行库）
  · Win7、32 位系统、macOS / Linux 无法运行
  · 桌面窗口依赖 WebView2 运行时；Win11 与较新的 Win10 自带，
    缺失时会自动改用系统默认浏览器打开同一界面（功能不受影响）
  · 解压路径不要放在 C:////Program Files（无写权限），
    放桌面/D 盘等普通目录；实在不可写会自动改用 %LOCALAPPDATA%\\CampusRunningDataGeneration
  · 首次运行若被 SmartScreen 或杀软拦截：更多信息 → 仍要运行 / 加入信任
"""


def main() -> None:
    if not os.path.isdir(SRC):
        raise SystemExit(f"找不到打包目录：{SRC}\n先跑 pyinstaller campus_running.spec --noconfirm --clean")

    os.makedirs(OUT_DIR, exist_ok=True)
    ver = version()
    zip_path = os.path.join(OUT_DIR, f"CampusRunning-{ver}-win-x64.zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)

    n = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(SRC):
            dirs[:] = [d for d in dirs if d not in DROP_DIRS]
            rel_root = os.path.relpath(root, SRC)
            for name in files:
                if name in DROP_FILES or name.endswith(DROP_SUFFIX):
                    continue
                full = os.path.join(root, name)
                rel = name if rel_root == "." else os.path.join(rel_root, name)
                z.write(full, os.path.join("CampusRunningGenerator", rel))
                n += 1
        z.writestr("CampusRunningGenerator/使用说明.txt",
                   README.format(ver=ver).encode("utf-8-sig"))
        n += 1

    size = os.path.getsize(zip_path) / 1024 / 1024
    print(f"[√] {zip_path}")
    print(f"    {n} 个文件，{size:.1f} MB")
    print("    已排除：output / desktop.log / config\\keep（登录态）")


if __name__ == "__main__":
    main()
