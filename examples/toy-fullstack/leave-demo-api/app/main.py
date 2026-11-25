from fastapi import FastAPI
from app.api.routes.leave import router as leave_router

app = FastAPI(title="Toy Leave Demo API")
app.include_router(leave_router, prefix="/api/v1")
