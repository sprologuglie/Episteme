"""
node_queries.py
Detail queries for individual graph nodes.

Pattern mirrors reading_paths.py: each function takes a driver + an id,
runs the necessary Cypher queries, and returns a plain dict.
"""

from neo4j import Driver


def _row(record, key: str) -> dict:
    val = record.get(key)
    return dict(val) if val else {}


# ─────────────────────────────────────────────────────────────────────────────
# Position detail
# Returns everything attached to a Position node:
#   base info, debate, authors, claims, arguments,
#   concept engagements (CONCERNS), dialectical relations (CRITIQUES)
# ─────────────────────────────────────────────────────────────────────────────

def get_position_detail(position_id: str, driver: Driver) -> dict:

    with driver.session() as session:

        # ── Base + Debate ────────────────────────────────────────────────────
        base = session.run("""
            MATCH (p:Position {id: $id})
            OPTIONAL MATCH (p)-[:PART_OF]->(d:Debate)
            RETURN p, d
        """, id=position_id).single()

        if not base:
            return {"error": f"Position '{position_id}' not found."}

        pos   = dict(base["p"])
        debate = dict(base["d"]) if base["d"] else None

        # ── Authors ──────────────────────────────────────────────────────────
        authors = [
            {
                "id":          dict(r["a"])["id"],
                "name":        dict(r["a"])["name"],
                "affiliation": dict(r["a"]).get("affiliation", ""),
                "birth":       dict(r["a"]).get("birth"),
                "death":       dict(r["a"]).get("death"),
                "wikipedia_title": dict(r["a"]).get("wikipedia_title", ""),
            }
            for r in session.run("""
                MATCH (p:Position {id: $id})-[:AUTHORED_BY]->(a:Author)
                RETURN a ORDER BY a.birth
            """, id=position_id).data()
        ]

        # ── Claims ───────────────────────────────────────────────────────────
        claims = [
            {"id": dict(r["c"])["id"], "text": dict(r["c"])["text"]}
            for r in session.run("""
                MATCH (p:Position {id: $id})-[:HOLDS]->(c:Claim)
                RETURN c
            """, id=position_id).data()
        ]

        # ── Arguments ────────────────────────────────────────────────────────
        arguments = [
            {
                "id":          dict(r["a"])["id"],
                "name":        dict(r["a"])["name"],
                "description": dict(r["a"]).get("description", ""),
            }
            for r in session.run("""
                MATCH (p:Position {id: $id})-[:ADVANCES]->(a:Argument)
                RETURN a
            """, id=position_id).data()
        ]

        # ── Concept engagements (CONCERNS) ───────────────────────────────────
        concepts = [
            {
                "id":         dict(r["c"])["id"],
                "name":       dict(r["c"])["name"],
                "definition": dict(r["c"]).get("definition", ""),
                "note":       r["note"] or "",
            }
            for r in session.run("""
                MATCH (p:Position {id: $id})-[r:CONCERNS]->(c:CoreConcept)
                RETURN c, r.note AS note ORDER BY c.name
            """, id=position_id).data()
        ]

        # ── Dialectical: what this position critiques ─────────────────────────
        critiques = [
            {
                "position": {"id": dict(r["p2"])["id"], "name": dict(r["p2"])["name"]},
                "note":     r["note"] or "",
            }
            for r in session.run("""
                MATCH (p:Position {id: $id})-[r:CRITIQUES]->(p2:Position)
                RETURN p2, r.note AS note ORDER BY p2.name
            """, id=position_id).data()
        ]

        # ── Dialectical: what critiques this position ─────────────────────────
        critiqued_by = [
            {
                "position": {"id": dict(r["p2"])["id"], "name": dict(r["p2"])["name"]},
                "note":     r["note"] or "",
            }
            for r in session.run("""
                MATCH (p2:Position)-[r:CRITIQUES]->(p:Position {id: $id})
                RETURN p2, r.note AS note ORDER BY p2.name
            """, id=position_id).data()
        ]

    return {
        "position": {
            "id":                     pos["id"],
            "name":                   pos["name"],
            "summary":                pos.get("summary", ""),
            "wikipedia_title":        pos.get("wikipedia_title", ""),
            "debate_matter_response": pos.get("debate_matter_response"),
            "debate_matter_note":     pos.get("debate_matter_note", ""),
        },
        "debate":       {"id": debate["id"], "name": debate["name"]} if debate else None,
        "authors":      authors,
        "claims":       claims,
        "arguments":    arguments,
        "concepts":     concepts,
        "critiques":    critiques,
        "critiqued_by": critiqued_by,
    }