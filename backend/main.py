# main.py
from fastapi import FastAPI
from api.reading_paths_router import router as paths_router
from api.nodes_router import router as nodes_router
from api.papers_router import router as papers_router
from api.graph_router import router as graph_router
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Episteme API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(nodes_router)
app.include_router(paths_router)
app.include_router(papers_router)
app.include_router(graph_router)