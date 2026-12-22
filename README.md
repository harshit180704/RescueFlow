# RescueFlow AI

Round 2 FDE challenge — Dellivery NDR rescue. This starter contains milestone 1 (discovery and TMS transport), **not the finished submission**.

## Windows PowerShell
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q
Copy-Item .env.example .env
```

Create a sandbox tenant using `POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants` with JSON `{"name":"rescueflow-dev"}`. Inspect the response locally and place the returned key in `.env` as `TMS_API_KEY`. Never share the key or raw customer records. Probe the response schema without printing values:

```powershell
python -m scripts.smoke_tms
```

Keep the original pilot pack outside Git. The mock tests simulate API behavior; they do not verify live TMS response schemas, exact serviceability fields or server-side deduplication. The operation ledger, API hooks, agent, polling, reminders, UI, deployment and evaluation harness remain to be implemented. The existing client is designed for one process; distributed limits require additional coordination.

See [discovery](docs/discovery.md) and [architecture](ARCHITECTURE.md).
