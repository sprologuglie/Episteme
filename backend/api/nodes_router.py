"""
api/nodes_router.py
Detail endpoints for individual graph nodes.

Mount in main.py with:
    from api.nodes_router import router as nodes_router
    app.include_router(nodes_router)
"""

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver

from api.reading_paths_router import get_driver   # reuse the same driver dependency
from node_queries import get_position_detail

router = APIRouter(prefix="/nodes", tags=["nodes"])


@router.get("/position/{position_id}")
def position_detail(
    position_id: str,
    driver: Driver = Depends(get_driver),
):
    """
    Full detail for a single Position node.
    Returns: base info, debate, authors, claims, arguments,
             concept engagements, dialectical relations.

    Example:
        GET /nodes/position/constructive_empiricism
        GET /nodes/position/epistemic_structural_realism
    """
    result = get_position_detail(position_id, driver)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result