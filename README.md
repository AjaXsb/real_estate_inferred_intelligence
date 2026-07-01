
# Real Estate Inferred Intelligence — Backend

## a) Bring up infra

```bash
docker compose up -d
```

Starts Postgres 16 (`5432`) and Redis 7 (`6379`).

## b) Install + run migrations

```bash
cp .env.example .env   # set OPENAI_API_KEY
pip install -e .
alembic upgrade head
```

## c) Run the API

```bash
uvicorn src.main:app --reload
python -m scripts.seed_demo
```

see real_estate_inferred_intelligence.postman_collection.json

Archictecture: 

Starting with extraction of information from scanned PDFs, Azure's Documents Intelligence is perfect for the type of forms matching our format. On the other AI hand, Gemini is used for reasoning.

Postgres handles state and Redis caches.

Rubric:


Key Design decision:
Absolute vs relative split of offer intelligence. The absolute handles 1v1 comparison between the offer and the seller's property, and then the relative split builds upon this by comparing all offers with each other to provide the seller with meaningful insights across his options and  also the buyers with their own offers strenght against other without compromising integrity.

Content-addressed extraction caching was straighforward. Having confidence on the extraction pipeline that the same information will be extracted from the same document everytime was enough to save time and compute.

Form-wins reconciliation handles real world messy data where same fields could convey different values, form wins here.

There is also hybrid extraction with fallback logic which will use gemini instead of first choice of azure if the later throws an error.

Known refinements:
There were OCR fixes needed to handle messy real world data such as name discrepancies such as lenders or banks titles, spelled out vs abbriviated placeholders and numerical conventions.

Sample Documents: 
The provided documents were incomplete, messy and wrong. Sample documents were created respecting the messiness of real world data, with incomplete fields, contradicting values and visual differences.

