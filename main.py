import os, io, json, hashlib
from datetime import datetime, timezone
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import anthropic, openai
from supabase import create_client

app = FastAPI(title="EchoChronicle API")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("ALLOWED_ORIGINS", "*").split(","), allow_methods=["*"], allow_headers=["*"])
sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
cl, oa = anthropic.Anthropic(), openai.OpenAI()
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-6")
NONE = "No sufficient supporting organizational memory was found for this question."

def embed(t): return oa.embeddings.create(model="text-embedding-3-small", input=t).data[0].embedding
def llm(p, n=1500): return cl.messages.create(model=MODEL, max_tokens=n, messages=[{"role": "user", "content": p}]).content[0].text
def extract(name, raw):
    if name.lower().endswith(".pdf"):
        from pypdf import PdfReader; return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)
    if name.lower().endswith(".docx"):
        import docx; return "\n".join(p.text for p in docx.Document(io.BytesIO(raw)).paragraphs)
    return raw.decode("utf-8", "ignore")

class Q(BaseModel):
    question: str

@app.get("/health")
def health(): return {"status": "ok"}

@app.post("/ingest")
async def ingest(f: UploadFile):
    raw = await f.read(); text = extract(f.filename, raw); h = hashlib.sha256(text.encode()).hexdigest()
    if sb.table("documents").select("id").eq("sha256", h).execute().data: raise HTTPException(409, "Duplicate document")
    sb.storage.from_("documents").upload(f"{h}/{f.filename}", raw)
    out = llm('Return ONLY JSON {"summary","date","employees":[],"projects":[],"events":[],"problems":[],"solutions":[],"decisions":[{"title","reason","alternatives":[],"owner","expected"}]} from:\n' + text[:8000])
    x = json.loads(out[out.find("{"): out.rfind("}") + 1])
    d = sb.table("documents").insert({"title": f.filename, "sha256": h, "summary": x.get("summary"), "extracted": x, "storage_path": f"{h}/{f.filename}"}).execute().data[0]
    for i in range(0, len(text), 800):
        c = text[i:i + 800]; sb.table("chunks").insert({"document_id": d["id"], "content": c, "embedding": embed(c)}).execute()
    return {"id": d["id"], "extracted": x}

@app.post("/ask")
def ask(q: Q):
    hits = sb.rpc("match_chunks", {"query_embedding": embed(q.question), "match_count": 5}).execute().data
    hits = [h for h in hits if h["similarity"] > 0.25]
    if not hits: return {"answer": NONE, "sources": []}
    ids = list({h["document_id"] for h in hits}); docs = sb.table("documents").select("id,title,doc_date,access_count").in_("id", ids).execute().data
    for d in docs: sb.table("documents").update({"access_count": d["access_count"] + 1, "last_accessed": datetime.now(timezone.utc).isoformat()}).eq("id", d["id"]).execute()
    ctx = "\n".join(f"[{i+1}] {h['content']}" for i, h in enumerate(hits))
    ans = llm(f"Answer ONLY from the sources. Sections: DIRECT ANSWER, HISTORICAL CONTEXT, RELATED PROJECT, PREVIOUS SOLUTION, WHY RELEVANT, AI SUGGESTION (mark as not documented fact). If insufficient say: {NONE}\nQuestion: {q.question}\n{ctx}")
    return {"answer": ans, "sources": hits, "documents": docs}

@app.post("/forgotten")
def forgotten(q: Q):
    hits = sb.rpc("match_chunks", {"query_embedding": embed(q.question), "match_count": 12}).execute().data
    docs = {d["id"]: d for d in sb.table("documents").select("id,title,doc_date,access_count").in_("id", list({h["document_id"] for h in hits})).execute().data}
    return sorted(({**docs[h["document_id"]], "similarity": h["similarity"], "excerpt": h["content"]} for h in hits), key=lambda r: (r["access_count"], -r["similarity"]))[:5]
