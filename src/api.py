"""测试SiliconFlow API是否正常"""
import asyncio
import os
from openai import AsyncOpenAI

SF_API_KEY = os.getenv("SILICONFLOW_API_KEY", "").strip()
if not SF_API_KEY:
    print("错误：未设置 SILICONFLOW_API_KEY 环境变量")
    print("请在 .env 文件中设置：SILICONFLOW_API_KEY=your_api_key_here")
    exit(1)

client = AsyncOpenAI(
    api_key=SF_API_KEY,
    base_url="https://api.siliconflow.cn/v1"
)

async def test():
    try:
        r = await client.chat.completions.create(
            model="deepseek-ai/DeepSeek-V3.2",
            messages=[{"role": "user", "content": "你好"}],
            max_tokens=50,
            temperature=0.7
        )
        print("✅ 成功！回复：", r.choices[0].message.content)
    except Exception as e:
        print(f"❌ 失败！错误：{type(e).__name__}: {e}")

asyncio.run(test())