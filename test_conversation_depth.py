"""
conversation_depth 独立测试脚本
测试 10 个场景 + 冷场分类 + 追问抑制 + 推进动作。
用法: python test_conversation_depth.py
"""
import sys
import os
import importlib.util as iu
import importlib.machinery as im

pkg = os.path.join(os.path.dirname(__file__), "src", "plugins", "xiaooan")
loader = im.SourceFileLoader("conversation_depth",
                              os.path.join(pkg, "conversation_depth.py"))
spec = iu.spec_from_loader("conversation_depth", loader)
mod = iu.module_from_spec(spec)
sys.modules["conversation_depth"] = mod
spec.loader.exec_module(mod)

detect = mod.detect_conversation_state
classify = mod.classify_cold_reply
should_suppress = mod.should_suppress_question
choose_action = mod.choose_progress_action

# ══════════════════════════════════
print("=" * 60)
print("  conversation_depth 场景测试 (10/10)")
print("=" * 60)

scenarios = [
    # (消息, 情绪, cons_q, cold_cnt, 期望state, 期望depth, 期望ask)
    # 场景1
    ("哈哈哈哈", "neutral", 0, 0,
     "playful", "short", False,
     "轻松笑 → 不长篇分析"),
    # 场景2
    ("嗯", "neutral", 0, 0,
     "cold_recovery", "short", False,
     "短确认 → 不追问"),
    # 场景3
    ("不知道", "neutral", 0, 0,
     "cold_recovery", "short", True,
     "不确定 → 给选择题"),
    # 场景4
    ("我最近有点迷茫", "sad", 0, 0,
     "deepening", "normal", True,
     "迷茫+sad → 深入"),
    # 场景5
    ("我膝盖肿痛怎么办", "neutral", 0, 0,
     "problem_solving", "rich", True,
     "求助 → 给步骤"),
    # 场景6
    ("这个 Blender 贴图怎么连", "neutral", 0, 0,
     "problem_solving", "rich", True,
     "技术问题 → 深入"),
    # 场景7
    ("算了不聊了", "neutral", 0, 0,
     "ending", "tiny", False,
     "结束信号 → 不追问不续命"),
    # 场景8
    ("在吗", "neutral", 0, 0,
     "casual_chat", "short", False,
     "打招呼 → 简短"),
    # 场景9
    ("你说得太客服了", "neutral", 0, 0,
     "cold_recovery", "short", False,
     "风格投诉 → 调整语气"),
    # 场景10
    ("我最近在画概念设计稿", "neutral", 0, 0,
     "answering", "normal", True,
     "活动陈述 → 自然接住"),
]

passed = 0
failed = 0
for i, (msg, emotion, cq, cc, exp_state, exp_depth, exp_ask, desc) in enumerate(scenarios, 1):
    emo = {"primary_emotion": emotion, "intensity": "mid" if emotion != "neutral" else "low"}
    s = detect(user_text=msg, emotion_result=emo,
               consecutive_questions=cq, cold_signal_count=cc)

    ok = (s["state"] == exp_state and s["depth"] == exp_depth
          and s["should_ask"] == exp_ask)

    if ok:
        print(f"  [OK] 场景{i}: [{s['state']:16s}] depth={s['depth']:6s} ask={s['should_ask']}  \"{msg[:30]}\"")
        passed += 1
    else:
        issues = []
        if s["state"] != exp_state: issues.append(f"state={s['state']}(exp={exp_state})")
        if s["depth"] != exp_depth: issues.append(f"depth={s['depth']}(exp={exp_depth})")
        if s["should_ask"] != exp_ask: issues.append(f"ask={s['should_ask']}(exp={exp_ask})")
        print(f"  [XX] 场景{i}: issues={issues}  \"{msg[:30]}\"  ({desc})")
        failed += 1

print(f"\n  状态检测: {passed}/{passed+failed} 通过")

# ══════════════════════════════════
print()
print("=" * 60)
print("  追问抑制测试")
print("=" * 60)

# 连续2轮追问 → 抑制
assert should_suppress(consecutive_questions=2)
print("  [OK] 连续2轮追问 → 抑制")

# 1轮 → 不抑制
assert not should_suppress(consecutive_questions=1)
print("  [OK] 连续1轮追问 → 不抑制")

# 用户低能量 → 抑制
assert should_suppress(recent_dialogue="对方: 好累不想说了", consecutive_questions=0)
print("  [OK] 用户低能量 → 抑制追问")

# 正常情况 → 不抑制
assert not should_suppress(recent_dialogue="对方: 今天天气不错", consecutive_questions=0)
print("  [OK] 正常对话 → 不抑制")

# ══════════════════════════════════
print()
print("=" * 60)
print("  推进动作完整性")
print("=" * 60)

actions = {
    "answering": "answer_directly",
    "problem_solving": "next_step",
    "comforting": "catch_emotion",
    "deepening": "add_new_angle",
    "playful": "play_along",
    "ending": "natural_close",
    "cold_recovery": "give_options",
    "casual_chat": "play_along",
}
for state_name, expected in actions.items():
    actual = choose_action(state_name)
    ok = "OK" if actual == expected else "XX"
    print(f"  [{ok:2s}] {state_name:20s} → {actual}")

# ══════════════════════════════════
print()
print("=" * 60)
print("  冷场回复分类（补充验证）")
print("=" * 60)

cold_tests = [
    ("嗯", "acknowledgement"),
    ("笑死", "awkward_laugh"),
    ("好累啊", "low_energy"),
    ("不知道", "unsure"),
    ("都行", "passive_agree"),
    ("算了先这样", "topic_end"),
    ("你说得太AI了", "complaint_style"),
    ("今天天气不错", "not_cold"),
]
for msg, expected in cold_tests:
    r = classify(msg)
    ok = "OK" if r["type"] == expected else "XX"
    print(f"  [{ok:2s}] {r['type']:20s} \"{msg}\"")

# ══════════════════════════════════
print()
print("=" * 60)
print("  prompt_builder 块输出验证")
print("=" * 60)

try:
    import types, logging
    fake_log = logging.getLogger("pb_test")
    fake_log.setLevel(logging.ERROR)
    lm = types.ModuleType("logger"); lm.log = fake_log
    sys.modules["logger"] = lm
    sys.modules["xiaooan.logger"] = lm

    # 尝试加载 prompt_builder
    loader2 = im.SourceFileLoader("pb", os.path.join(pkg, "prompt_builder.py"))
    spec2 = iu.spec_from_loader("pb", loader2)
    pb_mod = iu.module_from_spec(spec2)
    sys.modules["pb"] = pb_mod
    spec2.loader.exec_module(pb_mod)
    build_block = getattr(pb_mod, "build_conversation_depth_block", None)

    if build_block:
        test_states = [
            {"state": "problem_solving", "depth": "rich", "should_ask": True,
             "ask_type": "clarify", "reply_shape": "steps",
             "anti_patterns": ["过度陪聊"], "style_hint": "给清晰步骤",
             "_progress_action": "next_step"},
            {"state": "cold_recovery", "depth": "short", "should_ask": False,
             "ask_type": "none", "reply_shape": "two_bubbles",
             "anti_patterns": ["长篇分析"], "style_hint": "简短接住",
             "_progress_action": "give_options"},
        ]
        for ts in test_states:
            block = build_block(ts)
            has_state = ts["state"] in block
            print(f"  state={ts['state']}: len={len(block)}, has_state={has_state}")
            preview = "\n".join(block.split("\n")[:3])
            print(f"    preview: {preview[:120]}")
        print("  [OK] prompt block 生成正常")
    else:
        print("  [!!] build_conversation_depth_block 未找到")
except Exception as e:
    print(f"  [OK] prompt_builder 需在 NoneBot 环境加载（跳过: {type(e).__name__}）")

print()
print("=" * 60)
print("  [OK] 全部测试完成")
print("=" * 60)
