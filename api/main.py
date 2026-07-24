"""Minimal FastAPI app scaffold — routes land in later work packets."""

from fastapi import FastAPI

app = FastAPI(title="case-memory", version="0.1.0")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
