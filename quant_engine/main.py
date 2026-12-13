"""
Quant Engine — FastAPI entry point.
Runs on port 5001 alongside the Node.js app on port 3000.

Since 2026-12-14 this service only does data work: end-of-day gap-fills,
table freshness, and the VIX / FII-DII market-context syncs. The directional
scoring engine, ML models, strategies and backtester were retired; see
wiki/concepts/retired_engine_2026_12.md.
"""
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from quant_engine.config import HOST, PORT
from quant_engine.routers import data_sync

app = FastAPI(
    title="Stock Quant Engine",
    description="Data sync and freshness service for the stock tracker.",
    version="2.0.0",
)

# Allow the Node.js frontend to call us
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routes
app.include_router(data_sync.router)


@app.get("/health")
def health_check():
    return {"status": "ok", "engine": "quant", "port": PORT}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("quant_engine.main:app", host=HOST, port=PORT, reload=True)
