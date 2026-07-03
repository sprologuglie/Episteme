import os
import glob
import time
from typing import Optional, List
import requests
from dotenv import load_dotenv
from neo4j import GraphDatabase
import yaml

load_dotenv()

NEO4J_URI      = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER     = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD")
OPENALEX_EMAIL = os.environ.get("OPENALEX_CONTACT_EMAIL")

if not NEO4J_PASSWORD:
    raise RuntimeError(
        "NEO4J_PASSWORD non impostata. Copia .env.example in .env e imposta "
        "le credenziali, oppure esporta la variabile d'ambiente prima di "
        "eseguire lo script."
    )
if not OPENALEX_EMAIL:
    raise RuntimeError(
        "OPENALEX_CONTACT_EMAIL non impostata. OpenAlex richiede una mail di "
        "contatto per il 'polite pool' (rate-limiting più permissivo). "
        "Impostala in .env."
    )

URI = NEO4J_URI
AUTH = (NEO4J_USER, NEO4J_PASSWORD)


# ─────────────────────────────────────────────────────────────────────────────
# Helper di discovery e parsing
# ─────────────────────────────────────────────────────────────────────────────

def discover_yaml_files(directory: str) -> List[str]:
    """Trova tutti i file *.yaml in una cartella, ordinati per nome."""
    return sorted(glob.glob(os.path.join(directory, "*.yaml")))


def reconstruct_abstract(inverted_index: Optional[dict]) -> str:
    """OpenAlex non restituisce un abstract testuale diretto, ma un
    abstract_inverted_index: {parola: [posizioni]}. Va ricostruito."""
    if not inverted_index:
        return ""
    positions = []
    for word, idxs in inverted_index.items():
        for idx in idxs:
            positions.append((idx, word))
    positions.sort(key=lambda x: x[0])
    return " ".join(word for _, word in positions)


def extract_landing_url(work: dict, doi_str: str) -> str:
    """Preferisce la landing page del publisher; fallback sul DOI."""
    primary_location = work.get("primary_location") or {}
    landing = primary_location.get("landing_page_url")
    if landing:
        return landing
    if doi_str:
        return f"https://doi.org/{doi_str}"
    return ""


def extract_authors_string(work: dict) -> str:
    """Stringa con i nomi autore secondo OpenAlex. Può includere coautori
    non presenti come nodi Author curati nello YAML — è un dato informativo
    distinto dal collegamento WRITTEN_BY verso gli Author curati."""
    authorships = work.get("authorships", [])
    names = [a.get("author", {}).get("display_name", "") for a in authorships]
    return ", ".join(n for n in names if n)


def extract_doi(work: dict) -> str:
    doi = work.get("doi")
    return doi.replace("https://doi.org/", "") if doi else ""


def work_to_paper_fields(work: dict) -> dict:
    """Estrae il set completo di campi Paper da un work OpenAlex.
    Usato sia per i founding papers che per related/citing/bibliografia,
    così i nodi Paper sono sempre popolati in modo uniforme."""
    doi_str = extract_doi(work)
    return {
        "title":         work.get("title", ""),
        "year":          work.get("publication_year"),
        "doi":           doi_str,
        "citations":     int(work.get("cited_by_count", 0)),
        "url":           extract_landing_url(work, doi_str),
        "abstract":      reconstruct_abstract(work.get("abstract_inverted_index")),
        "authors_str":   extract_authors_string(work),
        "primary_topic": (work.get("primary_topic") or {}).get("display_name", ""),
    }


# ─────────────────────────────────────────────────────────────────────────────

class OpenAlexEnricher:
    def __init__(self, uri, auth, email):
        self.driver = GraphDatabase.driver(uri, auth=auth)
        # Il polite pool di OpenAlex richiede una mail per tracciare il rate-limiting
        self.headers = {"User-Agent": f"EpistemeDebateMap/2.0 (mailto:{email})"}
        self.base_url = "https://api.openalex.org/works"
        self.authors_url = "https://api.openalex.org/authors"

    def close(self):
        self.driver.close()

    # ── Chiamate OpenAlex di base ────────────────────────────────────────────

    def search_paper(self, title, year):
        """Cerca un paper su OpenAlex usando titolo e anno.

        OpenAlex interpreta '?' e '*' nel parametro `search` come wildcard
        e richiede `search.exact` per gestirli — altrimenti risponde 400.
        Li togliamo solo per la query di ricerca; il titolo poi salvato nel
        nodo Paper resta quello restituito da OpenAlex (o l'originale come
        fallback), non questa versione "pulita" usata solo per cercare.
        """
        search_title = title.replace("?", "").replace("*", "").strip()
        params = {
            "search": search_title,
            "filter": f"publication_year:{year}",
            "per_page": 1
        }
        try:
            response = requests.get(self.base_url, params=params, headers=self.headers)
            if response.status_code == 200:
                data = response.json()
                if data.get("results"):
                    return data["results"][0]
            else:
                print(f"  [OpenAlex] Errore API {response.status_code} per '{title}'")
                print(f"    └─ risposta: {response.text[:300]}")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione durante la richiesta: {e}")
        return None

    def _fetch_work_by_id(self, openalex_id: str) -> Optional[dict]:
        """Fetch del dettaglio completo di un singolo work (serve per
        leggere related_works, che non è incluso nei risultati di search)."""
        short_id = openalex_id.split("/")[-1]
        try:
            response = requests.get(f"{self.base_url}/{short_id}", headers=self.headers)
            if response.status_code == 200:
                return response.json()
            print(f"  [OpenAlex] Errore API {response.status_code} (fetch work {short_id})")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione fetch work singolo: {e}")
        return None

    def fetch_works_by_ids(self, openalex_ids: List[str]) -> List[dict]:
        """Batch fetch di metadati per una lista di OpenAlex work IDs."""
        if not openalex_ids:
            return []
        short_ids = [i.split("/")[-1] for i in openalex_ids]
        params = {"filter": f"openalex_id:{'|'.join(short_ids)}", "per_page": len(short_ids)}
        try:
            response = requests.get(self.base_url, params=params, headers=self.headers)
            if response.status_code == 200:
                return response.json().get("results", [])
            print(f"  [OpenAlex] Errore API {response.status_code} (batch related works)")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione batch fetch: {e}")
        return []

    def fetch_citing_works(self, openalex_id: str, max_citing: int = 10) -> List[dict]:
        """Top N paper che citano questo work, ordinati per numero di citazioni
        del citante (proxy di rilevanza, non un campionamento casuale)."""
        short_id = openalex_id.split("/")[-1]
        params = {
            "filter": f"cites:{short_id}",
            "sort": "cited_by_count:desc",
            "per_page": max_citing,
        }
        try:
            response = requests.get(self.base_url, params=params, headers=self.headers)
            if response.status_code == 200:
                return response.json().get("results", [])
            print(f"  [OpenAlex] Errore API {response.status_code} (cited-by)")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione fetch cited-by: {e}")
        return []

    def search_author(self, name: str) -> Optional[dict]:
        """Cerca un autore su OpenAlex per nome (primo risultato — matching
        naive, da rivedere insieme alla robustezza del matching titoli)."""
        params = {"search": name, "per_page": 1}
        try:
            response = requests.get(self.authors_url, params=params, headers=self.headers)
            if response.status_code == 200:
                data = response.json()
                if data.get("results"):
                    return data["results"][0]
            else:
                print(f"  [OpenAlex] Errore API {response.status_code} per autore '{name}'")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione ricerca autore: {e}")
        return None

    def fetch_works_by_author(self, author_openalex_id: str, max_works: int = 10) -> List[dict]:
        short_id = author_openalex_id.split("/")[-1]
        params = {
            "filter": f"author.id:{short_id}",
            "sort": "cited_by_count:desc",
            "per_page": max_works,
        }
        try:
            response = requests.get(self.base_url, params=params, headers=self.headers)
            if response.status_code == 200:
                return response.json().get("results", [])
            print(f"  [OpenAlex] Errore API {response.status_code} (opere autore)")
        except Exception as e:
            print(f"  [OpenAlex] Eccezione fetch opere autore: {e}")
        return []

    # ── Idempotenza (founding papers) ────────────────────────────────────────

    def _already_linked(self, session, anchor_label: str, anchor_id: str, title: str, year: int) -> bool:
        """Controlla se questo nodo (Position o KeyChallenge) è già collegato
        a un Paper corrispondente a questo titolo/anno ORIGINALI dello YAML.

        Usiamo source_title/source_year (non title/year, che OpenAlex
        sovrascrive con i propri dati) come chiave stabile, per evitare
        richieste HTTP ripetute a ogni run su paper già arricchiti."""
        rec = session.run(
            f"""
            MATCH (n:{anchor_label} {{id: $anchor_id}})-[:HAS_FOUNDING_PAPER]->
                  (p:Paper {{source_title: $title, source_year: $year}})
            RETURN p LIMIT 1
            """,
            anchor_id=anchor_id, title=title, year=year,
        ).single()
        return rec is not None

    # ── Ingestion founding papers (Position / KeyChallenge) ──────────────────

    def _ingest_paper(self, session, anchor_label: str, anchor_id: str,
                       paper_data: dict, authors_to_link: List[str]):
        title = paper_data["title"]
        year = paper_data["year"]

        if self._already_linked(session, anchor_label, anchor_id, title, year):
            print(f"  ⏭  Già arricchito, salto: \"{title}\" ({year})")
            return

        print(f" 🔍 Cerco: \"{title}\" ({year})...")
        work = self.search_paper(title, year)

        if work:
            openalex_id = work.get("id")
            fields = work_to_paper_fields(work)
            print(f"  ✅ Trovato! ID: {openalex_id} | Citazioni: {fields['citations']}")

            session.run(
                f"""
                MATCH (n:{anchor_label} {{id: $anchor_id}})
                MERGE (p:Paper {{openalex_id: $openalex_id}})
                SET p.curated       = true,
                    p.title         = $title,
                    p.year          = $year,
                    p.doi           = $doi,
                    p.citations     = $citations,
                    p.landing_page  = $landing_page,
                    p.abstract      = $abstract,
                    p.url           = $url,
                    p.authors       = $authors_str,
                    p.primary_topic = $primary_topic,
                    p.source_title  = $source_title,
                    p.source_year   = $source_year

                MERGE (n)-[r:HAS_FOUNDING_PAPER]->(p)
                SET r.note = $note
                """,
                anchor_id=anchor_id,
                openalex_id=openalex_id,
                title=fields["title"] or title,
                year=fields["year"] or year,
                doi=fields["doi"],
                citations=fields["citations"],
                landing_page=openalex_id,
                abstract=fields["abstract"],
                url=fields["url"],
                authors_str=fields["authors_str"],
                primary_topic=fields["primary_topic"],
                source_title=title,
                source_year=year,
                note=paper_data.get("note", ""),
            )

            for author_id in authors_to_link:
                session.run(
                    """
                    MATCH (p:Paper {openalex_id: $openalex_id})
                    MATCH (a:Author {id: $author_id})
                    MERGE (p)-[:WRITTEN_BY]->(a)
                    """,
                    openalex_id=openalex_id,
                    author_id=author_id,
                )
                print(f"    🔗 Collegato all'autore dello YAML: {author_id}")

        else:
            print("  ❌ Paper non trovato su OpenAlex. Inserisco fallback locale.")
            session.run(
                f"""
                MATCH (n:{anchor_label} {{id: $anchor_id}})
                MERGE (p:Paper {{title: $title, year: $year}})
                SET p.curated       = true,
                    p.abstract      = coalesce(p.abstract, ''),
                    p.url           = coalesce(p.url, ''),
                    p.authors       = coalesce(p.authors, ''),
                    p.primary_topic = coalesce(p.primary_topic, ''),
                    p.source_title  = $title,
                    p.source_year   = $year
                MERGE (n)-[r:HAS_FOUNDING_PAPER]->(p)
                SET r.note = $note
                """,
                anchor_id=anchor_id,
                title=title,
                year=year,
                note=paper_data.get("note", ""),
            )

            for author_id in authors_to_link:
                session.run(
                    """
                    MATCH (p:Paper {title: $title, year: $year})
                    MATCH (a:Author {id: $author_id})
                    MERGE (p)-[:WRITTEN_BY]->(a)
                    """,
                    title=title,
                    year=year,
                    author_id=author_id,
                )

        # Rispetta il rate limiting di OpenAlex (cortesia)
        time.sleep(0.5)

    def enrich_positions_papers(self, yaml_data):
        """Scansiona positions[].founding_papers (lista) e arricchisce/collega
        ciascun paper, evitando di rifare richieste già completate."""
        with self.driver.session() as session:
            for pos in yaml_data.get("positions", []):
                pos_id = pos["id"]
                founding_papers = pos.get("founding_papers", [])
                if not founding_papers:
                    continue

                print(f"\nElaborazione papers per la posizione: {pos_id}...")

                for paper_data in founding_papers:
                    authors_to_link = []
                    if "author" in paper_data:
                        authors_to_link.append(paper_data["author"])
                    elif "authors" in paper_data:
                        authors_to_link.extend(paper_data["authors"])

                    self._ingest_paper(session, "Position", pos_id, paper_data, authors_to_link)

    def enrich_key_challenges_papers(self, yaml_data):
        """Scansiona key_challenges[].founding_paper (singolare, non lista)
        e arricchisce/collega il paper corrispondente."""
        with self.driver.session() as session:
            for kc in yaml_data.get("key_challenges", []):
                kc_id = kc["id"]
                paper_data = kc.get("founding_paper")
                if not paper_data:
                    continue

                print(f"\nElaborazione paper per il key challenge: {kc_id}...")

                authors_to_link = []
                if "author" in paper_data:
                    authors_to_link.append(paper_data["author"])
                elif "authors" in paper_data:
                    authors_to_link.extend(paper_data["authors"])
                elif kc.get("author"):
                    authors_to_link.append(kc["author"])

                self._ingest_paper(session, "KeyChallenge", kc_id, paper_data, authors_to_link)

    # ── A. Related works + citing works (non curati) ────────────────────────

    def _save_uncurated_paper(self, session, work: dict) -> Optional[str]:
        """MERGE di un Paper non curato. Non aggiorna mai curated=true su un
        nodo già esistente (ON CREATE only), per non degradare un paper che
        risultasse essere ANCHE un founding paper curato altrove."""
        openalex_id = work.get("id")
        if not openalex_id:
            return None
        fields = work_to_paper_fields(work)
        session.run(
            """
            MERGE (p:Paper {openalex_id: $openalex_id})
            ON CREATE SET p.curated = false
            SET p.title         = coalesce(p.title, $title),
                p.year          = coalesce(p.year, $year),
                p.doi           = coalesce(p.doi, $doi),
                p.citations     = $citations,
                p.url           = coalesce(p.url, $url),
                p.abstract      = coalesce(p.abstract, $abstract),
                p.authors       = coalesce(p.authors, $authors_str),
                p.primary_topic = coalesce(p.primary_topic, $primary_topic)
            """,
            openalex_id=openalex_id,
            title=fields["title"], year=fields["year"], doi=fields["doi"],
            citations=fields["citations"], url=fields["url"], abstract=fields["abstract"],
            authors_str=fields["authors_str"], primary_topic=fields["primary_topic"],
        )
        return openalex_id

    def enrich_related_and_citing_papers(self, max_related: int = 10, max_citing: int = 10):
        """Passaggio OPZIONALE e separato dal run principale: per ogni Paper
        curato, recupera related_works (letture correlate) e i top-N paper
        che lo citano (per numero di citazioni). Tutto marcato curated=false
        e collegato via RELATED_TO / CITES — mai mescolato con HAS_FOUNDING_PAPER."""
        with self.driver.session() as session:
            curated_papers = session.run("""
                MATCH (p:Paper {curated: true})
                WHERE p.openalex_id IS NOT NULL
                  AND (p.related_fetched IS NULL OR p.related_fetched = false)
                RETURN p.openalex_id AS openalex_id, p.title AS title
            """).data()

            if not curated_papers:
                print("Nessun paper curato da arricchire (già tutti processati, o nessuno con openalex_id).")

            for row in curated_papers:
                openalex_id, title = row["openalex_id"], row["title"]
                print(f"\n📚 Letture correlate per: \"{title}\"")

                work_detail = self._fetch_work_by_id(openalex_id)
                related_ids = (work_detail or {}).get("related_works", [])[:max_related]
                related_works = self.fetch_works_by_ids(related_ids)
                for w in related_works:
                    dst_id = self._save_uncurated_paper(session, w)
                    if dst_id:
                        session.run(
                            """
                            MATCH (src:Paper {openalex_id: $src_id})
                            MATCH (dst:Paper {openalex_id: $dst_id})
                            MERGE (src)-[:RELATED_TO]->(dst)
                            """,
                            src_id=openalex_id, dst_id=dst_id,
                        )
                print(f"  🔗 {len(related_works)} related works collegati")
                time.sleep(0.5)

                citing_works = self.fetch_citing_works(openalex_id, max_citing=max_citing)
                for w in citing_works:
                    citing_id = self._save_uncurated_paper(session, w)
                    if citing_id:
                        session.run(
                            """
                            MATCH (citing:Paper {openalex_id: $citing_id})
                            MATCH (cited:Paper {openalex_id: $cited_id})
                            MERGE (citing)-[:CITES]->(cited)
                            """,
                            citing_id=citing_id, cited_id=openalex_id,
                        )
                print(f"  🔗 {len(citing_works)} citing works collegati (top {max_citing})")

                session.run(
                    "MATCH (p:Paper {openalex_id: $id}) SET p.related_fetched = true",
                    id=openalex_id,
                )
                time.sleep(0.5)

    # ── B. Bibliografia estesa per Author (non curata) ──────────────────────

    def enrich_author_bibliographies(self, max_works: int = 10):
        """Passaggio OPZIONALE e separato: per ogni Author, trova il match
        OpenAlex (primo risultato — naive, vedi nota su search_author) e
        collega le sue top-N opere per citazioni come bibliografia estesa
        non curata (curated=false)."""
        with self.driver.session() as session:
            authors = session.run("""
                MATCH (a:Author)
                WHERE a.bibliography_fetched IS NULL OR a.bibliography_fetched = false
                RETURN a.id AS id, a.name AS name
            """).data()

            for row in authors:
                author_id, name = row["id"], row["name"]
                print(f"\n👤 Bibliografia estesa per: {name}")

                author_match = self.search_author(name)
                if not author_match:
                    print(f"  ❌ Nessun match OpenAlex per '{name}'")
                    session.run(
                        "MATCH (a:Author {id: $id}) SET a.bibliography_fetched = true",
                        id=author_id,
                    )
                    continue

                openalex_author_id = author_match.get("id")
                print(f"  ✅ Match: {author_match.get('display_name')} ({openalex_author_id})")

                session.run(
                    "MATCH (a:Author {id: $id}) SET a.openalex_author_id = $oid",
                    id=author_id, oid=openalex_author_id,
                )

                works = self.fetch_works_by_author(openalex_author_id, max_works=max_works)
                for w in works:
                    fields = work_to_paper_fields(w)
                    openalex_work_id = w.get("id")
                    if not openalex_work_id:
                        continue
                    session.run(
                        """
                        MATCH (a:Author {id: $author_id})
                        MERGE (p:Paper {openalex_id: $openalex_id})
                        ON CREATE SET p.curated = false
                        SET p.title         = coalesce(p.title, $title),
                            p.year          = coalesce(p.year, $year),
                            p.doi           = coalesce(p.doi, $doi),
                            p.citations     = $citations,
                            p.url           = coalesce(p.url, $url),
                            p.abstract      = coalesce(p.abstract, $abstract),
                            p.authors       = coalesce(p.authors, $authors_str),
                            p.primary_topic = coalesce(p.primary_topic, $primary_topic)
                        MERGE (p)-[:WRITTEN_BY]->(a)
                        """,
                        author_id=author_id,
                        openalex_id=openalex_work_id,
                        title=fields["title"], year=fields["year"], doi=fields["doi"],
                        citations=fields["citations"], url=fields["url"], abstract=fields["abstract"],
                        authors_str=fields["authors_str"], primary_topic=fields["primary_topic"],
                    )
                print(f"  🔗 {len(works)} opere collegate (top {max_works} per citazioni)")

                session.run(
                    "MATCH (a:Author {id: $id}) SET a.bibliography_fetched = true",
                    id=author_id,
                )
                time.sleep(0.5)


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    from pathlib import Path
    
    DEBATES_DIR = str(Path(__file__).resolve().parent.parent.parent / "data" / "debates")
    RUN_EXTENDED = "--extended" in sys.argv  # opt-in per A + B

    enricher = OpenAlexEnricher(URI, AUTH, email=OPENALEX_EMAIL)

    yaml_files = discover_yaml_files(DEBATES_DIR)
    if not yaml_files:
        print(f"⚠  Nessun file YAML trovato in {DEBATES_DIR}")

    for path in yaml_files:
        print(f"\n{'═' * 70}\n  {path}\n{'═' * 70}")
        with open(path, "r", encoding="utf-8") as f:
            yaml_data = yaml.safe_load(f)

        enricher.enrich_positions_papers(yaml_data)
        enricher.enrich_key_challenges_papers(yaml_data)

    print("\nArricchimento founding papers completato per tutti i debate.")

    if RUN_EXTENDED:
        print(f"\n{'═' * 70}\n  ESPANSIONE: related/citing + bibliografie autori\n{'═' * 70}")
        enricher.enrich_related_and_citing_papers(max_related=10, max_citing=10)
        enricher.enrich_author_bibliographies(max_works=10)
        print("\nEspansione completata.")
    else:
        print("\n(Suggerimento: lancia con --extended per arricchire anche related/citing works e bibliografie autori)")

    enricher.close()