from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from graph import run_agent
import os

app = FastAPI()

API_KEY = os.getenv("API_KEY", "changeme")

class ChatRequest(BaseModel):
    message: str
    history: list = []

class ChatResponse(BaseModel):
    response: str

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, x_api_key: str = Header(None)):
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")
    response = await run_agent(req.message, req.history)
    return ChatResponse(response=response)
