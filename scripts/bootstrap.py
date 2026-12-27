"""Generate a fresh LOCAL environment, optionally registering a new sandbox tenant.
Never overwrites an existing .env or prints credentials."""
import argparse
import secrets
from pathlib import Path
import httpx
from cryptography.fernet import Fernet

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--tenant",action="store_true")
    parser.add_argument("--public-demo",action="store_true",help="Expose synthetic demo tenant to visitors")
    args=parser.parse_args()
    p=Path(".env")
    if p.exists(): raise SystemExit(".env already exists; not overwritten.")
    password=secrets.token_hex(20)
    key=""
    if args.tenant:
        response=httpx.post("https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants",json={"name":"rescueflow-"+secrets.token_hex(4)},timeout=30)
        response.raise_for_status()
        data=response.json()
        key=data.get("api_key") or data.get("key") or data.get("tms_api_key") or ""
        if not key: raise SystemExit("Tenant created but API key field not recognized. Inspect response locally.")
    text=(
        "TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net\n"
        f"TMS_API_KEY={key}\nENABLE_EVAL_HOOKS=true\nENABLE_WORKER=true\nENABLE_POLLING=true\n"
        f"PII_HASH_KEY={secrets.token_hex(32)}\nDATA_ENCRYPTION_KEY={Fernet.generate_key().decode()}\n"
        f"POSTGRES_PASSWORD={password}\nDATABASE_URL=postgresql+asyncpg://rescueflow:{password}@127.0.0.1:5435/rescueflow\n"
        f"OPS_ACCESS_TOKEN={secrets.token_hex(24)}\nPUBLIC_DEMO={'true' if args.public_demo else 'false'}\n"
        "POLL_SECONDS=8\nREMINDER_SECONDS=900\nHANDOFF_SECONDS=900\nESTIMATED_MESSAGE_COST_INR=0.25\n"
    )
    p.write_text(text)
    print("Created .env with fresh local secrets. " + ("Sandbox tenant registered." if key else "Add a sandbox key locally if desired."))
if __name__=="__main__":main()
