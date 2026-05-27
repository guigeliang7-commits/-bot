# 小安 Bot

基于 [NoneBot2](https://nonebot.dev/) 的 QQ 群聊 AI 机器人，拥有情感记忆、主动互动、多模态感知能力。

## 技术栈

| 类别 | 技术 |
|------|------|
| 框架 | NoneBot2 + FastAPI |
| 协议 | OneBot V11 (反向 WebSocket) |
| AI 模型 | DeepSeek / SiliconFlow (硅基流动) |
| 视觉识别 | SiliconFlow Vision API |
| 语音合成 | 火山引擎 TTS / GPT-SoVITS |
| 图像生成 | SiliconFlow 图像生成 API |
| 向量记忆 | RuVector (本地向量数据库) |
| 调度 | APScheduler |
| 存储 | 本地 JSON + SQLite |

## 快速开始

### 环境要求

- Python 3.10+
- 一个 QQ 机器人账号（需要 OneBot V11 协议适配器，如 [Lagrange](https://github.com/LagrangeDev/Lagrange.Core)、[go-cqhttp](https://github.com/Mrs4s/go-cqhttp) 等）

### 安装

```bash
# 1. 克隆项目
git clone https://github.com/guigeliang7-commits/小安bot.git
cd 小安bot

# 2. 创建虚拟环境
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

# 3. 安装依赖
pip install nonebot2[fastapi] nonebot-plugin-apscheduler nonebot-plugin-localstore nonebot-adapter-onebot openai httpx Pillow python-dotenv

# 4. 配置环境变量
cp .env.example .env
# 编辑 .env，填入 API Key
```

### 配置 .env

```env
# 硅基流动 API Key（必填，用于视觉识别和图像生成）
SILICONFLOW_API_KEY=sk-xxxxxxxx

# DeepSeek 官方 API Key（可选，文字聊天用，未配置时回退到 SiliconFlow）
DEEPSEEK_API_KEY=sk-xxxxxxxx

# NoneBot 驱动
DRIVER=~fastapi

# 本地存储使用当前工作目录
LOCALSTORE_USE_CWD=true
```

API Key 获取地址：
- 硅基流动：[https://siliconflow.cn](https://siliconflow.cn)
- DeepSeek：[https://platform.deepseek.com](https://platform.deepseek.com)

### 启动

```bash
# 方式一：直接启动
python launcher.py

# 方式二：使用 NoneBot CLI
nb run

# 方式三：Windows 双击启动面板.bat
```

---

## 功能列表

### 聊天
- **自由对话** — 无需命令前缀，直接聊天，支持私聊和群聊（@小安 优先回复）
- **情感感知** — 自动检测用户情绪，调整回复风格和语气
- **拟人延迟** — 模拟真人打字速度，不会秒回
- **深度思考** — 复杂问题自动切换到深度思考模型
- **关系系统** — 根据互动频次升级关系等级，影响回复亲密度和功能权限

### 多模态
- **图片理解** — 发送图片+文字提问，小安会看图回答
- **AI 画图** — 自然语言描述即可生成图片，可附带参考图
- **语音** — 支持语音转文字输入，文字转语音回复（私聊）

### 记忆系统
- **自动记忆提取** — 从对话中自动提取重要信息并存入记忆
- **知识库教学** — "小安记住：xxx" 教她记住自定义信息
- **记忆搜索** — 搜索历史记忆和对话记录
- **时间线** — 按时间回溯聊天历史
- **事件追踪** — 追踪长期事件并自动更新进展

### 实用工具
- **联网搜索** — 实时搜索获取最新信息
- **网页解析** — 发送 URL，自动截图+总结网页内容
- **提醒** — 自然语言设置定时/循环提醒
- **日记** — 写日记、查看日记、月度总结
- **文档生成** — 生成工作报告、文章、计划等并输出 docx 文件

### 娱乐
- **音乐推荐** — "来首周杰伦的歌" 自动搜索发送
- **小游戏** — 今日运势、人品测试、掷骰子、成语接龙、真心话大冒险、猜数字
- **病娇告白信** — 生成病娇风格的整活文档

### 群管
- **语义大脑** — AI 判断是否该参与群聊，不会刷屏
- **队形跟随** — 群友复读时跟着玩
- **新人欢迎** — 自动欢迎新成员
- **关键词规则** — 管理员设置自动回复
- **群聊模式切换** — quiet / active / friend 三种模式

### 自动化
- **主动续聊** — 长时间没消息时主动找话题聊天
- **每日播报** — 每天早上 8 点发送个性化日报（主人）
- **戳一戳回复** — 被戳时根据不同次数有不同的反应

---

## 项目结构

```
mybot/
├── launcher.py              # 启动入口
├── standalone_admin.py      # Web 管理面板
├── pyproject.toml           # 项目配置
├── .env.example             # 环境变量模板
├── 小安使用说明.md           # 用户使用手册
├── 启动面板.bat              # Windows 启动脚本
├── src/
│   ├── api.py               # API 接口
│   └── plugins/
│       └── xiaooan/         # 小安核心插件
│           ├── __init__.py           # 插件入口
│           ├── config.py            # 配置管理
│           ├── model_router.py      # AI 模型路由（DeepSeek/SiliconFlow）
│           ├── prompt_builder.py    # 提示词构建
│           ├── context.py           # 上下文管理
│           ├── handlers.py          # 消息处理器（核心调度）
│           ├── memory.py            # 记忆管理
│           ├── memory_extractor.py  # 自动记忆提取
│           ├── memory_router.py     # 记忆路由
│           ├── memory_commands.py   # 记忆命令
│           ├── conversation_depth.py # 对话深度追踪
│           ├── emotion.py           # 情绪感知
│           ├── relationship.py      # 关系系统
│           ├── intent_tracker.py    # 意图追踪
│           ├── reply_strategy.py    # 回复策略
│           ├── proactive.py         # 主动互动
│           ├── proactive_strategy.py # 主动互动策略
│           ├── sender.py            # 消息发送
│           ├── chat_log.py          # 聊天日志
│           ├── logger.py            # 日志记录
│           ├── state.py             # 状态管理
│           ├── state_persistence.py # 状态持久化
│           ├── runtime_config.py    # 运行时配置
│           ├── self_memory.py       # 自我记忆
│           ├── timeline_memory.py   # 时间线记忆
│           ├── knowledge_base.py    # 知识库
│           ├── claude_memory_bridge.py # Claude Code 记忆桥接
│           ├── group_brain.py       # 群聊语义大脑
│           ├── group_manager.py     # 群管理
│           ├── time_awareness.py    # 时间感知
│           ├── image.py             # 图片处理
│           ├── image_gen.py         # AI 画图
│           ├── voice.py             # 语音合成/识别
│           ├── music.py             # 音乐功能
│           ├── diary.py             # 日记功能
│           ├── doc_gen.py           # 文档生成
│           ├── web_search.py        # 联网搜索
│           ├── web_page.py          # 网页解析
│           ├── web_ui.html          # Web 管理界面
│           ├── web_api.py           # Web API
│           ├── reminder.py          # 提醒功能
│           ├── daily_report.py      # 每日播报
│           ├── create_blood_letter.py # 病娇告白信
│           ├── scheduler_jobs.py    # 定时任务
│           ├── game.py              # 小游戏
│           ├── mature_mode.py       # 成人模式
│           ├── clean.py             # 清理
│           ├── admin.py             # 管理员命令
│           └── blood_images/        # 病娇信模板图片
└── test_*.py                # 测试文件
```

## 关系等级

| 等级 | 互动次数 | 权限 |
|------|----------|------|
| 陌生人 | 0-10 | 基础聊天、每日画图 1 张 |
| 熟人 | 10-30 | 记忆功能、每日画图 2 张 |
| 亲近 | 30-60 | 主动续聊、更多画图额度 |
| 亲密 | 60-100 | 高频互动、日记功能 |
| 特别关注（主人） | — | 全部权限、管理命令、每日画图 5 张 |

## 管理员命令

在 `.env` 中配置主人 QQ 号后可用：

| 命令 | 说明 |
|------|------|
| `/admin` | 管理面板 |
| `/admin.stats` | 运行统计 |
| `/admin.log [QQ号]` | 聊天记录查看 |
| `/admin.mem QQ号` | 查看用户记忆 |
| `/admin.rel QQ号` | 查看关系档案 |
| `/admin.mode 群号 quiet/active/friend` | 群聊模式切换 |
| `/admin.report` | 生成每日报告 |
| `/admin.gm welcome 群号 欢迎语` | 设置群欢迎词 |
| `/admin.gm rule 群号 add 关键词:回复` | 添加自动回复规则 |

## License

MIT
