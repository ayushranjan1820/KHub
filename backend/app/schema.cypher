// Ontology DDL: uniqueness constraints, lookup indexes, vector + full-text indexes.
// Applied idempotently by `python -m app.ingestion`. $embedding_dim is substituted at load time.
// Graphiti creates its own schema for Episodic / Entity nodes (memory.build_indices). Episodic nodes that
// come from our sources also carry the :Episode label and an episode_id.

// ---- Knowledge graph ("what is true")
CREATE CONSTRAINT supplier_id IF NOT EXISTS FOR (n:Supplier) REQUIRE n.supplier_id IS UNIQUE;
CREATE CONSTRAINT company_lei IF NOT EXISTS FOR (n:Company) REQUIRE n.lei IS UNIQUE;
CREATE CONSTRAINT person_id IF NOT EXISTS FOR (n:Person) REQUIRE n.person_id IS UNIQUE;
CREATE CONSTRAINT address_id IF NOT EXISTS FOR (n:Address) REQUIRE n.address_id IS UNIQUE;
CREATE CONSTRAINT sanctioned_id IF NOT EXISTS FOR (n:SanctionedEntity) REQUIRE n.list_id IS UNIQUE;
CREATE CONSTRAINT contract_id IF NOT EXISTS FOR (n:Contract) REQUIRE n.contract_id IS UNIQUE;
CREATE CONSTRAINT document_id IF NOT EXISTS FOR (n:Document) REQUIRE n.doc_id IS UNIQUE;
CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (n:Chunk) REQUIRE n.chunk_id IS UNIQUE;

// ---- Context graph ("when, from where, who decided")
CREATE CONSTRAINT risk_fact_id IF NOT EXISTS FOR (n:RiskFact) REQUIRE n.fact_id IS UNIQUE;
CREATE CONSTRAINT episode_id IF NOT EXISTS FOR (n:Episode) REQUIRE n.episode_id IS UNIQUE;
CREATE INDEX party_name IF NOT EXISTS FOR (n:Party) ON (n.name);
CREATE CONSTRAINT decision_id IF NOT EXISTS FOR (n:Decision) REQUIRE n.decision_id IS UNIQUE;
CREATE CONSTRAINT review_id IF NOT EXISTS FOR (n:ReviewItem) REQUIRE n.review_id IS UNIQUE;

CREATE INDEX clause_type IF NOT EXISTS FOR (n:Clause) ON (n.clause_type);
CREATE INDEX policy_clause_no IF NOT EXISTS FOR (n:PolicyClause) ON (n.clause_no);
CREATE INDEX risk_fact_key IF NOT EXISTS FOR (n:RiskFact) ON (n.supplier_id, n.key);

// ---- Search
CREATE FULLTEXT INDEX entity_names IF NOT EXISTS FOR (n:Supplier|Company) ON EACH [n.name, n.alias_text];
CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (n:Chunk) ON EACH [n.text];
CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS FOR (n:Chunk) ON n.embedding
  OPTIONS {indexConfig: {`vector.dimensions`: $embedding_dim, `vector.similarity_function`: 'cosine'}};
CREATE VECTOR INDEX decision_embedding IF NOT EXISTS FOR (n:Decision) ON n.rationale_embedding
  OPTIONS {indexConfig: {`vector.dimensions`: $embedding_dim, `vector.similarity_function`: 'cosine'}};
