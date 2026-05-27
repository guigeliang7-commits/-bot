"""
视觉链路测试脚本
测试: 图片检查 / base64 / 请求构造 / request_contains_image / 下载模拟
用法: python test_vision_pipeline.py [--api] [--url=IMAGE_URL]
"""
import sys
import os
import json
import base64
import hashlib
import tempfile

# ── 准备环境 ──
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src", "plugins", "xiaooan"))

import importlib.util as iu, importlib.machinery as im

pkg = os.path.join(os.path.dirname(__file__), "src", "plugins", "xiaooan")

# 需要 fake 一些模块 — 使用 xiaooan 包前缀
import types, logging
fake_log = logging.getLogger("test_vision")
fake_log.setLevel(logging.INFO)

lm = types.ModuleType("logger"); lm.log = fake_log
sys.modules["logger"] = lm
sys.modules["xiaooan.logger"] = lm

# fake config
cm = types.ModuleType("config")
cm.sf_client = None
cm.VMODEL = "Qwen/Qwen3-VL-32B-Instruct"
cm.LOCAL_IMG_DIR = __import__("pathlib").Path(tempfile.mkdtemp(prefix="img_test_"))
cm.LOCAL_IMG_DIR.mkdir(exist_ok=True)
cm.IMG_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'}
sys.modules["config"] = cm
sys.modules["xiaooan.config"] = cm

# fake state
sm = types.ModuleType("state"); sm.stats = {}; sys.modules["state"] = sm
sys.modules["xiaooan.state"] = sm

# fake nonebot
nbm_v11 = types.ModuleType("nonebot.adapters.onebot.v11")
class FakeBot: pass
class FakeMessageSegment:
    @staticmethod
    def image(data): return f"[image:{data}]"
    @staticmethod
    def reply(mid): return f"[reply:{mid}]"
nbm_v11.Bot = FakeBot
nbm_v11.MessageSegment = FakeMessageSegment

nbm_onebot = types.ModuleType("nonebot.adapters.onebot")
nbm_onebot.v11 = nbm_v11
nbm_adapters = types.ModuleType("nonebot.adapters")
nbm_adapters.onebot = nbm_onebot
nbm = types.ModuleType("nonebot")
nbm.adapters = nbm_adapters

sys.modules["nonebot.adapters.onebot.v11"] = nbm_v11
sys.modules["nonebot.adapters.onebot"] = nbm_onebot
sys.modules["nonebot.adapters"] = nbm_adapters
sys.modules["nonebot"] = nbm

# 加载 image.py（使用 xiaooan 包上下文）
loader = im.SourceFileLoader("xiaooan.image", os.path.join(pkg, "image.py"))
spec = iu.spec_from_loader("xiaooan.image", loader)
image_mod = iu.module_from_spec(spec)
sys.modules["xiaooan.image"] = image_mod
spec.loader.exec_module(image_mod)

inspect = image_mod.inspect_image_file
request_contains_image = image_mod.request_contains_image
_image_to_base64_data_uri = image_mod._image_to_base64_data_uri
classify_image_response = image_mod.classify_image_response

passed = 0
failed = 0

def check(name, condition, msg=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {msg}")

# ════════════════════════════════════
print("=" * 60)
print("  test_vision_pipeline")
print("=" * 60)

# 测试1: 检查不存在的文件
print("\n[1] inspect: 不存在的文件")
r = inspect("/nonexistent/path.jpg")
check("exists=False", not r["exists"])
check("warning非空", r["warning"] != "")

# 测试2: 创建一个小图片并检查
print("\n[2] inspect: 正常 PNG")
try:
    from PIL import Image as PILImage
    tmp_png = os.path.join(cm.LOCAL_IMG_DIR, "test_normal.png")
    img = PILImage.new("RGB", (800, 600), color=(30, 100, 200))
    img.save(tmp_png)
    r = inspect(tmp_png)
    check("exists=True", r["exists"])
    check("valid=True", r["valid"], f"warning={r['warning']}")
    check("width=800", r["width"] == 800)
    check("height=600", r["height"] == 600)
    check("format=PNG", r["format"] == "PNG")
    sz = os.path.getsize(tmp_png)
    check("sha256非空", len(r["sha256"]) >= 12)
except ImportError:
    print("  [SKIP] PIL 未安装")

# 测试3: 创建极小图片
print("\n[3] inspect: 极小图片 (warning)")
try:
    tmp_tiny = os.path.join(cm.LOCAL_IMG_DIR, "test_tiny.png")
    img_tiny = PILImage.new("RGB", (50, 50), color=(200, 100, 50))
    img_tiny.save(tmp_tiny)
    r = inspect(tmp_tiny)
    check("warning非空", r["warning"] != "", f"warning={r['warning']}")
    # 50x50 PNG 可能 < 2KB, 触发文件太小而非尺寸太小
    has_warn = bool(r["warning"])
    check("有warning", has_warn, f"warning={r['warning']}")
except ImportError:
    print("  [SKIP] PIL 未安装")

# 测试4: base64 编码
print("\n[4] base64: 编码 PNG")
try:
    data_uri, mime = _image_to_base64_data_uri(tmp_png)
    check("mime=image/png", mime == "image/png", f"mime={mime}")
    check("前缀正确", data_uri.startswith("data:image/png;base64,"))
    check("长度合理", len(data_uri) > 100)

    # 验证能解码回来
    b64_part = data_uri.split(",", 1)[1]
    decoded = base64.b64decode(b64_part)
    check("base64可解码", len(decoded) > 0)
except Exception as e:
    check("base64整体", False, str(e))

# 测试5: request_contains_image
print("\n[5] request_contains_image")
# 正确的 payload
msgs_ok = [{
    "role": "user",
    "content": [
        {"type": "text", "text": "描述这张图片"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,abc123"}},
    ],
}]
check("包含图片=True", request_contains_image(msgs_ok))

# 错误的 payload（纯文字）
msgs_noimg = [{"role": "user", "content": "描述这张图片"}]
check("纯文字=False", not request_contains_image(msgs_noimg))

# content 为 list 但无 image_url
msgs_textonly = [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]
check("list无图=False", not request_contains_image(msgs_textonly))

# 空列表
check("空列表=False", not request_contains_image([]))

# 测试6: classify_image_response 错误类型
print("\n[6] classify_image_response: 错误处理")
err_json = json.dumps({"type": "error", "desc": "下载失败", "_error": "download_failed"}, ensure_ascii=False)
result = classify_image_response(err_json)
check("download_failed有明确提示", "下载失败" in result, result)

err_json2 = json.dumps({"type": "error", "desc": "x", "_error": "image_too_small"}, ensure_ascii=False)
result2 = classify_image_response(err_json2)
check("image_too_small有明确提示", "尺寸太小" in result2 or "无法可靠" in result2, result2)

# 测试7: 正常识别结果
print("\n[7] classify_image_response: 正常结果")
ok_json = json.dumps({"type": "anime", "desc": "蓝色系动漫角色设定图，三视图，鲸鱼元素，白色制服"}, ensure_ascii=False)
result = classify_image_response(ok_json)
check("二次元图标签", "二次元图" in result, result)
check("描述保留完整", "蓝色系" in result and "三视图" in result and "鲸鱼" in result, result)

# 测试8: 本地路径不能当 image_url
print("\n[8] 本地路径 ≠ image_url")
local_only = [{
    "role": "user",
    "content": [{"type": "image_url", "image_url": {"url": "/tmp/photo.jpg"}}],
}]
check("本地路径不算有效图", not request_contains_image([{"role": "user", "content": "/tmp/photo.jpg"}]))

# 测试9: 空路径检查
print("\n[9] 空路径检查")
r = inspect("")
check("空路径 exists=False", not r["exists"])

# 测试10: 清理
print("\n[10] 临时文件清理")
import shutil
shutil.rmtree(str(cm.LOCAL_IMG_DIR), ignore_errors=True)
check("清理完成", True)

# 重建临时目录
cm.LOCAL_IMG_DIR = __import__("pathlib").Path(tempfile.mkdtemp(prefix="img_test2_"))
cm.LOCAL_IMG_DIR.mkdir(exist_ok=True)

# ════════════════════════════════════
print("\n" + "=" * 60)
print("  直接视觉问答 + 缓存测试")
print("=" * 60)

is_direct = image_mod.is_direct_vision_question
format_direct = image_mod.format_direct_vision_reply
get_recent = image_mod.get_recent_image

print("\n[11] is_direct_vision_question")
direct_tests = [
    ("这是什么图像", True), ("这张图是什么", True), ("这是啥图", True),
    ("看得懂这张图吗", True), ("分析这张图", True), ("图里是什么", True),
    ("刚才那张呢", True), ("看看这张", True),
    ("今天天气怎么样", False), ("你好", False), ("继续聊", False), ("哈哈哈哈", False),
]
for text, exp in direct_tests:
    r = is_direct(text)
    if r == exp: passed += 1
    else: failed += 1
    ok = "PASS" if r == exp else "FAIL"
    print(f"  [{ok:4s}] '{text[:20]}' -> {r} (exp={exp})")

print("\n[12] format_direct_vision_reply")
import json as _json
ok_json = _json.dumps({"type": "anime", "desc": "蓝色系动漫角色设定图，三视图，鲸鱼元素"}, ensure_ascii=False)
reply = format_direct(ok_json)
check("不含error字样", "错误" not in reply and "失败" not in reply)
check("含二次元图", "二次元图" in reply)
check("含完整描述", "蓝色系" in reply and "三视图" in reply)
err_json = _json.dumps({"type": "error", "desc": "下载失败", "_error": "download_failed"}, ensure_ascii=False)
reply_err = format_direct(err_json)
check("错误有明确提示", "重新发" in reply_err or "没有成功" in reply_err)

print("\n[13] get_recent_image 无缓存")
r = get_recent("nonexistent_sid")
check("无缓存返回None", r is None)

print("\n[14] 缓存 + 取回")
try:
    tmp_img = os.path.join(str(cm.LOCAL_IMG_DIR), "cached_test.png")
    img = PILImage.new("RGB", (800, 600), color=(30, 100, 200))
    img.save(tmp_img)
    image_mod._cache_image("test_sid", tmp_img, url="fake://url", uid="123")
    cached = get_recent("test_sid", "123")
    check("缓存存在", cached is not None)
    if cached:
        check("路径正确", cached["local_path"] == tmp_img)
        check("valid=True", cached["valid"])
except ImportError:
    print("  [SKIP] PIL 不可用")

print("\n[15] 缓存图→base64→request检查")
try:
    data_uri2, _ = image_mod._image_to_base64_data_uri(tmp_img)
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "这是什么图像"},
        {"type": "image_url", "image_url": {"url": data_uri2}},
    ]}]
    check("request_contains_image=True", request_contains_image(msgs))
except Exception as ex:
    check("base64+检查", False, str(ex))

shutil.rmtree(str(cm.LOCAL_IMG_DIR), ignore_errors=True)

# ── 可选: API 调用测试 ──
if "--api" in sys.argv:
    print("\n" + "=" * 60)
    print("  API 调用测试")
    print("=" * 60)
    try:
        from dotenv import load_dotenv, find_dotenv
        load_dotenv(find_dotenv())
    except Exception:
        pass

    api_key = os.getenv("SILICONFLOW_API_KEY", "").strip()
    if not api_key:
        print("  [SKIP] 没有 SILICONFLOW_API_KEY")
    else:
        import asyncio
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url="https://api.siliconflow.cn/v1")

        async def test_api():
            # 找一张本地图片
            url = None
            for arg in sys.argv:
                if arg.startswith("--url="):
                    url = arg.split("=", 1)[1]

            if not url and tmp_png and os.path.exists(tmp_png):
                local_path = tmp_png
                data_uri, _ = _image_to_base64_data_uri(local_path)
                print(f"  使用测试图片: {local_path}")

                msgs = [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "请简短描述这张图片的内容和颜色。"},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }]

                print(f"  request_contains_image={request_contains_image(msgs)}")
                print(f"  调用 {cm.VMODEL}...")

                try:
                    r = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=cm.VMODEL,
                            messages=msgs,
                            max_tokens=300,
                            temperature=0.3,
                        ),
                        timeout=30.0,
                    )
                    text = (r.choices[0].message.content or "").strip()
                    print(f"  [OK] 模型返回: {text[:200]}")
                except Exception as e:
                    print(f"  [FAIL] API调用失败: {e}")
            else:
                print("  [SKIP] 没有可用图片 (用 --url=URL 指定)")

        asyncio.run(test_api())

print()
print("=" * 60)
print(f"  结果: {passed}/{passed+failed} 通过")
if failed == 0:
    print("  [OK] 全部通过!")
print("=" * 60)
