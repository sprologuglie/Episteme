import os
import yaml
from dotenv import load_dotenv
from neo4j import GraphDatabase
from pathlib import Path


load_dotenv()

NEO4J_URI      = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER     = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD")

if not NEO4J_PASSWORD:
    raise RuntimeError(
        "NEO4J_PASSWORD not set. Copy password to .env before running the script"
    )

AUTH = (NEO4J_USER, NEO4J_PASSWORD)
# ─────────────────────────────────────────────────────────────────────────────
# Fallback labels when a relation entry has no explicit from_type / to_type.
# Used only for long-form YAML blocks (e.g. CONCERNS, CRITIQUES).
# ─────────────────────────────────────────────────────────────────────────────
RELATIONS_TYPES: dict[str, tuple[str, str]] = {
    "HOLDS":           ("Position",      "Claim"),
    "ADVANCES":        ("Position",      "Argument"),
    "SUPPORTS":        ("Argument",      "Claim"),
    "RESPONDS_TO":     ("Claim",         "CoreQuestion"),
    "CONCERNS":        ("Position",      "CoreConcept"),
    "DISAGREES_WITH":  ("Claim",         "Claim"),
    "REFRAMES":        ("Claim",         "Claim"),
    "RADICALIZES":     ("Position",      "Position"),
    "PRESUPPOSES":     ("Claim",         "Claim"),
    "AGREES_WITH":     ("Claim",         "Claim"),
    "CRITIQUES":       ("Position",      "Position"),
    "CHALLENGES":      ("KeyChallenge",  "Position"),
    "ADDRESSES":       ("Position",      "KeyChallenge"),
    # NEW: cross-debate concept cross-references (see data/cross_debate/links.yaml).
    # Direction is curatorial/narrative only — not semantically meaningful.
    "RELATED_CONCEPT": ("CoreConcept",   "CoreConcept"),
}

# ─────────────────────────────────────────────────────────────────────────────
# File layout for the full pipeline.
# Shared concepts MUST load before any debate file (debates reference these
# ids without redefining them). Cross-debate links MUST load after every
# debate file (they reference nodes from more than one debate).
# ─────────────────────────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
_DATA_DIR   = _SCRIPT_DIR.parent.parent / "data"

SHARED_CONCEPTS_FILE    = str(_DATA_DIR / "cross_debate" / "concepts.yaml")
CROSS_DEBATE_LINKS_FILE = str(_DATA_DIR / "shared" / "links.yaml")
DEBATE_FILES = [
    str(_DATA_DIR / "debates" / "scientific-realism.yaml"),
    str(_DATA_DIR / "debates" / "revolutions.yaml"),
    str(_DATA_DIR / "debates" / "feminist-philosophy-of-science.yaml"),
]


# ─────────────────────────────────────────────────────────────────────────────

def load_yaml(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ─────────────────────────────────────────────────────────────────────────────
# Reusable building blocks
# ─────────────────────────────────────────────────────────────────────────────

def ingest_core_concepts(concepts: list[dict], session) -> None:
    """
    Ingests CoreConcept nodes. Shared concepts (data/shared/concepts.yaml) and
    debate-local concepts both go through this same path — a shared concept is
    just a CoreConcept with canonical=true, MERGEd once and then only
    *referenced* (never redefined) by the debate files that use it.
    """
    for cc in concepts:
        session.run(
            """
            MERGE (c:CoreConcept {id: $id})
            SET c.name       = $name,
                c.definition = $definition,
                c.canonical  = $canonical
            """,
            id         = cc["id"],
            name       = cc["name"],
            definition = cc["definition"],
            canonical  = cc.get("canonical", False),
        )


def ingest_relations(relations: list[dict], session) -> list[dict]:
    """
    Ingests a `relations` block against RELATIONS_TYPES. Used both for a
    single debate's relations and for the standalone cross-debate links file.
    Returns a list of {rel, error} dicts for any relation that failed
    (typically: unknown type, or an endpoint id that doesn't exist yet).
    """
    errors = []
    for rel in relations:
        try:
            from_label, to_label = RELATIONS_TYPES[rel["type"]]
            session.run(
                f"""
                MATCH (a:{from_label} {{id: $from_id}})
                MATCH (b:{to_label}   {{id: $to_id}})
                MERGE (a)-[r:{rel["type"]}]->(b)
                SET r.note = $note
                """,
                from_id = rel["from"],
                to_id   = rel["to"],
                note    = rel.get("note", ""),
            )
        except Exception as exc:
            errors.append({"rel": rel, "error": str(exc)})
    return errors


def report_relation_errors(errors: list[dict], label: str = "") -> None:
    suffix = f" ({label})" if label else ""
    if errors:
        print(f"\n⚠  {len(errors)} relation(s) failed{suffix}:")
        for e in errors:
            print(f"   {e['rel']['from']} -[{e['rel']['type']}]-> {e['rel']['to']}: {e['error']}")
    else:
        print(f"✓  All relations ingested cleanly{suffix}.")


# ─────────────────────────────────────────────────────────────────────────────
# Shared concepts (data/shared/concepts.yaml)
# ─────────────────────────────────────────────────────────────────────────────

def ingest_shared_concepts(data: dict, driver) -> None:
    concepts = data.get("core_concepts", [])
    with driver.session() as session:
        ingest_core_concepts(concepts, session)
    print(f"✓  Shared concepts ingested: {[c['id'] for c in concepts]}")


# ─────────────────────────────────────────────────────────────────────────────
# Cross-debate links (data/cross_debate/links.yaml)
# ─────────────────────────────────────────────────────────────────────────────

def ingest_cross_debate_links(data: dict, driver) -> None:
    with driver.session() as session:
        errors = ingest_relations(data.get("relations", []), session)
    report_relation_errors(errors, label="cross-debate links")


# ─────────────────────────────────────────────────────────────────────────────
# A single debate file
# ─────────────────────────────────────────────────────────────────────────────

def ingest_debate(data: dict, driver) -> None:
    with driver.session() as session:

        # ── Debate ────────────────────────────────────────────────────────────
        debate = data["debate"]
        session.run(
            """
            MERGE (d:Debate {id: $id})
            SET d.name    = $name,
                d.matter  = $matter,
                d.summary = $summary,
                d.history = $history
            """,
            id      = debate["id"],
            name    = debate["name"],
            matter  = debate["debate_matter"],
            summary = debate["summary"],
            history = debate["historical_context"],
        )

        # ── Core Concepts ────────────────────────────────────────────────────
        # NOTE: debate files must only define concepts LOCAL to them. Concepts
        # shared with another debate (objectivity, falsification) are no
        # longer defined here — see data/shared/concepts.yaml. This is just a
        # MERGE either way, so a debate file that still defined one would not
        # break anything, but it would re-overwrite the canonical definition's
        # `canonical` flag back to false on every load. Keep them out.
        ingest_core_concepts(data.get("core_concepts", []), session)

        # ── Core Questions ───────────────────────────────────────────────────
        # `concerns` is a list of CoreConcept ids, not a single id.
        for cq in data.get("core_questions", []):
            session.run(
                "MERGE (q:CoreQuestion {id: $id}) SET q.text = $text",
                id   = cq["id"],
                text = cq["text"],
            )
            for cc_id in cq.get("concerns", []):
                session.run(
                    """
                    MATCH (q:CoreQuestion {id: $cq_id})
                    MATCH (c:CoreConcept  {id: $cc_id})
                    MERGE (q)-[:INVOLVES]->(c)
                    """,
                    cq_id = cq["id"],
                    cc_id = cc_id,
                )

        # ── Authors ───────────────────────────────────────────────────────────
        for author in data.get("authors", []):
            session.run(
                """
                MERGE (a:Author {id: $id})
                SET a.name            = $name,
                    a.birth           = $birth,
                    a.death           = $death,
                    a.wikipedia_title = $wikipedia_title,
                    a.wikidata_id     = $wikidata_id,
                    a.affiliation     = $affiliation
                """,
                id              = author["id"],
                name            = author["name"],
                birth           = author.get("birth"),
                death           = author.get("death"),
                wikipedia_title = author.get("wikipedia_title", ""),
                wikidata_id     = str(author.get("wikidata_id", "")),
                affiliation     = author.get("affiliation", ""),
            )

        # ── Positions ─────────────────────────────────────────────────────────
        for pos in data.get("positions", []):
            session.run(
                """
                MERGE (p:Position {id: $id})
                SET p.name                  = $name,
                    p.summary               = $summary,
                    p.wikipedia_title       = $wikipedia_title,
                    p.debate_matter_response = $debate_matter_response,
                    p.debate_matter_note    = $debate_matter_note
                """,
                id                   = pos["id"],
                name                 = pos["name"],
                summary              = pos.get("summary", ""),
                wikipedia_title      = pos.get("wikipedia_title", ""),
                debate_matter_response = pos.get("debate_matter_response"),
                debate_matter_note   = pos.get("debate_matter_note", ""),
            )
            # Position → Debate
            session.run(
                """
                MATCH (p:Position {id: $pos_id})
                MATCH (d:Debate   {id: $debate_id})
                MERGE (p)-[:PART_OF]->(d)
                """,
                pos_id   = pos["id"],
                debate_id = debate["id"],
            )
            # Position → Author(s)
            for author_id in pos.get("authors", []):
                session.run(
                    """
                    MATCH (p:Position {id: $pos_id})
                    MATCH (a:Author   {id: $author_id})
                    MERGE (p)-[:AUTHORED_BY]->(a)
                    """,
                    pos_id    = pos["id"],
                    author_id = author_id,
                )

        # ── Arguments ─────────────────────────────────────────────────────────
        for arg in data.get("arguments", []):
            session.run(
                """
                MERGE (a:Argument {id: $id})
                SET a.name        = $name,
                    a.description = $description
                """,
                id          = arg["id"],
                name        = arg["name"],
                description = arg.get("description", ""),
            )

        # ── Claims ────────────────────────────────────────────────────────────
        for claim in data.get("claims", []):
            session.run(
                "MERGE (c:Claim {id: $id}) SET c.text = $text",
                id   = claim["id"],
                text = claim["text"],
            )

        # ── Key Challenges ────────────────────────────────────────────────────
        for kc in data.get("key_challenges", []):
            session.run(
                """
                MERGE (k:KeyChallenge {id: $id})
                SET k.name        = $name,
                    k.description = $description
                """,
                id          = kc["id"],
                name        = kc["name"],
                description = kc.get("description", ""),
            )
            if kc.get("author"):
                session.run(
                    """
                    MATCH (k:KeyChallenge {id: $kc_id})
                    MATCH (a:Author       {id: $author_id})
                    MERGE (k)-[:AUTHORED_BY]->(a)
                    """,
                    kc_id     = kc["id"],
                    author_id = kc["author"],
                )

        # ── Relations ─────────────────────────────────────────────────────────
        errors = ingest_relations(data.get("relations", []), session)
        report_relation_errors(errors, label=debate["id"])


# ─────────────────────────────────────────────────────────────────────────────
# Full pipeline: shared concepts → every debate → cross-debate links
# ─────────────────────────────────────────────────────────────────────────────

def load_full_graph(driver, debate_paths: list[str] = None) -> None:
    debate_paths = debate_paths or DEBATE_FILES

    print("── Loading shared concepts ──────────────────────────────")
    ingest_shared_concepts(load_yaml(SHARED_CONCEPTS_FILE), driver)

    for path in debate_paths:
        print(f"\n── Loading debate: {path} ───────────────────────")
        ingest_debate(load_yaml(path), driver)

    print("\n── Loading cross-debate links ───────────────────────────")
    ingest_cross_debate_links(load_yaml(CROSS_DEBATE_LINKS_FILE), driver)


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    driver = GraphDatabase.driver(NEO4J_URI, auth=AUTH)

    # Legacy / debug mode: `python yaml-loader.py path/to/one-debate.yaml`
    # ingests only that file. Shared concepts referenced by it must already
    # exist in the graph (run the full pipeline at least once first), or the
    # relations that point to them will fail and be reported as errors.
    if len(sys.argv) > 1:
        path = sys.argv[1]
        ingest_debate(load_yaml(path), driver)
        print(f"\nIngestion of '{path}' completed (single-file mode).")
    else:
        load_full_graph(driver)
        print("\nFull pipeline ingestion completed.")

    driver.close()