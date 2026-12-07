# Demo deployment runbook

This is an intentional demo-only setup: the frontend is hosted on Vercel, while FastAPI, the existing SQLite database, document storage, and Ollama remain on the MacBook. Cloudflare Quick Tunnel provides public access to the local API.

Authentication is not implemented. Anyone who obtains the public tunnel URL may read, upload, edit, archive, or download demo invoice data. **Do not use real, confidential, or sensitive company invoices with this public demo.** This setup is not secure for production.

## Vercel frontend configuration

In the Vercel project's Environment Variables settings, set `VITE_API_BASE_URL` to the current Cloudflare Quick Tunnel origin:

```text
VITE_API_BASE_URL=https://<current-cloudflare-quick-tunnel-url>
```

Replace the placeholder with the HTTPS URL printed by `cloudflared`. Use only the origin: do not append `/api` or a trailing slash. Vite embeds this value at build time, so redeploy the frontend after setting or changing it.

The backend's `CORS_ORIGINS` must include the exact Vercel frontend origin, such as `https://<your-vercel-frontend-origin>`, with no path or trailing slash. Set this in the backend environment before starting FastAPI. If you also use the local Vite frontend, include both local origins and the Vercel origin as comma-separated values.

## Start the demo stack

1. Start Ollama on the MacBook and ensure the configured `qwen2.5:3b` model is available at `http://127.0.0.1:11434`.
2. Start FastAPI on the MacBook with the existing demo database and local document storage paths. From `backend/`, load the environment and run:

   ```sh
   cd backend
   source .venv/bin/activate
   set -a
   source .env
   set +a
   export INVOICE_DATABASE_URL="sqlite:///$HOME/invoice-processing-system-db-backups/invoices-demo.db"
   export INVOICE_DOCUMENT_STORAGE_PATH="$HOME/invoice-processing-system-db-backups/invoice-demo-public/documents"
   export INVOICE_STORAGE_BACKEND=local
   export OLLAMA_BASE_URL=http://127.0.0.1:11434
   export OLLAMA_MODEL=qwen2.5:3b
   export CORS_ORIGINS="https://<your-vercel-frontend-origin>"
   uvicorn main:app --host 127.0.0.1 --port 8000
   ```

   Keep the existing database and document paths unchanged. For local Vite development, use the local CORS origins from `.env` along with the Vercel origin if both frontends need access.
3. In a separate terminal on the MacBook, start the public Quick Tunnel:

   ```sh
   cloudflared tunnel --url http://127.0.0.1:8000
   ```

4. Copy the HTTPS URL printed by `cloudflared` into Vercel as `VITE_API_BASE_URL`, then redeploy the frontend. A new Quick Tunnel receives a different URL; update the Vercel variable and redeploy whenever that happens.

The MacBook must remain awake and connected to the internet, and FastAPI, `cloudflared`, and Ollama must remain running for the demo to work.

## Local development

The backend reads environment variables from the shell; it does not load `.env` files itself. Create `backend/.env` from the example if needed, then load it before starting FastAPI. Use the demo database explicitly so the original `backend/invoices.db` is not selected:

```sh
cd backend
cp -n .env.example .env
source .venv/bin/activate
set -a
source .env
set +a
export INVOICE_DATABASE_URL="sqlite:///$HOME/invoice-processing-system-db-backups/invoices-demo.db"
export INVOICE_DOCUMENT_STORAGE_PATH="$HOME/invoice-processing-system-db-backups/invoice-demo-public/documents"
export INVOICE_STORAGE_BACKEND=local
export OLLAMA_BASE_URL=http://127.0.0.1:11434
export OLLAMA_MODEL=qwen2.5:3b
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Start the frontend from `frontend/`:

```sh
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Vite proxies `/api` requests to `http://127.0.0.1:8000` by default, so local browser requests use the Vite origin. Ollama remains local; configure `OLLAMA_BASE_URL` as `http://127.0.0.1:11434` if needed.

## Data and network safety

The old authentication tables and rows remain untouched in the existing SQLite database to honor the data-preservation requirement. The application no longer defines or uses them. No database or uploaded document was modified or migrated.

The backend uses the existing absolute-path SQLite database and configured local document directory. Do not substitute `backend/invoices.db`, `backend/uploads`, or `backend/local_document_store`; the configured document directory was absent during the audit, and the 28 files in `backend/uploads` could not be matched to invoice records. Startup only verifies the existing schema; it does not initialize or migrate the active database.

The Vite development server proxies `/api` to the loopback FastAPI server. This runbook intentionally documents the public Quick Tunnel demo, not a production deployment; the tunnel does not add authentication or production security.

Keep populated environment files, database URLs, and storage credentials out of source control.
