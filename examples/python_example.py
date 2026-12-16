# Aix Gemini Gateway -- Python OpenAI SDK examples (streaming + tools)
# Install: pip install openai
# Env:     GATEWAY_BASE_URL=https://<service>.onrender.com/v1
#          GATEWAY_API_KEY=sk-aix-...
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["GATEWAY_BASE_URL"],
    api_key=os.environ["GATEWAY_API_KEY"],
)

MODEL = os.environ.get("GATEWAY_MODEL", "gemini-3.5-flash-thinking")


def non_streaming():
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Write a Python calculator program"}],
    )
    print(response.choices[0].message.content)


def streaming():
    stream = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Write a Python calculator program"}],
        stream=True,
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            print(delta, end="", flush=True)
    print()


def tool_calling():
    tools = [{
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the weather for a city",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }]
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "What's the weather in Tokyo?"}],
        tools=tools,
    )
    message = response.choices[0].message
    print("content:", message.content)
    print("tool_calls:", message.tool_calls)


if __name__ == "__main__":
    non_streaming()
    streaming()
    tool_calling()
