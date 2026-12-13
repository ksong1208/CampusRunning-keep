# Keep 直传运行期数据目录

本目录用于存放「直接上传到 Keep」功能所需的凭据与运行期记录。**目录内除本说明外的一切文件都不入库**（见仓库根目录 `.gitignore`）。

| 文件 | 内容 | 是否含敏感信息 |
|------|------|----------------|
| `real_headers.json` | 完整请求头快照（含 `Authorization` JWT、`x-device-id` 等 28 个头） | **是**，等同账号登录态 |
| `device_id.txt` | 设备指纹缓存 | 是 |
| `uploaded.csv` | 上传去重记录（文件哈希 / 文件名 / 结果） | 否 |

## real_headers.json 结构

```json
{
  "headers": {
    "Authorization": "Bearer <JWT>",
    "x-device-id": "<device id>",
    "...": "其余请求头"
  }
}
```

生成方式（二选一）：

```bash
# 1) 从已 root 的模拟器直读 Keep 的 MMKV 用户信息（推荐，零抓包依赖）
python main.py upload --grab-auth

# 2) Web 端：首页生成结果条 →「上传到 Keep」→「一键获取登录态」
```

## 安全提醒

`real_headers.json` 中的 JWT 有效期可达数月，泄露即等于账号被他人使用。若已误提交，请：

1. 在 Keep App 内退出登录（使 JWT 失效），或重新登录生成新 token；
2. 用 `git filter-repo` 之类工具从历史中彻底移除该文件；
3. 检查 GitHub 的 Secret Scanning 告警。
