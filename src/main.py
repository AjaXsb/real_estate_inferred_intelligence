from fastapi import FastAPI

from src.api.offers import router as offers_router
from src.api.properties import router as properties_router

app = FastAPI(title="Real Estate Inferred Intelligence")

app.include_router(properties_router, prefix="/api/v1")
app.include_router(offers_router, prefix="/api/v1")
