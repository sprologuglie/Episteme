"""
api/graph_router.py
Graph data endpoints for Sigma.js visualization.

Three endpoints:
  GET /graph/debate/{debate_id}      — positions + key challenges for one debate
  GET /graph/full                    — all positions across all debates (cross-debate view)
  GET /graph/neighborhood/{pos_id}   — a position and its immediate neighbours

Mount in main.py with:
    from api.graph_router import router as graph_router
    app.include_router(graph_router)

Node types returned:   Position | KeyChallenge
Edge types returned:   CRITIQUES | RADICALIZES | CHALLENGES | ADDRESSES

Each node carries enough metadata for Sigma.js to colour and label it,
and for the frontend to open the existing position-detail panel on click.
"""

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver

from api.reading_paths_router import get_driver   # reuse shared driver dependency

router = APIRouter(prefix="/graph", tags=["graph"])


# ── Constants ──────────────────────────────────────────────────────────────────

# Relation types that define the argumentative skeleton between positions.
# Claim-level relations (DISAGREES_WITH, REFRAMES …) are intentionally excluded:
# they are too numerous for a position-level graph and belong to the detail panel.
POSITION_EDGE_TYPES = ["CRITIQUES", "RADICALIZES"]
CHALLENGE_EDGE_TYPES = ["CHALLENGES", "ADDRESSES"]


# ── Helpers ────────────────────────────────────────────────────────────────────

def _position_node(p: dict, debate_id: str) -> dict:
    return {
        "id":                     p["id"],
        "label":                  p.get("name", p["id"]),
        "node_type":              "Position",
        "debate_id":              debate_id,
        "summary":                p.get("summary", ""),
        "debate_matter_response": p.get("debate_matter_response"),  # true | false | null
    }


def _challenge_node(k: dict, debate_id: str) -> dict:
    return {
        "id":        k["id"],
        "label":     k.get("name", k["id"]),
        "node_type": "KeyChallenge",
        "debate_id": debate_id,
        "summary":   k.get("description", ""),
    }


def _edge(source: str, target: str, rel: str, note: str = "") -> dict:
    return {
        "id":            f"{source}__{rel}__{target}",
        "source":        source,
        "target":        target,
        "relation_type": rel,
        "note":          note or "",
    }


def _dedupe_edges(raw: list[dict]) -> list[dict]:
    seen = set()
    out  = []
    for e in raw:
        key = (e["source"], e["target"], e["relation_type"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


# ── Endpoint 1: single-debate graph ───────────────────────────────────────────

@router.get("/debate/{debate_id}")
def debate_graph(debate_id: str, driver: Driver = Depends(get_driver)):
    """
    Positions and KeyChallenges for one debate, with their typed relations.

    Suitable as the primary data source for a Sigma.js canvas scoped to
    a single debate.

    Example:
        GET /graph/debate/scientific-realism
        GET /graph/debate/scientific-revolutions
    """
    with driver.session() as session:

        # Guard: debate must exist
        if not session.run(
            "MATCH (d:Debate {id: $id}) RETURN d", id=debate_id
        ).single():
            raise HTTPException(status_code=404, detail=f"Debate '{debate_id}' not found.")

        # Positions belonging to this debate
        pos_rows = session.run(
            """
            MATCH (p:Position)-[:PART_OF]->(d:Debate {id: $id})
            RETURN p ORDER BY p.name
            """,
            id=debate_id,
        ).data()

        # Key challenges connected to any position in this debate
        kc_rows = session.run(
            """
            MATCH (p:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (k:KeyChallenge)-[:CHALLENGES]->(p)
            RETURN DISTINCT k
            UNION
            MATCH (p:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (p)-[:ADDRESSES]->(k:KeyChallenge)
            RETURN DISTINCT k
            """,
            id=debate_id,
        ).data()

        # Position → Position edges (CRITIQUES, RADICALIZES)
        pos_edge_rows = session.run(
            """
            MATCH (p1:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (p2:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (p1)-[r:CRITIQUES|RADICALIZES]->(p2)
            RETURN p1.id AS source, p2.id AS target, type(r) AS rel, r.note AS note
            """,
            id=debate_id,
        ).data()

        # KeyChallenge ↔ Position edges (CHALLENGES, ADDRESSES)
        kc_edge_rows = session.run(
            """
            MATCH (p:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (k:KeyChallenge)-[r:CHALLENGES]->(p)
            RETURN k.id AS source, p.id AS target, type(r) AS rel, r.note AS note
            UNION ALL
            MATCH (p:Position)-[:PART_OF]->(d:Debate {id: $id})
            MATCH (p)-[r:ADDRESSES]->(k:KeyChallenge)
            RETURN p.id AS source, k.id AS target, type(r) AS rel, r.note AS note
            """,
            id=debate_id,
        ).data()

    nodes = (
        [_position_node(dict(r["p"]), debate_id) for r in pos_rows]
        + [_challenge_node(dict(r["k"]), debate_id) for r in kc_rows]
    )

    raw_edges = [
        _edge(r["source"], r["target"], r["rel"], r.get("note"))
        for r in pos_edge_rows + kc_edge_rows
    ]

    return {
        "debate_id":   debate_id,
        "node_count":  len(nodes),
        "edge_count":  len(raw_edges),
        "nodes":       nodes,
        "edges":       _dedupe_edges(raw_edges),
    }


# ── Endpoint 2: full cross-debate graph ───────────────────────────────────────

@router.get("/full")
def full_graph(driver: Driver = Depends(get_driver)):
    """
    All positions from all debates, with cross-debate and intra-debate
    typed relations.

    Suitable as the data source for a birds-eye Sigma.js canvas showing
    how debates connect through shared authors, critiques, and radicalizations.

    Example:
        GET /graph/full
    """
    with driver.session() as session:

        pos_rows = session.run(
            """
            MATCH (p:Position)-[:PART_OF]->(d:Debate)
            RETURN p, d.id AS debate_id ORDER BY d.id, p.name
            """
        ).data()

        kc_rows = session.run(
            """
            MATCH (k:KeyChallenge)-[:CHALLENGES]->(p:Position)
            RETURN DISTINCT k, p.id AS connected_pos
            UNION
            MATCH (p:Position)-[:ADDRESSES]->(k:KeyChallenge)
            RETURN DISTINCT k, p.id AS connected_pos
            """
        ).data()

        pos_edge_rows = session.run(
            """
            MATCH (p1:Position)-[r:CRITIQUES|RADICALIZES]->(p2:Position)
            RETURN p1.id AS source, p2.id AS target, type(r) AS rel, r.note AS note
            """
        ).data()

        kc_edge_rows = session.run(
            """
            MATCH (k:KeyChallenge)-[r:CHALLENGES]->(p:Position)
            RETURN k.id AS source, p.id AS target, type(r) AS rel, r.note AS note
            UNION ALL
            MATCH (p:Position)-[r:ADDRESSES]->(k:KeyChallenge)
            RETURN p.id AS source, k.id AS target, type(r) AS rel, r.note AS note
            """
        ).data()

    # Build debate_id lookup for key challenges from their connected positions
    pos_to_debate = {
        dict(r["p"])["id"]: r["debate_id"]
        for r in pos_rows
    }

    nodes = [
        _position_node(dict(r["p"]), r["debate_id"])
        for r in pos_rows
    ]

    seen_kc = set()
    for r in kc_rows:
        k = dict(r["k"])
        if k["id"] not in seen_kc:
            seen_kc.add(k["id"])
            debate_id = pos_to_debate.get(r["connected_pos"], "")
            nodes.append(_challenge_node(k, debate_id))

    raw_edges = [
        _edge(r["source"], r["target"], r["rel"], r.get("note"))
        for r in pos_edge_rows + kc_edge_rows
    ]

    return {
        "node_count": len(nodes),
        "edge_count": len(raw_edges),
        "nodes":      nodes,
        "edges":      _dedupe_edges(raw_edges),
    }


# ── Endpoint 3: position neighbourhood ────────────────────────────────────────

@router.get("/neighborhood/{position_id}")
def position_neighborhood(position_id: str, driver: Driver = Depends(get_driver)):
    """
    A position node plus every position and key challenge it is directly
    connected to (one hop in either direction).

    Useful for the frontend interaction: click a node in the graph →
    highlight its neighbourhood without loading the full graph again.

    Example:
        GET /graph/neighborhood/constructive_empiricism
        GET /graph/neighborhood/epistemic_structural_realism
    """
    with driver.session() as session:

        root_row = session.run(
            """
            MATCH (p:Position {id: $id})-[:PART_OF]->(d:Debate)
            RETURN p, d.id AS debate_id
            """,
            id=position_id,
        ).single()

        if not root_row:
            raise HTTPException(
                status_code=404,
                detail=f"Position '{position_id}' not found.",
            )

        root_p    = dict(root_row["p"])
        debate_id = root_row["debate_id"]

        # Neighbours: positions connected in either direction
        neighbour_rows = session.run(
            """
            MATCH (root:Position {id: $id})
            MATCH (root)-[r:CRITIQUES|RADICALIZES]-(other:Position)
            MATCH (other)-[:PART_OF]->(d:Debate)
            RETURN DISTINCT other, d.id AS debate_id,
                   id(root) AS from_id, id(other) AS to_id,
                   type(r) AS rel, r.note AS note,
                   startNode(r) = root AS outgoing
            """,
            id=position_id,
        ).data()

        # Key challenges connected to the root position
        kc_rows = session.run(
            """
            MATCH (root:Position {id: $id})
            MATCH (k:KeyChallenge)-[r:CHALLENGES]->(root)
            RETURN k, type(r) AS rel, r.note AS note, true AS is_challenge
            UNION
            MATCH (root:Position {id: $id})
            MATCH (root)-[r:ADDRESSES]->(k:KeyChallenge)
            RETURN k, type(r) AS rel, r.note AS note, false AS is_challenge
            """,
            id=position_id,
        ).data()

    # Build node + edge lists
    nodes = [_position_node(root_p, debate_id)]
    edges = []

    for r in neighbour_rows:
        other = dict(r["other"])
        nodes.append(_position_node(other, r["debate_id"]))
        if r["outgoing"]:
            edges.append(_edge(position_id, other["id"], r["rel"], r.get("note")))
        else:
            edges.append(_edge(other["id"], position_id, r["rel"], r.get("note")))

    for r in kc_rows:
        k = dict(r["k"])
        nodes.append(_challenge_node(k, debate_id))
        if r["is_challenge"]:
            edges.append(_edge(k["id"], position_id, r["rel"], r.get("note")))
        else:
            edges.append(_edge(position_id, k["id"], r["rel"], r.get("note")))

    return {
        "root":       position_id,
        "debate_id":  debate_id,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes":      nodes,
        "edges":      _dedupe_edges(edges),
    }