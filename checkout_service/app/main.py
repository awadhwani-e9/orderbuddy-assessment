"""
FastAPI application entry point.
Migrated from NestJS OrderBuddy checkout service.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.db.session import close_db, connect_db
from app.routers.order_app import router as order_app_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()
    yield
    await close_db()


app = FastAPI(
    title="OrderBuddy Checkout Service",
    description="Migrated POST /checkout endpoint from NestJS to FastAPI",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(order_app_router)


@app.get("/health", tags=["infra"])
async def health_check():
    return {"status": "ok"}
