"""
reading_paths.py
Thematic reading-path queries for Episteme.

Each function:
  - accepts a driver + an entry-point id
  - accepts relation-type lists so new types can be added without changing signatures
  - returns a plain dict (JSON-serialisable, ready for FastAPI or direct testing)

To extend a path, pass additional relation types:
    get_controversy_path("scientific-realism", driver,
                         claim_rels=["DISAGREES_WITH", "REFRAMES", "PRESUPPOSES"])
"""

import json
from neo4j import GraphDatabase


def _rel_filter(types: list[str]) -> str:
    """Build a Cypher relationship-type filter, e.g. 'DISAGREES_WITH|REFRAMES'."""
    return "|".join(types)


# ─────────────────────────────────────────────────────────────────────────────
# PATH 1 — CONTROVERSY
# Entry point : debate_id
# Returns     : position-level critiques + claim-level conflicts
# Core rels   : CRITIQUES (Position→Position)
#               DISAGREES_WITH, REFRAMES (Claim→Claim)
# ─────────────────────────────────────────────────────────────────────────────

def get_controversy_path(
    debate_id: str,
    driver,
    position_rels: list[str] = ["CRITIQUES"],
    claim_rels:    list[str] = ["DISAGREES_WITH", "REFRAMES"],
) -> dict:

    pos_filter   = _rel_filter(position_rels)
    claim_filter = _rel_filter(claim_rels)

    with driver.session() as session:

        debate_row = session.run(
            "MATCH (d:Debate {id: $id}) RETURN d", id=debate_id
        ).single()
        if not debate_row:
            return {"error": f"Debate '{debate_id}' not found."}

        # Position-level conflicts
        pos_rows = session.run(f"""
            MATCH (d:Debate {{id: $id}})<-[:PART_OF]-(p1:Position)
            MATCH (p1)-[r:{pos_filter}]->(p2:Position)
            RETURN p1, type(r) AS rel_type, r.note AS note, p2
            ORDER BY p1.name
        """, id=debate_id).data()

        # Claim-level conflicts between positions already linked by a position-level rel
        claim_rows = session.run(f"""
            MATCH (d:Debate {{id: $id}})<-[:PART_OF]-(p1:Position)
            MATCH (p1)-[:{pos_filter}]->(p2:Position)
            MATCH (p1)-[:HOLDS]->(cl1:Claim)-[r:{claim_filter}]->(cl2:Claim)<-[:HOLDS]-(p2)
            RETURN p1.id AS from_pos, p2.id AS to_pos,
                   cl1.id AS c1_id, cl1.text AS c1_text,
                   type(r) AS rel_type, r.note AS note,
                   cl2.id AS c2_id, cl2.text AS c2_text
        """, id=debate_id).data()

    # Index claim conflicts by (from_pos, to_pos) for fast lookup
    claim_index: dict[tuple, list] = {}
    for row in claim_rows:
        key = (row["from_pos"], row["to_pos"])
        claim_index.setdefault(key, []).append({
            "from_claim": {"id": row["c1_id"], "text": row["c1_text"]},
            "relation":   row["rel_type"],
            "note":       row["note"] or "",
            "to_claim":   {"id": row["c2_id"], "text": row["c2_text"]},
        })

    debate = dict(debate_row["d"])
    conflicts = []
    for row in pos_rows:
        p1  = dict(row["p1"])
        p2  = dict(row["p2"])
        key = (p1["id"], p2["id"])
        conflicts.append({
            "from":            {"id": p1["id"], "name": p1["name"], "summary": p1.get("summary", "")},
            "relation":        row["rel_type"],
            "critique_note":   row["note"] or "",
            "to":              {"id": p2["id"], "name": p2["name"], "summary": p2.get("summary", "")},
            "claim_conflicts": claim_index.get(key, []),
        })

    return {
        "type":      "controversy",
        "debate":    {"id": debate["id"], "name": debate["name"], "matter": debate.get("matter", "")},
        "conflicts": conflicts,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATH 2 — GENEALOGY
# Entry point : position_id
# Returns     : chain of positions this one was derived from (radicalized_from)
#               and positions that pushed it further (radicalized_by)
#
# Direction note: in the YAML, RADICALIZES goes from the MORE radical to the
# EARLIER position (OSR → ESR). So:
#   radicalized_from : follow RADICALIZES outward  (p → ancestor)
#   radicalized_by   : follow RADICALIZES inward   (successor → p)
#
# Core rels   : RADICALIZES (Position→Position)
# ─────────────────────────────────────────────────────────────────────────────

def get_genealogy_path(
    position_id: str,
    driver,
    rels: list[str] = ["RADICALIZES"],
) -> dict:

    rel_filter = _rel_filter(rels)

    with driver.session() as session:

        root_row = session.run(
            "MATCH (p:Position {id: $id}) RETURN p", id=position_id
        ).single()
        if not root_row:
            return {"error": f"Position '{position_id}' not found."}

        # What this position is based on (forward along RADICALIZES)
        from_rows = session.run(f"""
            MATCH path = (p:Position {{id: $id}})-[:{rel_filter}*1..]->(ancestor:Position)
            UNWIND relationships(path) AS r
            RETURN startNode(r) AS from_node, type(r) AS rel_type,
                   r.note AS note, endNode(r) AS to_node
        """, id=position_id).data()

        # What radicalized this position further (backward along RADICALIZES)
        by_rows = session.run(f"""
            MATCH path = (successor:Position)-[:{rel_filter}*1..]->(p:Position {{id: $id}})
            UNWIND relationships(path) AS r
            RETURN startNode(r) AS from_node, type(r) AS rel_type,
                   r.note AS note, endNode(r) AS to_node
        """, id=position_id).data()

    def _format(rows: list) -> list:
        seen = set()
        chain = []
        for row in rows:
            p1  = dict(row["from_node"])
            p2  = dict(row["to_node"])
            key = (p1["id"], row["rel_type"], p2["id"])
            if key not in seen:
                seen.add(key)
                chain.append({
                    "from":     {"id": p1["id"], "name": p1["name"], "summary": p1.get("summary", "")},
                    "relation": row["rel_type"],
                    "note":     row["note"] or "",
                    "to":       {"id": p2["id"], "name": p2["name"], "summary": p2.get("summary", "")},
                })
        return chain

    root = dict(root_row["p"])
    return {
        "type":             "genealogy",
        "root":             {"id": root["id"], "name": root["name"], "summary": root.get("summary", "")},
        "radicalized_from": _format(from_rows),   # what this position grew out of
        "radicalized_by":   _format(by_rows),      # what pushed it further
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATH 3 — CONCEPT LANDSCAPE
# Entry point : concept_id (CoreConcept)
# Returns     : all positions that engage with this concept, their framing note,
#               the full set of claims they hold, and (for canonical/shared
#               concepts especially) which debate each position belongs to —
#               since a shared concept like `objectivity` can now surface
#               positions from more than one debate in the same landscape.
#               Also returns concepts explicitly cross-referenced to this one
#               (RELATED_CONCEPT) for concepts that are thematically connected
#               but were NOT merged — see data/cross_debate/links.yaml.
# Core rels   : CONCERNS (Position→CoreConcept), HOLDS (Position→Claim)
# ─────────────────────────────────────────────────────────────────────────────

def get_concept_landscape(
    concept_id: str,
    driver,
    position_rels: list[str] = ["CONCERNS"],
    concept_rels:  list[str] = ["RELATED_CONCEPT"],
) -> dict:

    rel_filter         = _rel_filter(position_rels)
    concept_rel_filter = _rel_filter(concept_rels)

    with driver.session() as session:

        cc_row = session.run(
            "MATCH (c:CoreConcept {id: $id}) RETURN c", id=concept_id
        ).single()
        if not cc_row:
            return {"error": f"CoreConcept '{concept_id}' not found."}

        rows = session.run(f"""
            MATCH (p:Position)-[r:{rel_filter}]->(c:CoreConcept {{id: $id}})
            OPTIONAL MATCH (p)-[:PART_OF]->(d:Debate)
            OPTIONAL MATCH (p)-[:HOLDS]->(cl:Claim)
            RETURN p, d,
                   r.note AS framing,
                   collect(DISTINCT {{id: cl.id, text: cl.text}}) AS claims
            ORDER BY p.name
        """, id=concept_id).data()

        # Related-but-distinct concepts, either direction (direction has no
        # semantic meaning for RELATED_CONCEPT — see data/cross_debate/links.yaml).
        related_rows = session.run(f"""
            MATCH (c:CoreConcept {{id: $id}})-[r:{concept_rel_filter}]-(other:CoreConcept)
            RETURN DISTINCT other, type(r) AS rel_type, r.note AS note
            ORDER BY other.name
        """, id=concept_id).data()

    cc = dict(cc_row["c"])
    positions = []
    for row in rows:
        p      = dict(row["p"])
        d      = dict(row["d"]) if row["d"] else None
        claims = [c for c in row["claims"] if c.get("id")]  # filter OPTIONAL MATCH nulls
        positions.append({
            "position": {"id": p["id"], "name": p["name"], "summary": p.get("summary", "")},
            "debate":   {"id": d["id"], "name": d["name"]} if d else None,
            "framing":  row["framing"] or "",
            "claims":   claims,
        })

    related_concepts = [
        {
            "concept":  {"id": dict(row["other"])["id"], "name": dict(row["other"])["name"]},
            "relation": row["rel_type"],
            "note":     row["note"] or "",
        }
        for row in related_rows
    ]

    return {
        "type":             "concept_landscape",
        "concept":          {
            "id":         cc["id"],
            "name":       cc["name"],
            "definition": cc.get("definition", ""),
            "canonical":  cc.get("canonical", False),
        },
        "positions":        positions,
        "related_concepts": related_concepts,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATH 4 — QUESTION MAP
# Entry point : question_id (CoreQuestion)
# Returns     : all claims that respond to this question, grouped by position.
# Core rels   : RESPONDS_TO (Claim→CoreQuestion), HOLDS (Position→Claim)
# ─────────────────────────────────────────────────────────────────────────────

def get_question_map(
    question_id: str,
    driver,
    claim_rels: list[str] = ["RESPONDS_TO"],
) -> dict:

    rel_filter = _rel_filter(claim_rels)

    with driver.session() as session:

        cq_row = session.run(
            "MATCH (q:CoreQuestion {id: $id}) RETURN q", id=question_id
        ).single()
        if not cq_row:
            return {"error": f"CoreQuestion '{question_id}' not found."}

        rows = session.run(f"""
            MATCH (cl:Claim)-[:{rel_filter}]->(q:CoreQuestion {{id: $id}})
            MATCH (p:Position)-[:HOLDS]->(cl)
            RETURN p,
                   collect(DISTINCT {{id: cl.id, text: cl.text}}) AS claims
            ORDER BY p.name
        """, id=question_id).data()

    cq = dict(cq_row["q"])
    responses = []
    for row in rows:
        p = dict(row["p"])
        responses.append({
            "position": {"id": p["id"], "name": p["name"], "summary": p.get("summary", "")},
            "claims":   row["claims"],
        })

    return {
        "type":      "question_map",
        "question":  {"id": cq["id"], "text": cq["text"]},
        "responses": responses,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Smoke test — run directly against a live Neo4j instance
# Usage: python reading_paths.py
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":

    URI    = "bolt://localhost:7687"
    AUTH   = ("neo4j", "episteme123")
    driver = GraphDatabase.driver(URI, auth=AUTH)

    tests = [
        ("CONTROVERSY",       get_controversy_path,  "scientific-realism"),
        ("GENEALOGY",         get_genealogy_path,    "epistemic_structural_realism"),
        ("CONCEPT LANDSCAPE", get_concept_landscape, "inference_to_best_explanation"),
        ("QUESTION MAP",      get_question_map,      "cq1_epistemic_access"),
    ]

    for label, fn, entry_id in tests:
        print(f"\n{'═' * 60}")
        print(f"  {label}  |  entry: {entry_id}")
        print(f"{'═' * 60}")
        result = fn(entry_id, driver)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    driver.close()