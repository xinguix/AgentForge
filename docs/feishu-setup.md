# 飞书文档接入准备（单篇导入）

本文只覆盖面试演示需要的**单篇飞书文档导入**。整库同步和事件订阅暂不做。

> 飞书开放平台界面会调整，下面的菜单名以当前控制台为准；核心是「创建企业自建应用 → 开文档权限 → 发布 → 把应用加进文档」。

## 1. 创建企业自建应用

1. 用飞书账号登录 <https://open.feishu.cn/>。
2. 进入「开发者后台」→「创建企业自建应用」。
3. 填应用名称（例如 `AgentForge 文档助手`）、描述和图标。
4. 创建后进入应用详情，在「凭证与基础信息」里记下：
   - `App ID`
   - `App Secret`

> 需要企业/团队版飞书；个人免费版不一定有自建应用入口。没有权限时找企业管理员开通开发者权限。

## 2. 开通权限

在应用详情的「权限管理」里搜索并添加：

| 权限 | 用途 | 是否必需 |
|---|---|---|
| `docx:document:readonly` | 读取新版文档正文和标题 | 必需 |
| `wiki:wiki:readonly` | 解析 `/wiki/` 链接、读取知识库节点 | 用 wiki 链接时必需 |

只做单篇 `/docx/` 链接导入时，先加第一个即可。

## 3. 发布应用

1. 进入「版本管理与发布」→「创建版本」。
2. 填版本号（例如 `1.0.0`），可用范围选自己或演示团队。
3. 提交发布，等待企业管理员审核通过。

应用未发布时，`tenant_access_token` 可能拿不到或权限不生效。

## 4. 把应用加进文档

飞书应用默认读不到任何文档，必须显式授权：

- **单篇文档**：打开目标文档 → 右上角「···」→「添加文档应用」/「协作者」→ 搜索应用名称 → 添加为**可阅读**。
- **知识库**：进入知识库设置 →「成员管理」→ 添加应用 → 给**可阅读**权限。

如果找不到应用，先确认第 3 步已发布，并且应用有 `docx:document:readonly` 权限。

## 5. 填写 AgentForge 配置

编辑项目根目录 `.env`：

```dotenv
FEISHU_APP_ID=cli_xxxxxxxxxxxxxxxx
FEISHU_APP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
FEISHU_DOMAIN=feishu
```

- `FEISHU_DOMAIN=feishu`：飞书中国版（`open.feishu.cn`）
- `FEISHU_DOMAIN=lark`：Lark 国际版（`open.larksuite.com`）

改完重启后端：

```powershell
docker compose up -d --force-recreate backend
```

## 6. 验证

1. 打开 <http://localhost:8080>，登录演示账号。
2. 进入「知识库」，在「从飞书导入」里粘贴文档链接：
   - `https://xxx.feishu.cn/docx/xxxxxxxx`
   - `https://xxx.feishu.cn/wiki/xxxxxxxx`
3. 成功后会提示入库块数，文档列表出现「飞书」标签和「原文」链接。
4. 修改飞书文档后点「重同步」，再问相关问题，回答应使用新内容。

也可以直接用接口验证：

```powershell
$token = (Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/auth/login `
  -ContentType "application/json" -Body '{"username":"demo","password":"agentforge-demo-2026"}').access_token

Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/feishu/import `
  -Headers @{ Authorization = "Bearer $token" } `
  -ContentType "application/json" `
  -Body '{"url":"https://xxx.feishu.cn/docx/xxxxxxxx"}'
```

## 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `未配置飞书应用` | `.env` 没有 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 填好后重启 backend |
| `403` / `permission denied` | 应用没被加进文档，或权限没发布 | 把应用加为文档协作者；确认权限审核通过 |
| `404` / `not found` | 文档 token 不对，或应用不在该租户 | 重新复制链接；确认应用和文档在同一企业 |
| `只支持新版文档 docx` | 链接指向表格、多维表格、旧版文档 | 先导出为 PDF/Word 上传，或后续单独适配 |
| `tenant_access_token` 获取失败 | App ID/Secret 错，或应用未发布 | 核对凭证并完成发布审核 |
| `All connection attempts failed` | 容器继承了全局代理，但代理没开 | 后端默认已不设全局代理；若仍出现，确认 `docker-compose.yml` 没有 `HTTP_PROXY`，并重启 backend |
| `这是云盘附件链接（/file/）` | 上传的是附件，不是在线文档 | 在飞书里「转为在线文档」，或新建文档粘贴内容后用 `/docx/` 链接 |

## 安全边界

- `App Secret` 只放后端 `.env`，不要写进前端或提交到 Git。
- 这是面试演示级接入：所有登录用户共享 `default_user` 工作区，没有文档级 ACL。
- 生产环境应使用公司 SSO/OIDC，并按用户身份做飞书 OAuth 授权和文档权限校验。
