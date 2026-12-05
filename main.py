import os, io, json, hashlib
from fastapi import FastAPI, UploadFile, File, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from supabase import create_client
from anthropic import Anthropic
from openai import OpenAI

sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
claude = Anthropic()
oai = OpenAI()
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
NO_EVIDENCE = "No sufficient supporting organizational memory was found for this question."

app = FastAPI(title="Echochronicle API")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "*").split(","), allow_methods=["*"], allow_headers=["*"])

def user(authorization: str = Header(None)):
    if not authorization: raise HTTPException(401, "Missing token")
    try: return sb.auth.get_user(authorization.replace("Bearer ", "")).user
    except Exception: raise HTTPException(401, "Invalid token")

def embed(texts): return [d.embedding for d in oai.embeddings.create(model="text-embedding-3-small", input=texts).data]

def ask_json(system, prompt):
    r = claude.messages.create(model=MODEL, max_tokens=3000, system=system + " Respond with JSON only.", messages=[{"role": "user", "content": prompt}])
    t = r.content[0].text.strip().removeprefix("```json").removesuffix("```").strip()
    return json.loads(t)

def extract_text(name, data):
    n = name.lower()
    if n.endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    if n.endswith(".docx"):
        import docx
        return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    if n.endswith((".txt", ".md")): return data.decode("utf-8", "ignore")
    raise HTTPException(400, "Unsupported file type")

def chunk(text, size=1000, overlap=150):
    return [text[i:i + size] for i in range(0, max(len(text), 1), size - overlap) if text[i:i + size].strip()]

@app.post("/ingest")
async def ingest(file: UploadFile = File(...), u=Depends(user)):
    data = await file.read()
    h = hashlib.sha256(data).hexdigest()
    if sb.table("documents").select("id").eq("file_hash", h).execute().data:
        raise HTTPException(409, "Duplicate document (hash already ingested)")
    text = extract_text(file.filename, data)
    path = f"{u.id}/{h}_{file.filename}"
    sb.storage.from_("documents").upload(path, data)
    doc = sb.table("documents").insert({"title": file.filename, "file_hash": h, "storage_path": path, "created_by": u.id}).execute().data[0]
    try:
        info = ask_json("You extract organizational knowledge. Only use facts in the text.",
            'Return {"title":str,"date":"YYYY-MM-DD"|null,"summary":str,"entities":[{"type":"employee|project|decision|event|problem|solution","name":str,"description":str,"metadata":{}}],'
            '"relationships":[{"source":name,"target":name,"type":"WORKED_ON|CREATED|HAS_DECISION|DESCRIBES|SOLVED_BY|RELATED_TO","explanation":str}]}\n\nDOCUMENT:\n' + text[:30000])
        sb.table("documents").update({"title": info.get("title") or file.filename, "summary": info["summary"], "doc_date": info.get("date")}).eq("id", doc["id"]).execute()
        parts = chunk(text)
        vecs = embed(parts)
        sb.table("chunks").insert([{"document_id": doc["id"], "idx": i, "content": p, "embedding": v} for i, (p, v) in enumerate(zip(parts, vecs))]).execute()
        doc_ent = sb.table("entities").insert({"type": "document", "name": info.get("title") or file.filename, "document_id": doc["id"]}).execute().data[0]
        ids = {}
        for e in info["entities"]:
            prev = sb.table("entities").select("id,version,description").eq("type", e["type"]).ilike("name", e["name"]).order("version", desc=True).limit(1).execute().data
            row = {**e, "document_id": doc["id"]}
            if prev:  # never overwrite: new version supersedes old
                row.update(version=prev[0]["version"] + 1, supersedes=prev[0]["id"])
            ids[e["name"]] = sb.table("entities").insert(row).execute().data[0]["id"]
            sb.table("relationships").insert({"source_id": doc_ent["id"], "target_id": ids[e["name"]], "type": "DESCRIBES", "explanation": "Extracted from document", "document_id": doc["id"]}).execute()
        for r in info["relationships"]:
            if r["source"] in ids and r["target"] in ids:
                sb.table("relationships").insert({"source_id": ids[r["source"]], "target_id": ids[r["target"]], "type": r["type"], "explanation": r["explanation"], "document_id": doc["id"]}).execute()
        found = detect_conflicts(doc["id"], parts[:6], vecs[:6])
        sb.table("documents").update({"status": "ready"}).eq("id", doc["id"]).execute()
        return {"document_id": doc["id"], "summary": info["summary"], "entities": info["entities"], "conflicts_found": found}
    except Exception as ex:
        sb.table("documents").update({"status": "failed", "error": str(ex)}).eq("id", doc["id"]).execute()
        raise HTTPException(500, f"Extraction failed: {ex}")

def detect_conflicts(doc_id, parts, vecs):
    n = 0
    for p, v in zip(parts, vecs):
        near = [m for m in sb.rpc("match_chunks", {"q": v, "n": 3, "exclude_doc": doc_id}).execute().data if m["similarity"] > 0.6]
        for m in near:
            res = ask_json("You detect factual contradictions (dates, decisions, numbers). Be conservative.",
                f'NEW: {p}\n\nEXISTING: {m["content"]}\n\nReturn {{"conflict":bool,"statement_new":str,"statement_existing":str,"explanation":str}}')
            if res.get("conflict"):
                sb.table("conflicts").insert({"statement_a": res["statement_existing"], "statement_b": res["statement_new"], "doc_a": m["document_id"], "doc_b": doc_id,
                    "explanation": res["explanation"], "outdated_doc": m["document_id"]}).execute(); n += 1
    return n

class Q(BaseModel): question: str

@app.post("/chat")
def chat(q: Q, u=Depends(user)):
    hits = [h for h in sb.rpc("match_chunks", {"q": embed([q.question])[0], "n": 6}).execute().data if h["similarity"] > 0.3]
    if not hits: return {"answer": NO_EVIDENCE, "sources": []}
    ctx = "\n\n".join(f'[{i+1}] "{h["title"]}" ({h["doc_date"]}):\n{h["content"]}' for i, h in enumerate(hits))
    res = ask_json("You are an organizational memory assistant. Use ONLY the numbered sources. Never invent history. Separate documented facts from your own suggestions.",
        f'QUESTION: {q.question}\n\nSOURCES:\n{ctx}\n\nReturn {{"sufficient":bool,"direct_answer":str,"historical_context":str,"related_project":str|null,"previous_solution":str|null,'
        f'"relevance":str,"documented_facts":[str],"ai_suggestions":[str],"source_numbers":[int]}}. If sources do not support an answer set sufficient=false.')
    if not res.get("sufficient"): return {"answer": NO_EVIDENCE, "sources": []}
    src = [{"title": hits[i-1]["title"], "date": hits[i-1]["doc_date"], "excerpt": hits[i-1]["content"][:400], "similarity": round(hits[i-1]["similarity"], 3)}
           for i in res.get("source_numbers", []) if 0 < i <= len(hits)]
    return {**res, "sources": src}

@app.get("/graph")
def graph(u=Depends(user)):
    return {"nodes": sb.table("entities").select("id,type,name,description,document_id,version").execute().data,
            "edges": sb.table("relationships").select("id,source_id,target_id,type,explanation").execute().data}

@app.get("/stats")
def stats(u=Depends(user)):
    c = lambda t, f=None: (sb.table(t).select("id", count="exact").eq(*f) if f else sb.table(t).select("id", count="exact")).execute().count
    return {"documents": c("documents"), "memories": c("chunks"), "nodes": c("entities"), "decisions": c("entities", ("type", "decision")),
            "projects": c("entities", ("type", "project")), "conflicts": c("conflicts")}

@app.get("/conflicts")
def conflicts(u=Depends(user)): return sb.table("conflicts").select("*").order("created_at", desc=True).execute().data

class Resolve(BaseModel): status: str; note: str | None = None

@app.patch("/conflicts/{cid}")
def resolve(cid: str, r: Resolve, u=Depends(user)):  # records are never deleted, only status changes
    if r.status not in ("unresolved", "under_review", "resolved"): raise HTTPException(400, "Bad status")
    return sb.table("conflicts").update({"status": r.status, "resolution_note": r.note}).eq("id", cid).execute().data
