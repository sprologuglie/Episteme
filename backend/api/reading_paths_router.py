"""
api/reading_paths_router.py

Four reading-path endpoints for Episteme.

Mount in main.py with:
    from api.reading_paths_router import router as paths_router
    app.include_router(paths_router)

Relation types are accepted as comma-separated query params so you can
extend a path without touching the code:
    GET /paths/controversy/scientific-realism?claim_rels=DISAGREES_WITH,REFRAMES,PRESUPPOSES
"""

import os

from fastapi import APIRouter, Depends, HTTPException, Query
from dotenv import load_dotenv
from neo4j import GraphDatabase, Driver

from reading_paths import (
    get_controversy_path,
    get_genealogy_path,
    get_concept_landscape,
    get_question_map,
)

router = APIRouter(prefix="/paths", tags=["reading-paths"])


# ─────────────────────────────────────────────────────────────────────────────
# Driver dependency
# ─────────────────────────────────────────────────────────────────────────────

load_dotenv()

NEO4J_URI  = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASS = os.environ.get("NEO4J_PASSWORD")

if not NEO4J_PASS:
    raise RuntimeError(
        "NEO4J_PASSWORD non impostata. Copia .env.example in .env e imposta "
        "le credenziali, oppure esporta la variabile d'ambiente prima di "
        "avviare il backend."
    )

NEO4J_AUTH = (NEO4J_USER, NEO4J_PASS)


def get_driver() -> Driver:
    """FastAPI dependency — yields a Neo4j driver instance."""
    driver = GraphDatabase.driver(NEO4J_URI, auth=NEO4J_AUTH)
    try:
        yield driver
    finally:
        driver.close()


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _parse_rels(param: str) -> list[str]:
    """Split 'DISAGREES_WITH,REFRAMES' → ['DISAGREES_WITH', 'REFRAMES']."""
    return [r.strip().upper() for r in param.split(",") if r.strip()]


def _check(result: dict, entry_id: str) -> dict:
    """Raise 404 if the reading-path function returned an error key."""
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# ─────────────────────────────────────────────────────────────────────────────
# PATH 1 — CONTROVERSY
# GET /paths/controversy/{debate_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/controversy/{debate_id}")
def controversy(
    debate_id: str,
    position_rels: str = Query(
        default="CRITIQUES",
        description="Comma-separated Position→Position relation types.",
    ),
    claim_rels: str = Query(
        default="DISAGREES_WITH,REFRAMES",
        description="Comma-separated Claim→Claim relation types.",
    ),
    driver: Driver = Depends(get_driver),
):
    """
    Conflict map for a debate.
    Returns position-level critiques and the claim-level disagreements between them.

    Example:
        GET /paths/controversy/scientific-realism
        GET /paths/controversy/scientific-realism?claim_rels=DISAGREES_WITH,REFRAMES,PRESUPPOSES
    """
    result = get_controversy_path(
        debate_id,
        driver,
        position_rels=_parse_rels(position_rels),
        claim_rels=_parse_rels(claim_rels),
    )
    return _check(result, debate_id)


# ─────────────────────────────────────────────────────────────────────────────
# PATH 2 — GENEALOGY
# GET /paths/genealogy/{position_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/genealogy/{position_id}")
def genealogy(
    position_id: str,
    rels: str = Query(
        default="RADICALIZES",
        description="Comma-separated relation types that define the genealogical chain.",
    ),
    driver: Driver = Depends(get_driver),
):
    """
    Genealogical chain of a position.
    Returns what it was derived from (radicalized_from) and what pushed it further (radicalized_by).

    Example:
        GET /paths/genealogy/epistemic_structural_realism
        GET /paths/genealogy/ontic_structural_realism?rels=RADICALIZES,CRITIQUES
    """
    result = get_genealogy_path(position_id, driver, rels=_parse_rels(rels))
    return _check(result, position_id)


# ─────────────────────────────────────────────────────────────────────────────
# PATH 3 — CONCEPT LANDSCAPE
# GET /paths/concept/{concept_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/concept/{concept_id}")
def concept_landscape(
    concept_id: str,
    position_rels: str = Query(
        default="CONCERNS",
        description="Comma-separated Position→CoreConcept relation types.",
    ),
    concept_rels: str = Query(
        default="RELATED_CONCEPT",
        description="Comma-separated CoreConcept→CoreConcept relation types (cross-debate links).",
    ),
    driver: Driver = Depends(get_driver),
):
    """
    All positions that engage with a core concept, with their framing note,
    full claim set, and the debate each position belongs to (a canonical /
    shared concept like `objectivity` can span more than one debate). Also
    returns concepts explicitly cross-referenced to this one but not merged
    with it (RELATED_CONCEPT) — see data/cross_debate/links.yaml.

    Example:
        GET /paths/concept/inference_to_best_explanation
        GET /paths/concept/objectivity
        GET /paths/concept/falsification
        GET /paths/concept/paradigm_shift
    """
    result = get_concept_landscape(
        concept_id,
        driver,
        position_rels=_parse_rels(position_rels),
        concept_rels=_parse_rels(concept_rels),
    )
    return _check(result, concept_id)


# ─────────────────────────────────────────────────────────────────────────────
# PATH 4 — QUESTION MAP
# GET /paths/question/{question_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/question/{question_id}")
def question_map(
    question_id: str,
    claim_rels: str = Query(
        default="RESPONDS_TO",
        description="Comma-separated Claim→CoreQuestion relation types.",
    ),
    driver: Driver = Depends(get_driver),
):
    """
    All claims that respond to a core question, grouped by position.

    Example:
        GET /paths/question/cq1_epistemic_access
        GET /paths/question/cq2_history_science
    """
    result = get_question_map(question_id, driver, claim_rels=_parse_rels(claim_rels))
    return _check(result, question_id)


# ─────────────────────────────────────────────────────────────────────────────
# Utility — list available debates, positions, concepts, questions
# (useful during development to know valid entry-point ids)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/meta/entry-points")
def entry_points(driver: Driver = Depends(get_driver)):
    """
    Returns all valid entry-point ids for each path type.
    Useful during development; can be removed or protected before public release.
    """
    with driver.session() as session:
        debates   = [r["id"] for r in session.run("MATCH (d:Debate)      RETURN d.id AS id ORDER BY id").data()]
        positions = [r["id"] for r in session.run("MATCH (p:Position)    RETURN p.id AS id ORDER BY id").data()]
        concepts  = [r["id"] for r in session.run("MATCH (c:CoreConcept) RETURN c.id AS id ORDER BY id").data()]
        questions = [r["id"] for r in session.run("MATCH (q:CoreQuestion)RETURN q.id AS id ORDER BY id").data()]

    return {
        "controversy":       {"node_type": "Debate",       "ids": debates},
        "genealogy":         {"node_type": "Position",     "ids": positions},
        "concept_landscape": {"node_type": "CoreConcept",  "ids": concepts},
        "question_map":      {"node_type": "CoreQuestion", "ids": questions},
    }