"""
api/papers_router.py
Paper-related endpoints for Episteme.

Mount in main.py with:
    from api.papers_router import router as papers_router
    app.include_router(papers_router)
"""

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver

from api.reading_paths_router import get_driver

router = APIRouter(prefix="/papers", tags=["papers"])


# ── Helpers ────────────────────────────────────────────────────────────────

def _node(record, key: str) -> dict:
    val = record.get(key)
    return dict(val) if val else {}


def _openalex_id_variants(value: str) -> list:
    """Genera entrambe le forme possibili dell'id (URL completo e forma
    breve), così il match funziona indipendentemente da quale delle due
    sia stata salvata nel nodo Paper o passata dal client."""
    value = (value or "").strip()
    if value.startswith("http"):
        short = value.rstrip("/").split("/")[-1]
        return [value, short]
    full = f"https://openalex.org/{value}"
    return [value, full]


def _paper_row(node) -> dict:
    """Rappresentazione compatta di un Paper, usata in tutte le liste.
    Allineata ai campi ora effettivamente scritti dal loader OpenAlex."""
    p = dict(node)
    return {
        "openalex_id":    p.get("openalex_id", ""),
        "title":          p.get("title", ""),
        "year":           p.get("year"),
        "doi":            p.get("doi", ""),
        "citation_count": p.get("citations", 0),
        "authors":        p.get("authors", ""),
        "abstract":       p.get("abstract", ""),
        "url":            p.get("url", ""),
        "primary_topic":  p.get("primary_topic", ""),
        "curated":        p.get("curated", True),
    }


# ── Endpoints ──────────────────────────────────────────────────────────────

@router.get("/{openalex_id}")
def paper_detail(openalex_id: str, driver: Driver = Depends(get_driver)):
    """
    Full detail for a single Paper node.

    Example:
        GET /papers/W2741809807
    """
    with driver.session() as session:

        base = session.run(
            "MATCH (p:Paper) WHERE p.openalex_id IN $ids RETURN p",
            ids=_openalex_id_variants(openalex_id)
        ).single()

        if not base:
            raise HTTPException(status_code=404, detail=f"Paper '{openalex_id}' not found.")

        paper = dict(base["p"])
        canonical_id = paper["openalex_id"]

        # Positions that define themselves via this paper
        positions = [
            {"id": dict(r["p"])["id"], "name": dict(r["p"])["name"]}
            for r in session.run("""
                MATCH (p:Position)-[:HAS_FOUNDING_PAPER]->(paper:Paper {openalex_id: $id})
                RETURN p ORDER BY p.name
            """, id=canonical_id).data()
        ]

        # Key challenges that define themselves via this paper
        key_challenges = [
            {"id": dict(r["k"])["id"], "name": dict(r["k"])["name"]}
            for r in session.run("""
                MATCH (k:KeyChallenge)-[:HAS_FOUNDING_PAPER]->(paper:Paper {openalex_id: $id})
                RETURN k ORDER BY k.name
            """, id=canonical_id).data()
        ]

    return {
        "paper": {
            "openalex_id":    paper["openalex_id"],
            "title":          paper.get("title", ""),
            "abstract":       paper.get("abstract", ""),
            "year":           paper.get("year"),
            "doi":            paper.get("doi", ""),
            "url":            paper.get("url", ""),
            "citation_count": paper.get("citations", 0),
            "authors":        paper.get("authors", ""),
            "primary_topic":  paper.get("primary_topic", ""),
        },
        "positions":      positions,
        "key_challenges": key_challenges,
    }


@router.get("/by-position/{position_id}")
def papers_for_position(position_id: str, driver: Driver = Depends(get_driver)):
    """
    All papers linked to a position (HAS_FOUNDING_PAPER)

    Example:
        GET /papers/by-position/constructive_empiricism
    """
    with driver.session() as session:

        # Check position exists
        pos = session.run(
            "MATCH (p:Position {id: $id}) RETURN p", id=position_id
        ).single()
        if not pos:
            raise HTTPException(status_code=404, detail=f"Position '{position_id}' not found.")

        # Founding papers
        founding = [
            _paper_row(r["paper"])
            for r in session.run("""
                MATCH (p:Position {id: $id})-[:HAS_FOUNDING_PAPER]->(paper:Paper)
                RETURN paper ORDER BY paper.year
            """, id=position_id).data()
        ]

    return {
        "position_id":     position_id,
        "founding_papers": founding
    }


@router.get("/by-key-challenge/{key_challenge_id}")
def papers_for_key_challenge(key_challenge_id: str, driver: Driver = Depends(get_driver)):
    """
    All papers linked to a key challenge (HAS_FOUNDING_PAPER).
    Mirrors /papers/by-position for the KeyChallenge node type.

    Example:
        GET /papers/by-key-challenge/pessimistic_meta_induction
    """
    with driver.session() as session:

        kc = session.run(
            "MATCH (k:KeyChallenge {id: $id}) RETURN k", id=key_challenge_id
        ).single()
        if not kc:
            raise HTTPException(status_code=404, detail=f"Key challenge '{key_challenge_id}' not found.")

        founding = [
            _paper_row(r["paper"])
            for r in session.run("""
                MATCH (k:KeyChallenge {id: $id})-[:HAS_FOUNDING_PAPER]->(paper:Paper)
                RETURN paper ORDER BY paper.year
            """, id=key_challenge_id).data()
        ]

    return {
        "key_challenge_id": key_challenge_id,
        "founding_papers":  founding
    }


@router.get("/by-key-challenge/{key_challenge_id}")
def papers_for_key_challenge(key_challenge_id: str, driver: Driver = Depends(get_driver)):
    """
    All papers linked to a key challenge (HAS_FOUNDING_PAPER).
    Mirrors /papers/by-position for the KeyChallenge node type.

    Example:
        GET /papers/by-key-challenge/pessimistic_meta_induction
    """
    with driver.session() as session:

        kc = session.run(
            "MATCH (k:KeyChallenge {id: $id}) RETURN k", id=key_challenge_id
        ).single()
        if not kc:
            raise HTTPException(status_code=404, detail=f"Key challenge '{key_challenge_id}' not found.")

        founding = [
            _paper_row(r["paper"])
            for r in session.run("""
                MATCH (k:KeyChallenge {id: $id})-[:HAS_FOUNDING_PAPER]->(paper:Paper)
                RETURN paper ORDER BY paper.year
            """, id=key_challenge_id).data()
        ]

    return {
        "key_challenge_id": key_challenge_id,
        "founding_papers":  founding
    }


@router.get("/by-author/{author_id}")
def papers_for_author(author_id: str, driver: Driver = Depends(get_driver)):
    """
    All papers linked to an Author: the curated founding papers they wrote
    (curated=true) plus their extended bibliography sourced from OpenAlex
    (curated=false) — kept as two distinct lists, never merged.

    Example:
        GET /papers/by-author/stathis_psillos
    """
    with driver.session() as session:

        author = session.run(
            "MATCH (a:Author {id: $id}) RETURN a", id=author_id
        ).single()
        if not author:
            raise HTTPException(status_code=404, detail=f"Author '{author_id}' not found.")

        rows = session.run("""
            MATCH (a:Author {id: $id})<-[:WRITTEN_BY]-(p:Paper)
            RETURN p ORDER BY coalesce(p.curated, true) DESC, p.year
        """, id=author_id).data()

    founding_papers = []
    extended_bibliography = []
    for r in rows:
        row = _paper_row(r["p"])
        if row["curated"]:
            founding_papers.append(row)
        else:
            extended_bibliography.append(row)

    return {
        "author_id":             author_id,
        "founding_papers":       founding_papers,
        "extended_bibliography": extended_bibliography,
    }


@router.get("/{openalex_id}/related")
def paper_related(openalex_id: str, driver: Driver = Depends(get_driver)):
    """
    Related works and citing works for a curated Paper, sourced from
    OpenAlex (RELATED_TO / CITES relations) — distinct from the curated
    dialectical relations of the debate graph. Returned papers always
    carry curated=false.

    Example:
        GET /papers/W2741809807/related
    """
    with driver.session() as session:

        base = session.run(
            "MATCH (p:Paper) WHERE p.openalex_id IN $ids RETURN p",
            ids=_openalex_id_variants(openalex_id)
        ).single()
        if not base:
            raise HTTPException(status_code=404, detail=f"Paper '{openalex_id}' not found.")

        canonical_id = dict(base["p"])["openalex_id"]

        related = [
            _paper_row(r["r"])
            for r in session.run("""
                MATCH (p:Paper {openalex_id: $id})-[:RELATED_TO]->(r:Paper)
                RETURN r ORDER BY r.citations DESC
            """, id=canonical_id).data()
        ]

        citing = [
            _paper_row(r["c"])
            for r in session.run("""
                MATCH (p:Paper {openalex_id: $id})<-[:CITES]-(c:Paper)
                RETURN c ORDER BY c.citations DESC
            """, id=canonical_id).data()
        ]

    return {
        "paper_id": canonical_id,
        "related":  related,
        "citing":   citing,
    }


@router.get("/by-debate/{debate_id}")
def papers_for_debate(debate_id: str, driver: Driver = Depends(get_driver)):
    """
    All papers linked to any position or key challenge within a debate.
    Useful for building a reading list for the debate.

    Note: key challenges have no direct PART_OF relation to Debate, so they
    are reached via the Position they CHALLENGE.

    Example:
        GET /papers/by-debate/scientific-realism
    """
    with driver.session() as session:

        debate = session.run(
            "MATCH (d:Debate {id: $id}) RETURN d", id=debate_id
        ).single()
        if not debate:
            raise HTTPException(status_code=404, detail=f"Debate '{debate_id}' not found.")

        position_rows = session.run("""
            MATCH (d:Debate {id: $id})<-[:PART_OF]-(pos:Position)
            MATCH (pos)-[:HAS_FOUNDING_PAPER]->(paper:Paper)
            RETURN DISTINCT paper, pos.id AS pos_id, pos.name AS pos_name
            ORDER BY paper.year, paper.title
        """, id=debate_id).data()

        key_challenge_rows = session.run("""
            MATCH (d:Debate {id: $id})<-[:PART_OF]-(pos:Position)<-[:CHALLENGES]-(kc:KeyChallenge)
            MATCH (kc)-[:HAS_FOUNDING_PAPER]->(paper:Paper)
            RETURN DISTINCT paper, kc.id AS kc_id, kc.name AS kc_name
            ORDER BY paper.year, paper.title
        """, id=debate_id).data()

    papers = []
    seen = set()

    for r in position_rows:
        row = _paper_row(r["paper"])
        dedup_key = (row["openalex_id"] or f"{row['title']}|{row['year']}", "position", r["pos_id"])
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        papers.append({**row, "position_id": r["pos_id"], "position_name": r["pos_name"]})

    for r in key_challenge_rows:
        row = _paper_row(r["paper"])
        dedup_key = (row["openalex_id"] or f"{row['title']}|{row['year']}", "key_challenge", r["kc_id"])
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        papers.append({**row, "key_challenge_id": r["kc_id"], "key_challenge_name": r["kc_name"]})

    papers.sort(key=lambda p: (p.get("year") if p.get("year") is not None else 9999, p.get("title") or ""))

    return {
        "debate_id": debate_id,
        "count":     len(papers),
        "papers":    papers,
    }