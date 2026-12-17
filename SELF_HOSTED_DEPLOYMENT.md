# Complete Self-Hosted Deployment Guide (Oracle Cloud Always Free -> HTTPS Domain)

This guide deploys **Aix AI Gateway + Private Ollama + Automatic HTTPS (Caddy)** with **zero external AI API keys** on **Oracle Cloud Always Free (`VM.Standard.A1.Flex`: 4 ARM OCPUs, 24 GB RAM, 200 GB SSD, ₹0/month)**.

## 1. Create Your Oracle Cloud Account & VM
1. Open **https://www.oracle.com/cloud/free/** and click **Start for free**.
2. Select Home Region **India West (Mumbai)** or **India South (Hyderabad)** (cannot be changed later).
3. Verify identity with a credit/debit card (no upfront charge) and upgrade to **Pay As You Go** in **Billing & Cost Management -> Upgrade** so you can allocate the full **4 OCPUs + 24 GB RAM** Always Free limit.
4. Go to **Compute -> Instances -> Create Instance**:
   - **Image**: Ubuntu 24.04 Minimal (aarch64)
   - **Shape**: `VM.Standard.A1.Flex` -> **4 OCPUs**, **24 GB RAM**
   - **Boot Volume**: **100 GB** (stays well within 200 GB Always Free limit)
   - **SSH Keys**: Download the private key (`oracle-aix.key`).
5. Open ports `80` and `443` in **VCN -> Security Lists -> Default Security List -> Add Ingress Rules** (`0.0.0.0/0`, TCP `80,443`). Never open port `11434`!

## 2. Point Your Domain (Optional, for `https://api.aixphonic.com/v1`)
In your DNS provider (e.g. Cloudflare), add an **A record**:
- **Name**: `api` (for `api.aixphonic.com`)
- **IPv4**: `<your-oracle-public-ip>`
- **Proxy**: DNS Only (grey cloud) while Caddy issues the Let's Encrypt certificate, or Full (Strict) after.

## 3. Connect & Install on the Server
```bash
ssh -i oracle-aix.key ubuntu@<your-oracle-public-ip>
sudo apt-get update && sudo apt-get install -y git python3
git clone https://github.com/srikanthcode/aix-gemini-gateway.git
cd aix-gemini-gateway
chmod +x deployment/*.sh scripts/*.sh
./deployment/install.sh
```
Open Ubuntu firewall ports:
```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save || true
```

## 4. Configure `.env` and Start
```bash
python3 scripts/generate_api_key.py   # copy the generated sk-aix-... key
nano .env
```
Set:
```env
APP_ENV=production
GATEWAY_API_KEYS=sk-aix-YOUR_GENERATED_KEY
DEFAULT_PROVIDER=ollama
PROVIDER_PRIORITY=ollama
ENABLE_PROVIDER_FALLBACK=false
DEFAULT_MODEL=qwen2.5-coder:7b
OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_NUM_CTX=32768
AIX_AGENT_MODEL=qwen2.5-coder:7b
AIX_CODE_MODEL=qwen2.5-coder:7b
AIX_DOMAIN=api.aixphonic.com
```
Start CPU profile & pull model:
```bash
./deployment/deploy.sh cpu
./scripts/download_model.sh qwen2.5-coder:7b
./deployment/healthcheck.sh https://api.aixphonic.com/health
```

## 5. Operations (Update, Backup, Stop)
- **Update**: `./deployment/update.sh cpu`
- **Backup**: `./deployment/backup.sh`
- **Logs**: `docker compose logs -f aix-gateway`
- **Stop completely**: `docker compose down` (and terminate the VM in Oracle Console if you no longer need it).
