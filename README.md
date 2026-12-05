# Reddit Scout — GetAceOffer 冷启动线索 Agent

一个跑在 GitHub Actions 上的轻量级监听脚本：抓取 4 个目标板块的最新帖子，做时间窗口 + 关键词初筛后交给大模型打分。命中高意向帖子时，自动生成「80% 具体建议 + 1 句坦诚自荐」的英文回复草稿，汇总成飞书富文本报告推送。**没有命中 ≥ 7 分的帖子时静默结束，不打扰。**

```
Reddit 数据抓取 → 12h 时间窗 + 关键词初筛 → LLM 打分/拟稿 → 飞书推送
```

### 数据源（重要）

GitHub Actions 的共享 IP 会被 Reddit 官方 RSS 全面限流（403/429），因此脚本按以下顺序自动切换数据源，**全部无需 Reddit API Key / OAuth**：

1. **Arctic Shift**（主）— 公开 Reddit 存档 API，索引接近实时，对数据中心 IP 友好
2. **PullPush.io**（备）— 另一个公开存档 API，但索引可能滞后数周，只作兜底
3. **Reddit 官方 RSS**（最后兜底）— 本地或自有 IP 环境下可能可用

三者返回格式统一，上层逻辑不变。某个源失败会自动尝试下一个，只有全部失败才会跳过该板块。

## 目标板块

- r/cscareerquestions
- r/ExperiencedDevs
- r/dataengineering
- r/interviews

## 文件结构

```
reddit-scout/
├── main.py                      # 全部逻辑：抓取、初筛、LLM、推送
├── requirements.txt             # feedparser / requests / openai
├── .env.example                 # 环境变量样例（本地调试用）
├── .github/workflows/scout.yml  # 每天两次定时 + 手动触发
└── README.md
```

## GitHub Secrets 配置

进入仓库 **Settings → Secrets and variables → Actions → New repository secret**，配置以下 4 项（前 3 项必填）：

| Secret | 说明 | 示例 |
| --- | --- | --- |
| `LLM_API_KEY` | 模型 API Key | `sk-...` |
| `LLM_BASE_URL` | OpenAI 兼容端点 | OpenAI `https://api.openai.com/v1`；DeepSeek `https://api.deepseek.com/v1`；OpenRouter `https://openrouter.ai/api/v1` |
| `LLM_MODEL` | 模型名 | `gpt-4o-mini` / `deepseek-chat` / `openai/gpt-4o-mini` |
| `FEISHU_WEBHOOK_URL` | 飞书机器人 Webhook 地址 | `https://open.feishu.cn/open-apis/bot/v2/hook/...` |

可选 Secrets（不填则用代码默认值）：`REPLY_TOOL_URL`（一键回复工具页站点根地址，默认 `https://getaceoffer.com`）、`LOOKBACK_HOURS`（默认 12）、`SCORE_THRESHOLD`（默认 7）、`MAX_CANDIDATES`（默认 30）、`RSS_LIMIT`（默认 25）、`USER_AGENT`。

### 回复合规与半自动流程

- **草稿默认不含任何产品/链接/自我推荐**。r/interviews 等板块明令禁止推广，AI 生成的推广文案同样违规。仅在 `PROMO_ALLOWED_SUBS`（逗号分隔的板块名，默认空）中列出的板块，草稿才会附带一句 `Full disclosure`。确认某板块允许披露后再加。
- 飞书卡片中的「一键复制草稿并打开原帖 →」链接指向 `REPLY_TOOL_URL/reply.html`，打开即自动复制草稿（浏览器可能拦截，页面内有手动复制按钮），并可直接跳转到原帖。**发送动作始终由人完成**，不做 API 自动发帖——Reddit 2026 年严打自动化发帖，商用还需单独申请许可，封号会连带丢失账号积累的 GEO 信号。
- 工具页源码在 GetAceOffer 仓库 `public/reply.html`，需随站点一起部署。

> 所有密钥只存在 GitHub Secrets 里，脚本不落盘、不打印。**不要把 `.env` 提交到仓库**（已在 `.gitignore` 中排除）。

## 定时与手动触发

- **自动**：每天北京时间 **09:00 和 21:00** 各跑一次（cron 用 UTC 表示：`0 1,13 * * *`）。
- **手动**：仓库 **Actions → Reddit Scout → Run workflow**，用于测试配置是否生效。

> GitHub 的定时任务在整点高峰期可能延迟几分钟，属正常现象。

## 本地调试

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # 填入真实的 key 和 webhook
python main.py
```

脚本会先读取真实的进程环境变量，未设置时才回退到 `.env` 文件，所以 CI 里只用 Secrets 即可。

## 打分与推送规则

- **初筛关键词**（标题或正文含任一，不区分大小写）：`behavioral`、`star method`、`rambling`、`filler`、`failed interview`、`mock interview`、`interview prep`、`non-native`、`english`、`job description`、`recording`、`feedback`。
- **LLM 输出**：严格 JSON（`score` 1-10 / `summary_zh` 中文 2 句 / `draft_reply_en`）。仅 `score >= 7` 时才生成英文草稿；草稿要求 80% 针对帖主问题的具体建议，末尾最多 1 句 `Full disclosure: I built...` 带出 getaceoffer.com 的 12 免费积分、无需绑卡，无营销腔、无感叹号堆砌。
- **推送**：所有命中帖子按分数降序汇总为一封飞书富文本消息，含标题、原帖直达链接、中文痛点摘要、可直接复制的英文草稿。
- **静默**：本次无命中，或没有候选帖，均不发送任何通知。

## 合规与限流

- 使用可识别的自定义 User-Agent：`Mozilla/5.0 (compatible; GetAceOfferScout/1.0)`，便于服务方识别与联系。
- 板块之间随机等待 **2~3 秒**，降低限流风险；单板块抓取失败不影响其他板块。
- 只读取公开数据，不登录、不发帖、不抓取个人用户信息。
- 存档 API 可能有几分钟到几小时的索引延迟；`LOOKBACK_HOURS` 默认 12 小时已覆盖这一延迟。

**排障**：如果某个数据源失败，Actions 日志里会出现 `[warn] r/xxx via <源名> failed`，脚本自动尝试下一个源；只有三个源全部失败才跳过该板块。若长时间零命中，手动触发一次查看日志确认是哪个环节的问题。

## 成本与配额

每次运行最多把 `MAX_CANDIDATES`（默认 30）条候选帖送给 LLM，每条约 1 次 `max_tokens=900` 的调用。按每天 2 次估算，费用取决于实际命中量与所选模型；用 `gpt-4o-mini` 或 `deepseek-chat` 成本很低。
