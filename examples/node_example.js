// Aix Gemini Gateway -- Node.js OpenAI SDK example (streaming)
// Install: npm install openai
// Env:     GATEWAY_BASE_URL=https://<service>.onrender.com/v1
//          GATEWAY_API_KEY=sk-aix-...
import OpenAI from "openai";

const client = new OpenAI({
  baseURL: process.env.GATEWAY_BASE_URL,
  apiKey: process.env.GATEWAY_API_KEY,
});

const model = process.env.GATEWAY_MODEL || "gemini-3.5-flash-thinking";

// Non-streaming
const completion = await client.chat.completions.create({
  model,
  messages: [{ role: "user", content: "Write a JavaScript calculator program" }],
});
console.log(completion.choices[0].message.content);

// Streaming
const stream = await client.chat.completions.create({
  model,
  messages: [{ role: "user", content: "Write a JavaScript calculator program" }],
  stream: true,
});
for await (const chunk of stream) {
  const delta = chunk.choices[0]?.delta?.content;
  if (delta) process.stdout.write(delta);
}
console.log();
