"""
export_static.py
Esporta l'intero grafo Episteme come un singolo file JSON statico,
per il deploy su GitHub Pages senza backend né database.

Il JSON è indicizzato per path di endpoint API, in modo che il frontend
possa sostituire apiGet() con una semplice lookup senza cambiare
nessun'altra logica.

Uso (da backend/ingestion/):
    python export_static.py                      # → ../../graph.json
    python export_static.py --out path/file.json # → percorso custom
"""

import os
import sys
import json
import argparse
from pathlib import Path
from dotenv import load_dotenv
from neo4j import GraphDatabase

# Aggiunge backend/ al path per importare i moduli esistenti
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reading_paths import (
    get_controversy_path,
    get_genealogy_path,
    get_concept_landscape,
    get_question_map,
)
from node_queries import get_position_detail

load_dotenv()

NEO4J_URI      = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER     = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD")

if not NEO4J_PASSWORD:
    raise RuntimeError("NEO4J_PASSWORD non impostata. Copiala in .env.")

AUTH = (NEO4J_USER, NEO4J_PASSWORD)


# ── Helper condiviso (speculare a papers_router.py) ──────────────────────────

def _paper_row(node) -> dict:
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


# ── Query functions ───────────────────────────────────────────────────────────

def get_entry_points(driver) -> dict:
    with driver.session() as session:
        debates   = [r["id"] for r in session.run("MATCH (d:Debate)       RETURN d.id AS id ORDER BY id").data()]
        positions = [r["id"] for r in session.run("MATCH (p:Position)     RETURN p.id AS id ORDER BY id").data()]
        concepts  = [r["id"] for r in session.run("MATCH (c:CoreConcept)  RETURN c.id AS id ORDER BY id").data()]
        questions = [r["id"] for r in session.run("MATCH (q:CoreQuestion) RETURN q.id AS id ORDER BY id").data()]
    return {
        "controversy":       {"node_type": "Debate",      "ids": debates},
        "genealogy":         {"node_type": "Position",    "ids": positions},
        "concept_landscape": {"node_type": "CoreConcept", "ids": concepts},
        "question_map":      {"node_type": "CoreQuestion","ids": questions},
    }


def get_papers_by_position(position_id: str, driver) -> dict:
    with driver.session() as session:
        founding = [
            _paper_row(r["paper"])
            for r in session.run("""
                MATCH (pos:Position {id: $id})-[:HAS_FOUNDING_PAPER]->(paper:Paper)
                RETURN paper ORDER BY paper.year
            """, id=position_id).data()
        ]
    return {"position_id": position_id, "founding_papers": founding}


def get_papers_by_debate(debate_id: str, driver) -> dict:
    with driver.session() as session:
        position_rows = session.run("""
            MATCH (d:Debate {id: $id})<-[:PART_OF]-(pos:Position)
            MATCH (pos)-[:HAS_FOUNDING_PAPER]->(paper:Paper)
            RETURN DISTINCT paper, pos.id AS pos_id, pos.name AS pos_name
            ORDER BY paper.year, paper.title
        """, id=debate_id).data()

        kc_rows = session.run("""
            MATCH (d:Debate {id: $id})<-[:PART_OF]-(pos:Position)<-[:CHALLENGES]-(kc:KeyChallenge)
            MATCH (kc)-[:HAS_FOUNDING_PAPER]->(paper:Paper)
            RETURN DISTINCT paper, kc.id AS kc_id, kc.name AS kc_name
            ORDER BY paper.year, paper.title
        """, id=debate_id).data()

    papers = []
    seen = set()

    for r in position_rows:
        row = _paper_row(r["paper"])
        key = (row.get("openalex_id") or f"{row['title']}|{row['year']}", "pos", r["pos_id"])
        if key not in seen:
            seen.add(key)
            papers.append({**row, "position_id": r["pos_id"], "position_name": r["pos_name"]})

    for r in kc_rows:
        row = _paper_row(r["paper"])
        key = (row.get("openalex_id") or f"{row['title']}|{row['year']}", "kc", r["kc_id"])
        if key not in seen:
            seen.add(key)
            papers.append({**row, "key_challenge_id": r["kc_id"], "key_challenge_name": r["kc_name"]})

    papers.sort(key=lambda p: (p.get("year") or 9999, p.get("title") or ""))
    return {"debate_id": debate_id, "count": len(papers), "papers": papers}


def get_papers_by_author(author_id: str, driver) -> dict:
    with driver.session() as session:
        rows = session.run("""
            MATCH (a:Author {id: $id})<-[:WRITTEN_BY]-(p:Paper)
            RETURN p ORDER BY coalesce(p.curated, true) DESC, p.year
        """, id=author_id).data()
    founding = []
    extended = []
    for r in rows:
        row = _paper_row(r["p"])
        (founding if row["curated"] else extended).append(row)
    return {
        "author_id": author_id,
        "founding_papers": founding,
        "extended_bibliography": extended,
    }


def get_paper_related(openalex_id: str, driver) -> dict:
    with driver.session() as session:
        related = [
            _paper_row(r["r"])
            for r in session.run("""
                MATCH (p:Paper {openalex_id: $id})-[:RELATED_TO]->(r:Paper)
                RETURN r ORDER BY r.citations DESC
            """, id=openalex_id).data()
        ]
        citing = [
            _paper_row(r["c"])
            for r in session.run("""
                MATCH (p:Paper {openalex_id: $id})<-[:CITES]-(c:Paper)
                RETURN c ORDER BY c.citations DESC
            """, id=openalex_id).data()
        ]
    return {"paper_id": openalex_id, "related": related, "citing": citing}


def get_all_author_ids(driver) -> list:
    with driver.session() as session:
        return [r["id"] for r in session.run("MATCH (a:Author) RETURN a.id AS id ORDER BY id").data()]


def get_all_paper_openalex_ids(driver) -> list:
    with driver.session() as session:
        return [
            r["id"] for r in session.run(
                "MATCH (p:Paper) WHERE p.openalex_id IS NOT NULL RETURN p.openalex_id AS id"
            ).data()
        ]


# ── Export principale ─────────────────────────────────────────────────────────

def export_static(out_path: Path) -> None:
    driver = GraphDatabase.driver(NEO4J_URI, auth=AUTH)
    static: dict = {}

    print("── Entry points ──────────────────────────────────────")
    entry_points = get_entry_points(driver)
    static["/paths/meta/entry-points"] = entry_points

    debate_ids   = entry_points["controversy"]["ids"]
    position_ids = entry_points["genealogy"]["ids"]
    concept_ids  = entry_points["concept_landscape"]["ids"]
    question_ids = entry_points["question_map"]["ids"]

    print(f"   {len(debate_ids)} debates · {len(position_ids)} positions · "
          f"{len(concept_ids)} concepts · {len(question_ids)} questions")

    print("\n── Debates ───────────────────────────────────────────")
    for did in debate_ids:
        print(f"   {did}...")
        static[f"/paths/controversy/{did}"] = get_controversy_path(did, driver)
        static[f"/papers/by-debate/{did}"]  = get_papers_by_debate(did, driver)

    print("\n── Positions ─────────────────────────────────────────")
    for pid in position_ids:
        print(f"   {pid}...")
        static[f"/nodes/position/{pid}"]     = get_position_detail(pid, driver)
        static[f"/papers/by-position/{pid}"] = get_papers_by_position(pid, driver)
        static[f"/paths/genealogy/{pid}"]    = get_genealogy_path(pid, driver)

    print("\n── Concepts ──────────────────────────────────────────")
    for cid in concept_ids:
        print(f"   {cid}...")
        static[f"/paths/concept/{cid}"] = get_concept_landscape(cid, driver)

    print("\n── Questions ─────────────────────────────────────────")
    for qid in question_ids:
        print(f"   {qid}...")
        static[f"/paths/question/{qid}"] = get_question_map(qid, driver)

    print("\n── Authors ───────────────────────────────────────────")
    author_ids = get_all_author_ids(driver)
    for aid in author_ids:
        print(f"   {aid}...")
        static[f"/papers/by-author/{aid}"] = get_papers_by_author(aid, driver)

    print("\n── Paper related/citing ──────────────────────────────")
    openalex_ids = get_all_paper_openalex_ids(driver)
    for oid in openalex_ids:
        short = oid.rstrip("/").split("/")[-1]
        static[f"/papers/{short}/related"] = get_paper_related(oid, driver)
    print(f"   {len(openalex_ids)} papers")

    driver.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(static, f, ensure_ascii=False, separators=(",", ":"))

    size_kb = out_path.stat().st_size / 1024
    total   = len(static)
    print(f"\n✓  {out_path}")
    print(f"   {total} endpoint · {size_kb:.0f} KB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export Episteme graph as static JSON")
    parser.add_argument("--out", default=None, help="Output path (default: repo root/graph.json)")
    args = parser.parse_args()

    default_out = Path(__file__).resolve().parent.parent.parent / "graph.json"
    out_path    = Path(args.out) if args.out else default_out

    export_static(out_path)