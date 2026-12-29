# 铜资讯推送(GitHub Actions 云端版)

每 5 分钟自动抓取铜市场资讯 → 智谱 GLM-4-Flash(免费)生成摘要 → 推送到飞书群(附原文链接)。  
运行在 GitHub Actions 上,7×24,电脑关机照常推送,不消耗任何 AI token(模型免费)。

## 数据源

SMM上海有色网 · Mysteel(有色/铜频道) · 长江有色金属网 · 上海金属网(SHMET)

## 部署步骤(5 分钟)

1. **创建仓库**:GitHub 右上角 + → New repository,名字随意(如 `copper-push`),Public(免费无限时长)或 Private 均可
2. **上传文件**:仓库页 Add file → Upload files,把本目录的以下文件拖进去(保持目录结构):
   - `push_once.py`(根目录)
   - `.github/workflows/copper.yml`
   - `.gitignore`  
     也可以 Create new file 逐个新建,注意 `.github/workflows/` 路径要手动输入
3. **配置密钥**:

![](assets/image-20261229-155311-9893ae0c.png)

1. 仓库 Settings → Secrets and variables → Actions → New repository secret,添加两个:
   - Name: `ZHIPU_API_KEY` → 值:你的智谱 key(完整格式,中间含 `.`)
   - Name: `FEISHU_WEBHOOK` → 值:你的飞书群机器人 webhook
2. **启动**:仓库 Actions 标签页 → 若提示 enable workflows 就启用 → 左侧选 copper-news-push → Run workflow 手动跑一次测试
3. 跑完后飞书群应收到推送;之后每 5 分钟自动运行

## 说明

- 去重状态 `seen.json` 每轮自动提交回仓库(commit "chore: update seen state"),重复消息不会推送
- Actions 定时任务实际触发可能有 0~15 分钟的官方延迟,属正常现象
- GitHub 免费额度:Public 仓库无限时长;Private 仓库每月 2000 分钟(本任务每轮约 1 分钟,够用)
- 想改抓取频率:改 `.github/workflows/copper.yml` 里的 cron 表达式
- 模型失败自动降级为提取式摘要(快讯标题本身即核心内容),推送不会中断
