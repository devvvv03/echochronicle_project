# Echochronicle backend
1. Create a Supabase project, run `schema.sql`, create a private Storage bucket named `documents`.
2. `cp .env.example backend/.env`, fill in keys.
3. `cd backend && pip install -r requirements.txt && uvicorn main:app --reload`
4. Deploy to Render: build `pip install -r requirements.txt`, start `uvicorn main:app --host 0.0.0.0 --port $PORT`.
