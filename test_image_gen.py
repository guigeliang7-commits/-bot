"""测试生图 API —— 直接调用，诊断 504 等问题"""

import os, sys, json, time, asyncio, httpx
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())

API_KEY = os.getenv("IMAGE_GEN_API_KEY", "").strip()
BASE_URL = os.getenv("IMAGE_GEN_BASE_URL", "").strip() or "https://newapi-shanghai.qianye.host"
MODEL = "gpt-image-2"

if not API_KEY:
    print("[FAIL] IMAGE_GEN_API_KEY 未设置，请在 .env 中添加")
    sys.exit(1)

print(f"API Key : {API_KEY[:12]}...{API_KEY[-4:]}")
print(f"Base URL: {BASE_URL}")
print(f"Model   : {MODEL}")
print()

async def test_models():
    """尝试不同模型名，看哪个能用"""
    models_to_try = [
        "gemini-3.1-flash-image",
        "gpt-image-2",
        "gpt-image-2-2k",
        "gpt-image-2-4k",
    ]

    async with httpx.AsyncClient(timeout=180) as client:
        for model in models_to_try:
            print(f"[测试] 模型={model} ...", end=" ", flush=True)
            try:
                resp = await client.post(
                    f"{BASE_URL}/v1/images/generations",
                    headers={
                        "Authorization": f"Bearer {API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "prompt": "a cute cat",
                        "n": 1,
                        "size": "1024x1024",
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    images = data.get("data", []) or data.get("images", [])
                    if images:
                        url = images[0].get("url", "")
                        print(f"OK! HTTP 200, url={url[:60]}...")
                    else:
                        print(f"OK HTTP 200 but no images: {json.dumps(data, ensure_ascii=False)[:200]}")
                elif resp.status_code == 504:
                    print(f"504 Gateway Timeout (服务器超时)")
                else:
                    print(f"HTTP {resp.status_code}: {resp.text[:200]}")
            except Exception as e:
                print(f"异常: {type(e).__name__}: {e}")

async def test_list_models():
    """尝试列出可用模型"""
    print("\n[测试] 列出可用模型 ...")
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            resp = await client.get(
                f"{BASE_URL}/v1/models",
                headers={"Authorization": f"Bearer {API_KEY}"},
            )
            if resp.status_code == 200:
                data = resp.json()
                models = data.get("data", [])
                if models:
                    print(f"  可用模型数: {len(models)}")
                    for m in models[:10]:
                        print(f"    - {m.get('id', m)}")
                else:
                    print(f"  返回了但无模型列表: {json.dumps(data, ensure_ascii=False)[:300]}")
            else:
                print(f"  HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"  异常: {e}")

async def test_raw_endpoint():
    """测试根路径"""
    print("\n[测试] 直接访问根路径 ...")
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            resp = await client.get(BASE_URL)
            print(f"  HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"  异常: {e}")

        try:
            resp = await client.get(f"{BASE_URL}/v1/")
            print(f"  /v1/ HTTP {resp.status_code}")
        except Exception as e:
            print(f"  /v1/ 异常: {e}")

if __name__ == "__main__":
    asyncio.run(test_raw_endpoint())
    asyncio.run(test_list_models())
    asyncio.run(test_models())
    print("\n测试完成")
