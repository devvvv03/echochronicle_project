# EchoChronicle
AI-powered organizational memory platform. Every Insight Has a History. Every Memory Has a Future.

## Structure
- `frontend/` static website (deploy on Vercel, root directory = frontend)
- `backend/` FastAPI + Supabase (pgvector) + Claude + OpenAI embeddings (deploy on Render using render.yaml)

## Setup
1. Supabase: create project, run `backend/schema.sql`, create private Storage bucket `documents`.
2. Render: New > Blueprint > pick this repo. Set SUPABASE_URL, SUPABASE_SERVICE_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY.
3. Vercel: import this repo, set Root Directory to `frontend`, deploy.
4. Open the site > Team & Settings > paste the Render URL > Connect backend.

Never commit API keys. The frontend also works alone in demo mode with sample data.
