"""
proactive_strategy 测试 (12 场景)
用法: python test_proactive_strategy.py
"""
import sys
import os
import importlib.util as iu
import importlib.machinery as im

pkg = os.path.join(os.path.dirname(__file__), "src", "plugins", "xiaooan")
loader = im.SourceFileLoader("proactive_strategy",
                              os.path.join(pkg, "proactive_strategy.py"))
spec = iu.spec_from_loader("proactive_strategy", loader)
mod = iu.module_from_spec(spec)
sys.modules["proactive_strategy"] = mod
spec.loader.exec_module(mod)

classify_away = mod.classify_user_away
choose_intent = mod.choose_proactive_intent
handle_cold = mod.handle_proactive_cold_reply
get_length = mod.get_length_guide
ensure_state = mod.ensure_proactive_state
record_send = mod.record_proactive_send
record_rescue = mod.record_proactive_rescue

passed = 0
failed = 0

def check(name, condition, msg=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  [OK] {name}")
    else:
        failed += 1
        print(f"  [XX] {name}  {msg}")

# ════════════════════════════════
print("=" * 60)
print("  proactive_strategy 12 场景测试")
print("=" * 60)

# 场景1: 用户说"我要去上课了" → no_send
print("\n[场景1] 用户最后说'我要去上课了'")
r = choose_intent(rel_level="close", gap_min=15, last_user_text="我要去上课了")
check("场景1: no_send", not r["should_send"],
      f"intent={r['intent']}, reason={r['reason']}")

# 场景2: 用户说"晚安" → no_send
print("\n[场景2] 用户最后说'晚安'")
r = choose_intent(rel_level="close", gap_min=15, last_user_text="晚安")
check("场景2: no_send", not r["should_send"])

# 场景3: stranger 关系 → no_send
print("\n[场景3] stranger 关系")
r = choose_intent(rel_level="stranger", gap_min=30,
                  recent_dialogue="今天天气不错", latest_topic="天气")
check("场景3: no_send for stranger", not r["should_send"])

# 场景4: close + 最近聊 GGAC → continue_topic 或 task_followup
print("\n[场景4] close + 最近聊 GGAC")
r = choose_intent(
    rel_level="close", gap_min=20,
    latest_topic="GGAC比赛",
    recent_dialogue="对方: 我最近在准备GGAC比赛\n小安: 概念设计方向吗",
    memory_packet={"relevant_memories": [
        {"content": "用户正在准备GGAC比赛", "category": "task"}
    ], "should_use_memory": True},
)
check("场景4: continue_topic 或 task_followup",
      r["intent"] in ("continue_topic", "task_followup"),
      f"intent={r['intent']}")

# 场景5: 用户说"明天要交作业" → task_followup
print("\n[场景5] 用户最近提到'明天要交作业'")
r = choose_intent(
    rel_level="close", gap_min=20,
    memory_packet={"relevant_memories": [
        {"content": "用户明天要交作业", "category": "open_loop"}
    ], "should_use_memory": True},
)
check("场景5: task_followup", r["intent"] == "task_followup",
      f"intent={r['intent']}")

# 场景6: 用户最近情绪 anxious → emotional_checkin
print("\n[场景6] 用户最近情绪 anxious")
r = choose_intent(
    rel_level="close", gap_min=15,
    memory_packet={"relevant_memories": [
        {"content": "用户表达了焦虑的情绪", "category": "emotion"}
    ], "should_use_memory": True},
)
check("场景6: emotional_checkin", r["intent"] == "emotional_checkin",
      f"intent={r['intent']}")

# 场景7: 无话题 + close → playful_ping 或 casual_share
print("\n[场景7] 无话题但关系 close + 长间隔")
r = choose_intent(rel_level="close", gap_min=30,
                  recent_dialogue="对方: 嗯\n小安: 好的")
check("场景7: playful_ping 或 casual_share",
      r["intent"] in ("playful_ping", "casual_share"),
      f"intent={r['intent']}")

# 场景8: 长度按 depth 控制
print("\n[场景8] 消息长度按 depth 控制")
check("tiny <= 25", get_length("tiny")["max_chars"] == 25)
check("short <= 80", get_length("short")["max_chars"] == 80)
check("normal <= 150", get_length("normal")["max_chars"] == 150)
check("deep <= 260", get_length("deep")["max_chars"] == 260)
check("群聊 <= 30", get_length("tiny", is_group=True)["max_chars"] == 30)

# 场景9: 用户回"哈哈" → should_rescue=True
print("\n[场景9] 主动后用户回'哈哈'")
r = handle_cold(user_text="哈哈", last_proactive_intent="task_followup")
check("场景9: should_rescue=True", r["should_rescue"])
check("   rescue_style=give_options", r["rescue_style"] == "give_options",
      f"style={r['rescue_style']}")

# 场景10: 用户回"算了不聊了" → should_rescue=False
print("\n[场景10] 主动后用户回'算了不聊了'")
r = handle_cold(user_text="算了不聊了", last_proactive_intent="task_followup")
check("场景10: should_rescue=False", not r["should_rescue"])

# 场景11: 当天主动次数超限 → 不发送
print("\n[场景11] 当天 close 主动 2 次后")
r = choose_intent(rel_level="close", gap_min=30, proactive_count_today=2,
                  recent_dialogue="对方: GGAC好难\n小安: 先定方向")
check("场景11: no_send 超限", not r["should_send"],
      f"reason={r['reason']}")

# 场景12: 群聊不主动
print("\n[场景12] 群聊场景")
r = choose_intent(rel_level="close", gap_min=30, is_group=True,
                  recent_dialogue="对方: 今天天气不错")
check("场景12: no_send for group", not r["should_send"])

# ── 补充: 拒绝后绝对不打扰 ──
print("\n[补充] 用户说'别烦我'")
check("reject → no_send", not choose_intent(
    rel_level="intimate", gap_min=30,
    last_user_text="别烦我")["should_send"])

# ── 补充: 软离开后等更久 ──
print("\n[补充] 软离开'我忙一会' + 30min → 不发送")
r = choose_intent(rel_level="close", gap_min=30, last_user_text="我忙一会")
check("soft leave + short gap → no_send", not r["should_send"])

# 软离开 + 足够久 → 可以发
r = choose_intent(rel_level="close", gap_min=65, last_user_text="我忙一会",
                  latest_topic="Blender", recent_dialogue="对方: Blender贴图怎么连")
check("soft leave + 65min + topic → allow", r["should_send"])

# ── 补充: 状态管理 ──
print("\n[补充] 状态管理")
st = {}
ensure_state(st)
check("补全默认值", st["proactive_count"] == 0 and not st["proactive_rescue_used"])

record_send(st, "task_followup", "test")
check("记录发送", st["proactive_count"] == 1 and st["last_proactive_intent"] == "task_followup")

record_rescue(st)
check("记录补救", st["proactive_rescue_used"] is True)

# 重复记录发送 (count递增)
record_send(st, "casual_share", "test2")
check("计数递增", st["proactive_count"] == 2)

print()
print("=" * 60)
print(f"  结果: {passed}/{passed+failed} 通过")
if failed == 0:
    print("  [OK] 全部通过!")
print("=" * 60)
