<div align="center">
  <img src="assets/readme/hero.svg" alt="校园跑步数据生成器 —— 统一工作台 · 真实轨迹 · 真实配速 · 一键生成运动数据文件" width="100%">
  <p>
    <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green"></a>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
    <img alt="Platform: Windows" src="https://img.shields.io/badge/platform-Windows-0078D4?logo=windows&logoColor=white">
  </p>
</div>

> [!WARNING]
> **本项目涉及对第三方客户端通信协议的逆向分析，仅供学习与个人技术研究使用。**
>
> 请仅在**你本人拥有或获明确授权**的设备与账号上使用，并遵守所在地法律、所在学校/单位规定及平台服务条款。将生成数据提交至真实账号获取学分、奖金、资格或其他利益，可能构成违纪甚至违法，由此产生的全部后果由使用者自行承担。
>
> 本项目与 Keep（北京卡路里信息技术有限公司）、Garmin 等权利人**无任何关联，未获授权、未获背书**；仓库不包含对方客户端安装包、反编译源码或私有资源。
>
> 完整条款见 **[DISCLAIMER.md](DISCLAIMER.md)**（性质说明 · 逆向工程说明 · 使用限制 · 凭据与隐私 · 无担保与责任限制 · 合规提示 · 权利主张与下架 · 与 MIT 许可的关系）。本项目按「现状」提供，担保与责任限制同时受 [MIT 许可证](LICENSE) 约束。

## 关于本仓库

这是 [EmberCollective/CampusRunning](https://github.com/EmberCollective/CampusRunning)（作者 **YuShen**）的衍生版本，仓库名为 **CampusRunning-keep**，遵循上游的 **MIT** 协议开源。

上游解决的是「**生成一份看起来真实的运动数据文件**」；本仓库在上游基础上补齐了另一半——**把生成结果直接写进 Keep 账号**，省掉「导出文件 → 手动导入」那一步，并修正了几处影响成品真实感的细节（累计爬升、步幅、海拔剖面、周末里程分配）。

| 项目 | 说明 |
|------|------|
| 上游 | [EmberCollective/CampusRunning](https://github.com/EmberCollective/CampusRunning)，MIT © YuShen |
| 本仓库 | `CampusRunning-keep`：生成能力沿用上游，新增 Keep 直传通道与若干数值修正 |
| 许可 | MIT，双版权声明，详见 [LICENSE](LICENSE) |
| 免责声明 | 涉及逆向分析，使用前请阅读 [DISCLAIMER.md](DISCLAIMER.md) |
| 贡献者 | 见 [Contributors](#contributors) |

## 相对上游的改动

### 新增：Keep 直传

- **一键直传**——生成结果可在 Web 工作台或 CLI 直接写入 Keep 账号，记录显示为「App 自动生成」，带地图轨迹、配速曲线、步频步数与累计爬升。
- **零抓包获取登录态**——通过 `adb` 从已 root 的模拟器读取 Keep 私有目录中的长效 JWT，不需要安装 mitmproxy 证书、不需要设置代理。
- **坐标系自动校正**——本地按 GCJ-02 加密轨迹点后再上报，避免整条轨迹平移约 600 米。
- **累计爬升显式上报**——服务端不会从轨迹反推爬升，上传前按逐点正高度差累加写入 `accumulativeUpliftedHeight`。
- **去重与冲突提示**——按「轨迹 + 日期」去重，重复文件跳过；同一天重复上传会被平台判为无效，界面与 CLI 均给出提示。

### 修正：数值真实感

- **海拔剖面改为单周期正弦**——整条路线走完一个完整周期，起点终点等高，正向高度差累加约等于 `climb_per_km × 里程`；不再出现「2 km 平路 37 m 爬升」。
- **步频 / 步幅修正**——FIT 的 `cadence` 字段为单脚步频，直传时统一归一为总步频后再反推步幅，避免出现 1.6 m 的异常步幅。
- **删除周末 ×1.5 里程放大**——`daily` 模式的每日公里数严格落在设定区间内，不再与界面显示的范围冲突。

### 修复：界面

- 修复关闭按钮 / 弹窗遮罩点击无响应（事件绑定早于 DOM 就绪）。
- 修复两个页面布局塌陷（模板标签失衡导致工作区宽度归零）。
- 清理不再使用的扫描入口、自动扫描逻辑与遗留脚本。

## 它能做什么

四种生成模式，覆盖从「补一次记录」到「整学期一次配齐」：

| 模式 | 命令 | 适用场景 |
|------|------|----------|
| 每日范围 | `daily` | 给定日期区间，每天在公里数范围内随机生成 |
| 总公里数 | `total` | 给定总里程，自动分配到每天（支持每周休息日） |
| 单文件 | `single` | 为特定日期补一条指定里程的记录 |
| 指定日期批量 | Web 专属 | 日历中勾选任意日期组合，逐日批量生成 |

每条记录由五层机制撑起真实感：

- **真实轨迹**——基于操场坐标生成顺时针 GPS 轨迹点，内置多条校园轨迹，也可自行添加
- **配速模型与预览**——自然慢跑 / 稳定跑 / 渐进跑三种算法，可预览时间曲线与配速分布
- **真实步频步数**——按配速与里程生成符合真实分布的步频曲线，FIT 与 TCX 均写入
- **坐标转换**——轨迹配置用 GCJ-02，导出时逐点转 WGS-84，避免导入后的区域性偏移
- **海拔与爬升**——按 `climb_per_km` 生成连续正弦剖面，爬升数值与地形相符

CLI 与 Web 双入口，生成结果一致。Web 端为统一工作台：生成、轨迹编辑、结果预览与上传同页完成。

## 快速开始

### 桌面版（推荐 · 即开即用）

**无需 Python 环境**：从本仓库 [Releases](https://github.com/wayhomeGG/CampusRunning-keep/releases) 下载 `CampusRunning-<版本>-win-x64.zip`，解压后运行 `CampusRunningGen.exe`。

- 压缩包内已含 `platform-tools/`（adb）与 MSVC 运行库，可直接使用直传功能
- 系统要求：Windows 10 / 11 x64；WebView2 运行时（Win11 自带，Win10 若缺失会用默认浏览器承载界面）
- 首次运行若被 SmartScreen 拦截：右键 → 属性 → 勾选「解除锁定」，或「更多信息」→「仍要运行」

### 源码运行

需要 Python 3.10 或更高版本。

```bash
pip install -r requirements.txt

# Web 工作台（推荐），浏览器访问 http://127.0.0.1:5000
python app.py

# 桌面窗口（pywebview，需要额外安装）
pip install -r requirements-desktop.txt
python desktop.py
```

![Web 工作台](assets/readme/panel_generate.png)

表单化操作，所见即所得：

- **四种生成模式**——每日范围 / 总公里数 / 单文件 / 指定日期批量（日历勾选）
- **模板**——表单参数一键存成模板，下次直接套用
- **配速算法与曲线预览**——在高级设置中选择算法与波动强度，生成前直接预览
- **轨迹编辑器**——高德地图上标点、画笔、快捷图形与框选变换，实时查看距离，保存即入轨迹库
- **生成结果**——逐条核对日期、里程与配速，一键 ZIP 下载 FIT/TCX，或直接上传到 Keep

![配速算法与曲线预览](assets/readme/pace_preview.png)

### CLI

```bash
# 最快验证：生成一次 5 km 记录
python main.py single --date 2026-01-01 --distance 5.0

# 整月按每日范围生成
python main.py daily --start-date 2026-01-01 --end-date 2026-01-31 --min-km 2 --max-km 5

# 组合：模板 + 指定轨迹 + 打包 ZIP
python main.py daily --template easy_run --track campus_default --zip \
  --start-date 2026-01-01 --end-date 2026-01-07 --min-km 2 --max-km 5

# 查看可用轨迹与模板
python main.py --list-tracks
python main.py --list-templates
```

## 上传到 Keep（可选）

生成结果除了下载后再导入，还可以直接写进 Keep 账号。走 Keep 自己的 `POST /pd/v5/sportlog`，记录显示为 **App 自动生成**，带地图、配速、步频与累计爬升。

### 登录方式

本机工作台或命令行可选择国内手机号和密码登录，无需模拟器。请仅在自己信任的电脑上使用。密码由本机程序通过 HTTPS 提交给 Keep，程序不会将手机号、密码或本次登录凭据写入配置文件。若 Keep 要求额外验证，请在官方客户端完成。

原有的读取登录态方式仍可使用，仅此方式需要以下环境。

- 一台已 root 的 Android 模拟器（实测 MuMu 模拟器 + ROOT + ADB 调试），或实体设备 + root
- Keep App 已在该设备登录
- `adb` 可用：放入 `platform-tools/`，或加进 PATH，或设置环境变量 `ADB` 指向可执行文件

### 界面

1. 生成完成后，结果预览右上角点「上传到 Keep」
2. 在桌面应用或本机浏览器（如 `http://127.0.0.1:5000`）输入手机号和密码，点击「登录」。也可继续使用「读取登录态」。局域网页面不提供密码入口。
3. 核对显示的账号，再点「开始上传」。密码登录只供当前页面使用，有效期 15 分钟，可随时点击「退出本次登录」。刷新页面后需重新登录，不影响原有配置文件。
4. 弹窗内逐条打印结果，重复日期自动跳过

### 命令行

```bash
# 交互输入手机号和密码，仅验证账号。本次登录不会保存。
python main.py upload --login --check

# 从模拟器直读登录态并校验
python main.py upload --grab-auth --check

# 上传目录下全部轨迹文件（.fit / .tcx / .gpx）
python main.py upload --dir output

# 指定文件、不带地图、强制重传
python main.py upload --files output/a.fit output/b.fit --no-map --no-dedupe
```

完整参数：

| 参数 | 说明 |
|------|------|
| `--files a.fit b.fit` | 指定要上传的文件 |
| `--dir DIR` | 上传目录下所有轨迹文件 |
| `--login` | 交互输入手机号和密码，仅当前命令使用；与 `--grab-auth` 互斥 |
| `--grab-auth` | 从模拟器直读登录态，写入 `config/keep/real_headers.json` |
| `--serial SERIAL` | 多设备时指定 adb 序列号 |
| `--check` | 只校验登录态是否有效，不上传 |
| `--no-map` | 不写入地图轨迹（可规避客户端「平均功率」等派生指标） |
| `--no-dedupe` | 忽略去重记录，强制重传 |
| `--delay SEC` | 每条之间的间隔秒数 |
| `--weight KG` | 体重，影响消耗估算 |

### 两点必须知道的约束

- **坐标系**：导出文件是 WGS-84（GPS 标准），而 Keep 地图与直传接口用 GCJ-02 且不做转换。直传模块会在写入前自动转回 GCJ-02，否则整条轨迹平移约 600 米。里程与配速不受影响。
- **同一天只能一条**：Keep 会判「运动时间重叠，本次记录判定为无效」。批量上传时同日期只保留一条，或先用日期规划把日期错开。

### 登录态获取失败时

- 优先检查：模拟器是否开启 ROOT、`adb devices` 是否能列出设备、Keep 是否已登录
- 备选方案：用任意抓包工具取一次 Keep 请求，把完整请求头（含 `Authorization`、`x-device-id` 等）按 `config/keep/README.md` 的格式写进 `config/keep/real_headers.json`

## 配置

### 添加轨迹

**方式一：Web 轨迹编辑器（推荐）**——启动 Web 后进入「轨迹编辑器」，在高德地图上标点绘制、实时查看环线距离，保存后直接写入 `config/tracks/`。

![轨迹编辑器](assets/readme/track_editor.png)

**方式二：手工编辑 JSON**——在 `config/tracks/` 下新建文件：

```json
{
  "id": "my_track",
  "name": "我的轨迹",
  "description": "操场跑道",
  "base_coordinates": [
    {"longitude": 106.6591, "latitude": 26.4513},
    {"longitude": 106.6590, "latitude": 26.4516}
  ]
}
```

轨迹配置使用**高德坐标系（GCJ-02）**；生成 FIT/TCX 时会逐点转换为 WGS-84。不要手工预扣偏移。

### 使用模板

模板把配速、里程、休息日等常用配置存成 JSON，一键复用：

- **Web 内创建**：填好表单 →「导出模板」→ 命名下载
- **手工创建**：放入 `config/templates/`，格式见 [模板创建指南](config/templates/TEMPLATE_GUIDE.md)
- **应用**：CLI 加 `--template easy_run`，或在 Web 中下拉选择

### 海拔与累计爬升

海拔由 `climb_per_km`（每公里累计爬升，单位米，默认 `5.0`）决定，配在 `config/default_settings.json`：

```json
{ "climb_per_km": 5.0 }
```

生成规则是让整条路线走一个完整正弦周期：起点与终点同高，正向高度差累加恰约等于 `climb_per_km × 里程`。2 km 约 10 m，8 km 约 40 m；改成 `0` 得到完全平坦（爬升 0）的记录。

Keep 的累计爬升是客户端逐点裸加正向高度差（服务端不会从轨迹反推），1 米级的逐点抖动会被累加成几十米——这正是旧版本「2 km 平路 37 m 爬升」的成因。现在剖面连续，直传与「文件导入」显示的爬升一致。

## 项目结构

| 位置 | 职责 |
|------|------|
| `main.py` / `app.py` / `desktop.py` | CLI、Web、桌面窗口三个入口 |
| `src/core/` | 轨迹生成、配速波动、步频、坐标修正、数据模型 |
| `src/planners/` | 各生成模式的距离规划策略 |
| `src/exporters/` | FIT / TCX 导出（接口抽象，可扩展 GPX） |
| `src/uploaders/keep/` | Keep 直传：轨迹解析、坐标加密、请求构造、登录态读取 |
| `src/*.py` | 配置管理、模板管理、生成引擎编排 |
| `web/` | Flask 路由、页面与静态资源 |
| `config/` | 轨迹定义、预设模板、默认设置、Keep 登录态（不入库） |
| `scripts/` | 图标生成、版本同步等维护脚本 |

## 构建打包

```bash
pip install -r requirements.txt -r requirements-desktop.txt pyinstaller

# 1) 生成图标（可选）
python scripts/make_icon.py

# 2) PyInstaller 打包（onedir）
python -m PyInstaller campus_running.spec --noconfirm

# 3) 打成发布 zip：附加 adb、MSVC 运行库与使用说明
python make_release.py
```

产物位于 `release/CampusRunning-<版本>-win-x64.zip`。安装包可用 `installer.iss` 配合 Inno Setup 生成。

## 系统要求

| 场景 | 要求 |
|------|------|
| 桌面版 exe | Windows 10 / 11 x64，WebView2 运行时（缺失则降级为默认浏览器） |
| 源码运行 | Python 3.10+，Flask、garmin-fit-sdk |
| Keep 直传 | 本机手机号密码登录，或沿用已配置的登录态 |
| 打包 | PyInstaller（onedir），可选 Inno Setup |

## 数据与隐私

- 轨迹生成在本地完成。使用 Keep 登录和上传时，本机程序会将登录请求和选定的运动记录发送给 Keep。
- `config/keep/real_headers.json` 内含 Keep 登录 JWT，等同账号凭据，**已在 `.gitignore` 中排除**。如果 fork 后要提交代码，请先确认该文件未被跟踪。
- 使用本项目意味着生成的运动数据会写入你的真实 Keep 账号，请自行评估风险。

## Contributors

<table>
  <tr>
    <td align="center" valign="top" width="180">
      <a href="https://github.com/wayhomeGG">
        <img src="https://avatars.githubusercontent.com/u/156513186?v=4" width="76" height="76" alt="wayhomeGG">
      </a><br>
      <sub><b>wayhomeGG</b></sub><br>
      <sub>维护者</sub><br>
      <sub>Keep 直传通道 · 数值与界面修复</sub>
    </td>
    <td align="center" valign="top" width="180">
      <a href="https://github.com/deepseek-ai">
        <img src="https://avatars.githubusercontent.com/u/148330874?v=4" width="76" height="76" alt="DeepSeek">
      </a><br>
      <sub><b>DeepSeek</b></sub><br>
      <sub>AI 协作</sub><br>
      <sub>协议分析 · 代码实现 · 文档撰写</sub>
    </td>
    <td align="center" valign="top" width="180">
      <a href="https://github.com/EmberCollective/CampusRunning">
        <img src="https://avatars.githubusercontent.com/u/324559848?v=4" width="76" height="76" alt="EmberCollective">
      </a><br>
      <sub><b>YuShen</b></sub><br>
      <sub>上游作者</sub><br>
      <sub>轨迹生成 · 配速模型 · Web 工作台</sub>
    </td>
  </tr>
</table>

> 说明：GitHub 侧边栏的 Contributors 榜单由提交记录自动生成，只统计 commit 作者，无法人工添加。上表是本仓库的人工致谢名单，DeepSeek 以「AI 协作」身份参与协议分析、代码实现与文档撰写，未持有 commit 署名。

## 许可与致谢

本项目采用 [MIT 许可证](LICENSE)：

- 生成能力、轨迹模型与 Web 工作台来自 [EmberCollective/CampusRunning](https://github.com/EmberCollective/CampusRunning)，MIT © 2025-2026 YuShen
- Keep 直传通道、海拔剖面、步频步幅修正与界面修复由本仓库维护者（wayhomeGG）完成，MIT © 2026 wayhomeGG
- 协议研究与实现过程由 DeepSeek 提供 AI 协作支持

> 免责声明不修改、不限制 MIT 许可证授予的权利；两者如有冲突，以许可证条款为准（法律强制性规定除外）。详见 [DISCLAIMER.md](DISCLAIMER.md)。

若这个项目替你省下了一次早起打卡，欢迎点亮 Star；Issue 与 PR 一律欢迎。
