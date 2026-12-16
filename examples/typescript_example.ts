// Aix Gemini Gateway -- TypeScript OpenAI SDK example
// Install: npm install openai
import OpenAI from "openai";

const client: OpenAI = new OpenAI({
  baseURL: process.env.GATEWAY_BASE_URL,
  apiKey: process.env.GATEWAY_API_KEY,
});

const model: string = process.env.GATEWAY_MODEL ?? "gemini-3.5-flash-thinking";

const completion = await client.chat.completions.create({
  model,
  messages: [
    { role: "system", content: "You are a helpful coding assistant." },
    { role: "user", content: "Write a TypeScript calculator program" },
  ],
});

const text: string | null = completion.choices[0].message.content;
console.log(text);
