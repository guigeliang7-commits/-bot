"""小安模型路由"""

import re
import time
import asyncio
import traceback
from typing import Any, Dict, List, Optional, Tuple

from .config import ds_client, DEEPSEEK_MODEL, DEEPSEEK_MODEL_THINK
from .logger import log
from .state import stats


# ══════════════════════════
# 路由规则
# ══════════════════════════

# 情感/心理/关系
EMOTIONAL_PATTERNS = re.compile(
    r"(怎么办|该怎么|我不知道该|你觉得我应该|帮我分析|你怎么看|有什么建议|"
    r"分手|离婚|失恋|告白|表白|抑郁|焦虑|自杀|不想活|活着没意思|失眠|"
    r"人生|意义|选择|纠结|迷茫|方向|未来|吵架|冷战|出轨|背叛|信任|原谅|"
    r"工作.*不想干|辞职|跳槽|职业|规划|家.*矛盾|父母.*不理解|被.*欺负|"
    r"怀疑自己|自卑|配不上|不够好|安慰我|抱抱我|开导我|"
    r"我很难受|崩溃|痛苦|委屈|emo|心累|没人懂我)",
    re.IGNORECASE
)

# 高风险：强制 think
HIGH_RISK_PATTERNS = re.compile(
    r"(自杀|不想活|活着没意思|结束生命|轻生|想死)",
    re.IGNORECASE
)

# 数学/几何/证明/极值
MATH_PATTERNS = re.compile(
    r"(如图|△|∠|几何|中点|三等分|角平分线|垂直|平行|面积|周长|"
    r"最大值|最小值|证明|推导|求解|解答|已知|设|若|则|求|"
    r"方程|函数|数列|概率|导数|积分|极值)",
    re.IGNORECASE
)

# 代码/技术
CODE_PATTERNS = re.compile(
    r"(报错|异常|错误|error|bug|traceback|代码|函数|类|接口|sql|"
    r"python|java|javascript|js|ts|debug|调试|超时|性能|并发|异步)",
    re.IGNORECASE
)

# 通用复杂任务
COMPLEX_TASK_PATTERNS = re.compile(
    r"(分析|推理|判断|解释|为什么|如何|怎么做|一步步|详细说说|给个思路|"
    r"方案|计划|步骤|排查|定位|优化|比较.*优缺点|是否应该|值不值得|"
    r"综合考虑|权衡|取舍|前提是)",
    re.IGNORECASE
)

# 公式符号
FORMULA_RE = re.compile(r"[=≈≠≤≥+\-×÷*/√∑∫△∠⊥∥→↔]")

# 上一轮 assistant 已经在思考
ASSISTANT_THINKING_CUES = re.compile(
    r"(我想想|让我想想|我得想想|我先分析|一步步来|先设|设坐标系|"
    r"画图|推一下|证明一下|分情况讨论)",
    re.IGNORECASE
)


def _extract_text(content: Any) -> str:
    """兼容 str / list[dict] 格式的 content"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                t = item.get("text")
                if isinstance(t, str):
                    parts.append(t)
            else:
                parts.append(str(item))
        return " ".join(x for x in parts if x)
    return str(content)


def _recent_text(messages: Optional[List[dict]], roles=("user", "assistant"), limit=6) -> str:
    """取最近几轮的文本"""
    if not messages:
        return ""
    chunks = []
    for msg in messages[-limit:]:
        if not isinstance(msg, dict):
            continue
        if msg.get("role") not in roles:
            continue
        t = _extract_text(msg.get("content")).strip()
        if t:
            chunks.append(t)
    return "\n".join(chunks)


def should_use_think_model(
    text: str,
    emotion: str = "",
    intensity: float = 0.0,
    messages: Optional[List[dict]] = None,
    rel_level: str = ""
) -> bool:
    """
    兼容旧调用：should_use_think_model(text, emotion, intensity)
    也支持新调用：should_use_think_model(text, emotion, intensity, messages=..., rel_level=...)
    """
    text = (text or "").strip()

    # 结合上下文一起判断
    context_text = _recent_text(messages, roles=("user",), limit=6)
    assistant_text = _recent_text(messages, roles=("assistant",), limit=4)
    combined = (context_text + "\n" + text).strip() if context_text else text

    score = 0
    hard = False

    # ── 高风险：强制 think ──
    if HIGH_RISK_PATTERNS.search(combined):
        return True

    # ── 情绪 ──
    if emotion in ("sad", "anxious") and intensity > 0.55:
        score += 3
    elif emotion in ("sad", "anxious", "angry", "lonely") and intensity > 0.3:
        score += 2

    if EMOTIONAL_PATTERNS.search(combined):
        score += 3

    # ── 数学/几何/证明 ──
    math_hit = bool(MATH_PATTERNS.search(combined))
    formula_hit = bool(FORMULA_RE.search(combined))

    if math_hit:
        score += 4
    if formula_hit:
        score += 2
    if math_hit and formula_hit:
        score += 2
        hard = True

    # ── 代码/技术 ──
    if CODE_PATTERNS.search(combined):
        score += 3

    # ── 复杂任务 ──
    if COMPLEX_TASK_PATTERNS.search(combined):
        score += 2

    # ── 长消息 ──
    if len(text) > 100:
        score += 1
    if len(combined) > 200:
        score += 1

    # ── 明确提问 ──
    if len(text) > 20 and text.rstrip().endswith(("？", "?")):
        score += 1

    # ── 上一轮 assistant 已经在深度分析 ──
    if ASSISTANT_THINKING_CUES.search(assistant_text):
        score += 2

    # ── 亲密关系情绪支持 ──
    if rel_level in ("intimate", "special") and emotion in ("sad", "anxious", "lonely"):
        score += 1

    return hard or score >= 4


def choose_temperature(emotion: str, rel_level: str, use_think: bool) -> float:
    if use_think:
        return 0.48 if emotion in ("sad", "anxious", "lonely") else 0.42
    if emotion in ("happy", "sharing", "flirty"):
        return 0.82
    if emotion in ("sad", "anxious", "angry", "lonely"):
        return 0.66
    if rel_level in ("intimate", "special"):
        return 0.78
    return 0.72


# ══════════════════════════
# ModelRouter
# ══════════════════════════

class ModelRouter:
    def __init__(self):
        self.fail_until = {}
        # 启动时检查配置
        if DEEPSEEK_MODEL.strip().lower() == DEEPSEEK_MODEL_THINK.strip().lower():
            log.warning("[模型] DEEPSEEK_MODEL 与 DEEPSEEK_MODEL_THINK 相同，路由将失去意义")

    def _is_available(self, model: str) -> bool:
        until = self.fail_until.get(model, 0)
        return time.time() > until

    def _mark_fail(self, model: str, cooldown: int = 300):
        self.fail_until[model] = time.time() + cooldown
        log.warning(f"[模型] {model} 标记冷却 {cooldown}s")

    async def call_normal(self, messages: list, temperature: float = 0.72, **kwargs):
        try:
            r = await asyncio.wait_for(
                ds_client.chat.completions.create(
                    model=DEEPSEEK_MODEL,
                    messages=messages,
                    temperature=temperature,
                    **kwargs
                ),
                timeout=30.0
            )
            return r

        except asyncio.TimeoutError:
            self._mark_fail(DEEPSEEK_MODEL, 60)
            log.error(f"[模型] {DEEPSEEK_MODEL} 请求超时")
            raise

        except Exception as e:
            code = getattr(e, "status_code", None)
            if code not in (400, 401, 403, 404):
                self._mark_fail(DEEPSEEK_MODEL, 120)
            log.error(f"[模型] 普通模型失败: {type(e).__name__}: {e}")
            traceback.print_exc()
            raise

    async def call_think(self, messages: list, temperature: float = 0.42, **kwargs):
        stats["think_calls"] = stats.get("think_calls", 0) + 1

        # 给 R1/reasoner 类思考模型加 thinking_budget
        req = dict(kwargs)
        if "R1" in DEEPSEEK_MODEL_THINK or "reasoner" in DEEPSEEK_MODEL_THINK:
            extra_body = dict(req.get("extra_body") or {})
            extra_body.setdefault("thinking_budget", 2048)
            req["extra_body"] = extra_body

        if self._is_available(DEEPSEEK_MODEL_THINK):
            try:
                r = await asyncio.wait_for(
                    ds_client.chat.completions.create(
                        model=DEEPSEEK_MODEL_THINK,
                        messages=messages,
                        temperature=temperature,
                        **req
                    ),
                    timeout=180.0
                )
                log.info(f"[思考模型] 调用成功: {DEEPSEEK_MODEL_THINK}")
                return r, True

            except asyncio.TimeoutError:
                self._mark_fail(DEEPSEEK_MODEL_THINK, 180)
                log.warning(f"[思考模型] {DEEPSEEK_MODEL_THINK} 超时，降级到普通模型")

            except Exception as e:
                code = getattr(e, "status_code", None)
                if code in (400, 401, 403, 404):
                    log.error(f"[思考模型配置错误] {DEEPSEEK_MODEL_THINK}: {type(e).__name__}: {e}")
                else:
                    log.warning(f"[思考模型失败] {type(e).__name__}: {e}，降级到普通模型")
                    self._mark_fail(DEEPSEEK_MODEL_THINK, 600)

        log.info("[思考模型] 降级到普通模型")
        r = await self.call_normal(messages, temperature=0.72, **kwargs)
        return r, False

    async def call(self, use_think: bool, messages: list, temperature: float = 0.72, **kwargs):
        if use_think:
            return await self.call_think(messages, temperature=temperature, **kwargs)
        r = await self.call_normal(messages, temperature=temperature, **kwargs)
        return r, False


model_router = ModelRouter()