CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TYPE financing_type AS ENUM ('cash','conventional','fha','va','other');
CREATE TYPE risk_level     AS ENUM ('low','moderate','high');
CREATE TYPE document_type  AS ENUM ('disclosure','purchase_contract','loan_proof');
CREATE TYPE offer_status   AS ENUM ('submitted','withdrawn','accepted','rejected','countered');

CREATE TABLE properties (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  address       text NOT NULL,
  seller_name   text,
  property_type text,
  year_built    int,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE documents (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  doc_type         document_type NOT NULL,
  file_name        text NOT NULL,
  storage_uri      text NOT NULL,
  sha256           char(64) NOT NULL,
  ocr_text         text,
  extracted_data   jsonb,
  extraction_model text,
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX documents_sha256_idx ON documents (sha256);

CREATE TABLE property_intelligence (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  property_id       uuid NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
  disclosure_doc_id uuid REFERENCES documents(id),
  summary           text NOT NULL,
  risks             jsonb NOT NULL,   -- [{category, level, explanation}] x4
  key_notes         jsonb,
  model             text,
  created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX property_intelligence_property_idx ON property_intelligence (property_id, created_at DESC);

CREATE TABLE offers (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  property_id     uuid NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
  contract_doc_id uuid REFERENCES documents(id),
  loan_doc_id     uuid REFERENCES documents(id),
  status          offer_status NOT NULL DEFAULT 'submitted',

  -- PII (anonymize flag strips these at read-time)
  buyer_name      text,
  buyer_contact   text,
  agent_name      text,

  -- from contract
  offer_price            numeric(14,2),
  down_payment_pct       numeric(5,2),
  down_payment_amount    numeric(14,2),
  financing              financing_type,
  contingency_inspection boolean,
  contingency_appraisal  boolean,
  contingency_financing  boolean,
  closing_timeline_days  int,
  escalation_clause      jsonb,            -- {present, cap, increment} | null
  buyer_agent_notes text,

  -- from loan proof
  loan_status         text,
  loan_amount         numeric(14,2),       -- nullable: sample letter is blank
  lender_name         text,
  loan_financing_type text,

  -- absolute scores (nullable: offer can exist pre-scoring)
  strength_score      int,
  closing_probability int,
  risk_level          risk_level,
  financing_strength  int,
  score_breakdown     jsonb,               -- itemized adjustments + missing_fields
  explanation         text,                -- LLM prose generated from score_breakdown

  submitted_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX offers_property_status_idx     ON offers (property_id, status);
CREATE INDEX offers_property_submitted_idx  ON offers (property_id, submitted_at DESC);