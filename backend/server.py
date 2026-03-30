"""
FastAPI application — serves the REST API and frontend static files.
"""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from backend import utils
from backend.runtime import build_runtime_from_env


@asynccontextmanager
async def lifespan(app: FastAPI):
    utils.load_dotenv()
    build_runtime_from_env()
    yield


app = FastAPI(title="Learner Link", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers
from backend.routes import memory, canvas, chat, pipeline, wallet  # noqa: E402

app.include_router(memory.router)
app.include_router(canvas.router)
app.include_router(chat.router)
app.include_router(pipeline.router)
app.include_router(wallet.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}


# Serve frontend static files — must come last
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"


@app.get("/chat.html", include_in_schema=False)
async def chat_html():
    return FileResponse(FRONTEND_DIR / "chat.html")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/{path:path}", include_in_schema=False)
async def catch_all(path: str):
    file_path = FRONTEND_DIR / path
    if file_path.exists() and file_path.is_file():
        return FileResponse(file_path)
    return FileResponse(FRONTEND_DIR / "index.html")


def main() -> None:
    utils.load_dotenv()
    parser = argparse.ArgumentParser(description="Learner Link server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    uvicorn.run(
        "backend.server:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
