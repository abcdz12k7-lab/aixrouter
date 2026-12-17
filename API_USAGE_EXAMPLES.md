# API Usage Examples — Aix Gemini Gateway

Base URL: `https://aixrouter.onrender.com/v1`  
Authentication: `Authorization: Bearer $GATEWAY_API_KEY`

See runnable files in [examples/](examples/):
- **PowerShell**: `examples/powershell_example.ps1` and `scripts/*.ps1`
- **cURL**: `examples/curl_example.sh`
- **Python**: `examples/python_example.py`
- **Node.js**: `examples/node_example.js`
- **TypeScript**: `examples/typescript_example.ts`
- **Flutter / Dart (via secure backend)**: `examples/flutter_backend_example.dart`
- **Postman**: `examples/postman_collection.json`
- **OpenCode**: `examples/opencode.json`
- **ProRouter**: `examples/pro_router_aixgateway.md`

## Quick cURL Examples

### List Models
```bash
curl -s https://aixrouter.onrender.com/v1/models \
  -H "Authorization: Bearer $GATEWAY_API_KEY"
```

### Chat Completion (`aix-auto`)
```bash
curl -s https://aixrouter.onrender.com/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"aix-auto","messages":[{"role":"user","content":"Reply with AIX_AI_WORKING"}],"stream":false}'
```

### Streaming
```bash
curl -N https://aixrouter.onrender.com/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"aix-auto","messages":[{"role":"user","content":"Hello"}],"stream":true}'
```
